"""三档选购、积分充值套餐与管理员配置 API。支付未配置时 fail-closed。"""
from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from .. import db, identity
from ..services import invites, points, sale_tiers, unpaid, wechat_pay
from . import auth

router = APIRouter(prefix="/api/tiers", tags=["sale-tiers"])
admin_router = APIRouter(prefix="/api/admin", tags=["sale-admin"])
points_router = APIRouter(prefix="/api/points", tags=["points"])


def require_admin(request: Request) -> str:
    # 单机零配置态：与其它业务接口一致，不做账号/角色校验（ADR-0116/0117）。
    # 此时 require_user 绑定的是 __local__，库里没有该用户行，按角色查必然 403，
    # 因此必须先按单机态直接放行，避免管理后台「页面能开、功能全 403」。
    if not identity.is_multi():
        return auth.require_user(request)
    uid = auth.require_user(request)
    conn = db.init()
    row = conn.execute("SELECT role, account FROM users WHERE id=?", (uid,)).fetchone()
    configured = {x.strip() for x in os.environ.get("AIV_ADMIN_ACCOUNTS", "").split(",")
                  if x.strip()}
    if row is None or (row["role"] != "admin" and row["account"] not in configured):
        raise HTTPException(403, "仅管理员可执行此操作")
    return uid


class TierUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    model_cost_cents: Optional[int] = None
    unit_price_cents: Optional[int] = None
    point_cost: Optional[int] = None
    points_per_minute: Optional[int] = None
    default_trial_count: Optional[int] = None
    enabled: Optional[bool] = None


class LicenseProductIn(BaseModel):
    title: Optional[str] = None
    price_cents: Optional[int] = None
    vram_gb: Optional[int] = None
    validity_days: Optional[int] = None   # 0 = 终生
    enabled: Optional[bool] = None


class CloudBudgetIn(BaseModel):
    """云唇形花费护栏（单位：元）；只更新传了的字段。"""
    job_yuan: Optional[float] = None
    daily_yuan: Optional[float] = None


class PackageIn(BaseModel):
    name: str
    point_amount: int
    price_cents: int
    enabled: bool = True


class PackageUpdate(BaseModel):
    name: Optional[str] = None
    point_amount: Optional[int] = None
    price_cents: Optional[int] = None
    enabled: Optional[bool] = None


class PointsAdjustIn(BaseModel):
    delta: int
    note: Optional[str] = None


class PointsRateIn(BaseModel):
    points_per_yuan: int


class OmniHumanCredIn(BaseModel):
    access_key: Optional[str] = None
    secret_key: Optional[str] = None
    public_base_url: Optional[str] = None
    tos_bucket: Optional[str] = None
    tos_region: Optional[str] = None


class OrderIn(BaseModel):
    tier_code: str = "ordinary"
    package_id: Optional[str] = None
    payment_provider: str = "wechat"


class LicenseOrderIn(BaseModel):
    payment_provider: str = "wechat"


def _native_payment(order: dict, description: str) -> Optional[dict]:
    """微信通道返回扫码参数；其它通道暂只建单。"""
    if order.get("payment_provider") != "wechat":
        return None
    try:
        return wechat_pay.create_native(order, description)
    except wechat_pay.WeChatPayError as exc:
        raise wechat_pay.to_http_error(exc) from exc


@router.get("")
def user_tiers():
    conn = db.init()
    uid = identity.uid()
    # 档位带上「用哪套模型」的标签：商店里客户靠它区分效果差异，不看成本字段
    items = sale_tiers.list_tiers(conn, include_cost=True)
    for item in items:
        item["model_label"] = sale_tiers.model_label(item["model_code"])
        item["model_ready"] = sale_tiers.model_status(item["model_code"])["ready"]
        item.pop("model_cost_cents", None)
        item.pop("model_code", None)
    packages = sale_tiers.list_packages(conn)
    labels = {x["code"]: x["model_label"] for x in items}
    for package in packages:
        package["model_label"] = labels.get(package["tier_code"], "")
    return {"items": items,
            "packages": packages,
            "points": points.balance(conn, uid),
            "rate": points.get_rate(conn),
            "payment": {p: sale_tiers.payment_configured(p) for p in ("wechat", "alipay")}}


@points_router.get("")
def my_points():
    conn = db.init()
    uid = identity.uid()
    return {"points": points.balance(conn, uid), "rate": points.get_rate(conn)}


@points_router.get("/ledger")
def my_ledger(limit: int = 100):
    conn = db.init()
    uid = identity.uid()
    return {"items": points.ledger(conn, uid, limit),
            "points": points.balance(conn, uid), "rate": points.get_rate(conn)}


@router.post("/orders")
def create_order(body: OrderIn):
    conn = db.init()
    order = sale_tiers.create_order(conn, identity.uid(), body.tier_code,
                                    body.package_id, body.payment_provider)
    tier = sale_tiers.get_tier(conn, order["tier_code"])
    desc = f"一念口播智能体-{tier['name']}档"
    if order["package_id"]:
        pkg = next((p for p in sale_tiers.list_packages(conn, include_disabled=True)
                    if p["id"] == order["package_id"]), None)
        if pkg:
            desc += f"-{pkg['name']}"
    else:
        desc += "单条"
    payment = _native_payment(order, desc)
    # 只有服务端真实支付适配器才能返回唤起参数；这里绝不把订单标记为已支付。
    return {"ok": True, "order": order, "payment": payment, "status": "pending_payment"}


@router.post("/orders/license")
def create_license_order(body: LicenseOrderIn):
    conn = db.init()
    order = sale_tiers.create_license_order(conn, identity.uid(), body.payment_provider)
    product = sale_tiers.get_license_product(conn)
    payment = _native_payment(order, f"一念口播智能体-{product['title']}")
    return {"ok": True, "order": order, "payment": payment, "status": "pending_payment"}


@router.get("/orders/{oid}")
def order_status(oid: str):
    """前端轮询用：本地状态 + 微信主动查单兜底（回调丢失时也能到账）。"""
    conn = db.init()
    row = conn.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
    if row is None:
        raise HTTPException(404, "订单不存在")
    if identity.is_multi() and row["user_id"] != identity.uid():
        raise HTTPException(403, "无权查看该订单")
    if row["status"] == "pending" and row["payment_provider"] == "wechat" \
            and wechat_pay.available()[0]:
        try:
            tx = wechat_pay.query(oid)
            if tx.get("trade_state") == "SUCCESS" \
                    and int((tx.get("amount") or {}).get("total", 0)) == int(row["total_amount_cents"]):
                sale_tiers.fulfill_paid_order(
                    conn, oid, f"wxq:{tx.get('transaction_id', oid)}",
                    str(tx.get("transaction_id", "")))
                row = conn.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
        except wechat_pay.WeChatPayError:
            pass  # 查单失败不影响返回本地状态
    out = dict(row)
    return {"order": out, "paid": out["status"] == "paid",
            "license_code": out.get("license_code") or ""}


@router.get("/orders")
def my_orders():
    conn = db.init()
    rows = conn.execute(
        "SELECT * FROM orders WHERE user_id=? ORDER BY created_at DESC LIMIT 100",
        (identity.uid(),)).fetchall()
    return {"items": [dict(r) for r in rows]}


@admin_router.get("/tiers")
def admin_tiers(admin_uid: str = Depends(require_admin)):
    conn = db.init()
    items = sale_tiers.list_tiers(conn, include_disabled=True)
    for item in items:
        item["model"] = sale_tiers.model_status(item["model_code"])
        item["engine"] = sale_tiers.engine_of(item["code"])
        item["model_label"] = sale_tiers.model_label(item["model_code"])
    packages = sale_tiers.list_packages(conn, include_disabled=True)
    labels = {x["code"]: x["model_label"] for x in items}
    for package in packages:
        package["model_label"] = labels.get(package["tier_code"], "")
    return {"items": items,
            "packages": packages,
            "rate": points.get_rate(conn)}


@admin_router.get("/margin")
def admin_margin(admin_uid: str = Depends(require_admin)):
    """毛利看板：已确认收入 − 已消耗成本；单条口径与累计口径一次返回。"""
    from ..services import margin
    conn = db.init()
    return margin.overview(conn, points.get_rate(conn))


# ---------- 销售订单 / 全站积分流水 / 客户销售概览 ----------

ORDER_STATUS_LABEL = {"pending": "待支付", "paid": "已到账", "closed": "已关闭"}
PAY_PROVIDER_LABEL = {"wechat": "微信支付", "alipay": "支付宝", "offline": "线下转账"}


def _order_item(row) -> dict:
    item = dict(row)
    if item.get("product_type") == "license":
        item["product_label"] = "本机永久授权"
    elif item.get("package_name"):
        name = str(item["package_name"])
        item["product_label"] = name if "积分" in name else f"{name}（{item.get('points') or 0} 积分）"
    else:
        item["product_label"] = f"{item.get('tier_name') or '标准'}档 · 单条"
    item["status_label"] = ORDER_STATUS_LABEL.get(item.get("status"), item.get("status") or "")
    item["provider_label"] = PAY_PROVIDER_LABEL.get(item.get("payment_provider"),
                                                   item.get("payment_provider") or "")
    return item


def _select_orders(conn, state: str, limit: int) -> list[dict]:
    sql = ("SELECT o.*, u.account AS account, u.nickname AS nickname, "
           "t.name AS tier_name, p.name AS package_name "
           "FROM orders o LEFT JOIN users u ON u.id = o.user_id "
           "LEFT JOIN sale_tiers t ON t.code = o.tier_code "
           "LEFT JOIN sale_packages p ON p.id = o.package_id ")
    args: list = []
    if state in ORDER_STATUS_LABEL:
        sql += "WHERE o.status = ? "
        args.append(state)
    sql += "ORDER BY o.created_at DESC, o.id DESC LIMIT ?"
    args.append(max(1, min(limit, 500)))
    return [_order_item(r) for r in conn.execute(sql, tuple(args)).fetchall()]


@admin_router.get("/tiers/orders")
def admin_orders(state: str = "all", limit: int = 100,
                 admin_uid: str = Depends(require_admin)):
    """全站订单：默认全部，可按状态过滤；待支付订单可人工确认到账。"""
    conn = db.init()
    counts = {r["status"]: int(r["c"]) for r in conn.execute(
        "SELECT status, COUNT(*) c FROM orders GROUP BY status")}
    return {"items": _select_orders(conn, state, limit), "counts": counts}


class ConfirmOrderIn(BaseModel):
    note: Optional[str] = None


@admin_router.post("/tiers/orders/{oid}/confirm")
def admin_confirm_order(oid: str, body: Optional[ConfirmOrderIn] = None,
                        admin_uid: str = Depends(require_admin)):
    """线下转账订单确认到账：积分按订单口径入账，与在线支付走同一段逻辑。"""
    conn = db.init()
    order = sale_tiers.confirm_offline_order(
        conn, admin_uid, oid, (body.note if body else "") or "")
    return {"ok": True, "order": _order_item(dict(
        conn.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()))}


@admin_router.get("/points/ledger")
def admin_points_ledger(reason: str = "", limit: int = 100,
                        admin_uid: str = Depends(require_admin)):
    """全站积分流水：可按变动类型过滤，附各类型累计，便于对账。"""
    conn = db.init()
    where, args = "", []
    if reason in points.REASONS:
        where = "WHERE l.reason = ?"
        args.append(reason)
    rows = conn.execute(
        "SELECT l.*, u.account AS account, u.nickname AS nickname FROM points_ledger l "
        "LEFT JOIN users u ON u.id = l.user_id " + where +
        " ORDER BY l.id DESC LIMIT ?",
        tuple(args) + (max(1, min(limit, 500)),)).fetchall()
    items = []
    for row in rows:
        item = dict(row)
        item["reason_label"] = points.REASON_LABEL.get(item["reason"], item["reason"])
        items.append(item)
    totals = [{"reason": r["reason"],
               "label": points.REASON_LABEL.get(r["reason"], r["reason"]),
               "delta": int(r["total"] or 0), "count": int(r["c"])}
              for r in conn.execute(
                  "SELECT reason, SUM(delta) total, COUNT(*) c FROM points_ledger "
                  "GROUP BY reason")]
    return {"items": items, "totals": totals,
            "reasons": [{"value": k, "label": v} for k, v in points.REASON_LABEL.items()]}


@admin_router.get("/sales/overview")
def admin_sales_overview(admin_uid: str = Depends(require_admin)):
    """客户销售概览：一人一行（余额 / 累计充值 / 累计消费 / 订单）。"""
    conn = db.init()
    users = conn.execute(
        "SELECT id, account, nickname, role, created_at FROM users ORDER BY created_at").fetchall()
    wallets = {r["user_id"]: int(r["balance"]) for r in conn.execute(
        "SELECT user_id, balance FROM points_wallets")}
    ledger: dict[str, dict] = {}
    for r in conn.execute(
            "SELECT user_id, reason, SUM(delta) total FROM points_ledger GROUP BY user_id, reason"):
        ledger.setdefault(r["user_id"], {})[r["reason"]] = int(r["total"] or 0)
    orders: dict[str, dict] = {}
    for r in conn.execute(
            "SELECT user_id, status, COUNT(*) c, SUM(total_amount_cents) cents, "
            "MAX(created_at) last_at FROM orders GROUP BY user_id, status"):
        item = orders.setdefault(r["user_id"], {"paid": 0, "pending": 0,
                                                "paid_cents": 0, "last_at": ""})
        if r["status"] == "paid":
            item["paid"] = int(r["c"])
            item["paid_cents"] = int(r["cents"] or 0)
        elif r["status"] == "pending":
            item["pending"] = int(r["c"])
        if (r["last_at"] or "") > item["last_at"]:
            item["last_at"] = r["last_at"] or ""
    items = []
    for row in users:
        if (row["role"] or "user") != "user":
            continue  # 管理员不是客户，销售概览只看买家
        uid = row["id"]
        led = ledger.get(uid, {})
        od = orders.get(uid, {})
        items.append({
            "id": uid, "account": row["account"], "nickname": row["nickname"] or "",
            "role": row["role"] or "user", "created_at": row["created_at"],
            "points": wallets.get(uid, 0),
            "recharge_points": led.get("recharge", 0),
            "consume_points": abs(led.get("consume", 0)),
            "refund_points": led.get("refund", 0),
            "welcome_points": led.get("welcome", 0),
            "orders_paid": od.get("paid", 0), "orders_pending": od.get("pending", 0),
            "paid_cents": od.get("paid_cents", 0), "last_order_at": od.get("last_at", ""),
        })
    items.sort(key=lambda x: (x["paid_cents"], x["recharge_points"], x["points"]), reverse=True)
    summary = {
        "customers": len([x for x in items if x["role"] != "admin"]),
        "points_total": sum(x["points"] for x in items),
        "recharge_points": sum(x["recharge_points"] for x in items),
        "consume_points": sum(x["consume_points"] for x in items),
        "paid_cents": sum(x["paid_cents"] for x in items),
        "orders_pending": sum(x["orders_pending"] for x in items),
    }
    return {"items": items, "summary": summary}



@admin_router.get("/license-product")
def admin_license_product(admin_uid: str = Depends(require_admin)):
    return sale_tiers.get_license_product(db.init())


def _budget_item(conn, key: str, default_milli: int, label: str) -> dict:
    row = conn.execute("SELECT value FROM app_settings WHERE key=?", (key,)).fetchone()
    milli = int(float(row[0])) if row and str(row[0]).strip() else default_milli
    return {"key": key, "label": label, "yuan": round(milli / 1000, 2)}


@admin_router.get("/cloud-budget")
def admin_cloud_budget(admin_uid: str = Depends(require_admin)):
    """云唇形花费护栏：单条 / 每日预算，管理员可改（默认 20 / 300 元）。"""
    conn = db.init()
    return {"items": [
        _budget_item(conn, "cloud_job_budget_milli", 20_000, "单条上限"),
        _budget_item(conn, "cloud_daily_budget_milli", 300_000, "每日上限"),
    ]}


@admin_router.patch("/cloud-budget")
def save_cloud_budget(body: CloudBudgetIn,
                      admin_uid: str = Depends(require_admin)):
    conn = db.init()
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for key, yuan in (("cloud_job_budget_milli", body.job_yuan),
                      ("cloud_daily_budget_milli", body.daily_yuan)):
        if yuan is None:
            continue
        conn.execute(
            "INSERT INTO app_settings(key, value, updated_at) VALUES (?,?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
            (key, str(int(round(float(yuan) * 1000))), now))
    conn.commit()
    conn.execute(
        "INSERT INTO admin_audit(id, admin_uid, action, target_type, target_id, "
        "before_json, after_json, created_at) VALUES (?,?,?,?,?,?,?,?)",
        (uuid.uuid4().hex, admin_uid, "cloud_budget.update", "app_settings",
         "cloud_budget", "{}", json.dumps(
             {"job_yuan": body.job_yuan, "daily_yuan": body.daily_yuan},
             ensure_ascii=False, sort_keys=True),
         datetime.now(timezone.utc).isoformat(timespec="seconds")))
    conn.commit()
    return admin_cloud_budget(admin_uid)


@admin_router.patch("/license-product")
def save_license_product(body: LicenseProductIn,
                         admin_uid: str = Depends(require_admin)):
    conn = db.init()
    return sale_tiers.update_license_product(
        conn, admin_uid, body.model_dump(exclude_unset=True))


@admin_router.put("/tiers/models/omnihuman")
def save_omnihuman_credentials(body: OmniHumanCredIn,
                               admin_uid: str = Depends(require_admin)):
    """保存火山 AK/SK 与公网访问地址；留空表示保留原值，绝不回显密钥。"""
    from license import keyring
    fields = {
        "volc_access_key": body.access_key,
        "volc_secret_key": body.secret_key,
        "omnihuman_public_base_url": body.public_base_url,
        "tos_bucket": body.tos_bucket,
        "tos_region": body.tos_region,
    }
    for name, value in fields.items():
        if value is not None and str(value).strip():
            keyring.set_secret(name, str(value).strip())
    from adapters.cloud import omnihuman
    ready, reason = omnihuman.available()
    return {"ok": True, "ready": ready, "reason": reason}


@admin_router.patch("/tiers/{code}")
def update_tier(code: str, body: TierUpdate, admin_uid: str = Depends(require_admin)):
    conn = db.init()
    tier = sale_tiers.update_tier(conn, admin_uid, code, body.model_dump(exclude_unset=True))
    return {"ok": True, "tier": tier}


@admin_router.post("/packages")
def create_package(body: PackageIn, admin_uid: str = Depends(require_admin)):
    conn = db.init()
    package = sale_tiers.create_package(conn, admin_uid, body.model_dump())
    return {"ok": True, "package": package}


@admin_router.patch("/packages/{pid}")
def update_package(pid: str, body: PackageUpdate,
                   admin_uid: str = Depends(require_admin)):
    conn = db.init()
    package = sale_tiers.update_package(conn, admin_uid, pid, body.model_dump(exclude_unset=True))
    return {"ok": True, "package": package}


@admin_router.put("/accounts/{uid}/points")
def adjust_account_points(uid: str, body: PointsAdjustIn,
                          admin_uid: str = Depends(require_admin)):
    conn = db.init()
    before = points.balance(conn, uid)
    after = points.adjust(conn, admin_uid, uid, body.delta, body.note or "")
    sale_tiers._audit(conn, admin_uid, "points.adjust", "account", uid,
                      {"points": before}, {"points": after, "delta": body.delta})
    conn.commit()
    return {"ok": True, "points": after}


@admin_router.patch("/points/rate")
def save_points_rate(body: PointsRateIn, admin_uid: str = Depends(require_admin)):
    conn = db.init()
    before = points.get_rate(conn)
    rate = points.set_rate(conn, body.points_per_yuan)
    sale_tiers._audit(conn, admin_uid, "points.rate", "app_settings", "points_per_yuan",
                      {"points_per_yuan": before}, {"points_per_yuan": rate})
    conn.commit()
    return {"ok": True, "rate": rate}


@admin_router.get("/accounts")
def list_accounts(admin_uid: str = Depends(require_admin)):
    conn = db.init()
    rows = conn.execute(
        "SELECT id, account, nickname, role, created_at FROM users ORDER BY created_at DESC"
    ).fetchall()
    items = []
    for row in rows:
        item = dict(row)
        item["points"] = points.balance(conn, item["id"])
        items.append(item)
    return {"items": items}


@admin_router.get("/audit")
def list_audit(limit: int = 100, admin_uid: str = Depends(require_admin)):
    conn = db.init()
    rows = conn.execute(
        "SELECT * FROM admin_audit ORDER BY created_at DESC LIMIT ?", (max(1, min(limit, 500)),)
    ).fetchall()
    return {"items": [dict(r) for r in rows]}


# ---------- 先做后付：待支付清单 ----------

@router.get("/unpaid")
def my_unpaid():
    return unpaid.pending_total(db.init(), identity.uid())


@admin_router.get("/unpaid")
def admin_unpaid(state: str = "pending", admin_uid: str = Depends(require_admin)):
    return {"items": unpaid.list_for_admin(db.init(), state)}


class UnpaidConfirmIn(BaseModel):
    note: Optional[str] = None


@admin_router.post("/previews/backfill")
def admin_backfill_previews(limit: int = 50, admin_uid: str = Depends(require_admin)):
    """历史项目补转码预览版（未付费项目必须有 preview 才能看片）。"""
    from ..services import previews
    return previews.backfill(db.init(), limit)


@admin_router.post("/unpaid/{rid}/confirm")
def admin_confirm_unpaid(rid: str, body: UnpaidConfirmIn,
                         admin_uid: str = Depends(require_admin)):
    conn = db.init()
    row = unpaid.confirm_paid(conn, admin_uid, rid, body.note or "")
    sale_tiers._audit(conn, admin_uid, "unpaid.confirm", "unpaid", rid,
                      {"state": "pending"}, {"state": "paid", "amount_cents": row["amount_cents"]})
    conn.commit()
    return row


@admin_router.post("/unpaid/{rid}/void")
def admin_void_unpaid(rid: str, admin_uid: str = Depends(require_admin)):
    conn = db.init()
    row = unpaid.void_pending(conn, admin_uid, rid)
    sale_tiers._audit(conn, admin_uid, "unpaid.void", "unpaid", rid,
                      {"state": "pending"}, {"state": "void"})
    conn.commit()
    return row


class InviteCreateIn(BaseModel):
    count: int = 10
    note: str = ""


@admin_router.post("/invites")
def admin_create_invites(body: InviteCreateIn, admin_uid: str = Depends(require_admin)):
    return {"items": invites.create_codes(db.init(), admin_uid, body.count, body.note)}


@admin_router.get("/invites")
def admin_list_invites(admin_uid: str = Depends(require_admin)):
    return {"items": invites.list_codes(db.init())}
