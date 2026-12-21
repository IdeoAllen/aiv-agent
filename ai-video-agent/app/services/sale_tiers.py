"""三档售卖账册：档位、套餐、积分钱包扣费与订单到账。"""
from __future__ import annotations

import json
import math
import os
import sqlite3
import uuid
from datetime import datetime, timezone
from typing import Optional

from fastapi import HTTPException

from .. import config
from . import points

TIER_CODES = ("ordinary", "enhanced", "high_quality")

# 按成片时长计费（owner 2026-12-18）：档位只维护「每分钟积分」，价 = 每分钟积分
# × 真实秒数 ÷ 60。下单时先按文案估一个秒数扣费，成片出来按实测多退少补，
# 对用户始终只有一个数：本条多少秒、多少积分。
MIN_ESTIMATE_SECONDS = 15      # 预估下限：文案再短也按 15 秒估，避免几秒测试片
CHARS_PER_SECOND = 4.5         # 中文口播语速（字/秒），只用于下单预估，绝不当收费依据

# 档位模型的对外说法（和真实引擎一一对应，后台改档位模型编码后标签跟着变）
MODEL_LABEL = {
    "default": "本机唇形引擎",
    "dashscope_lipsync": "百炼云唇形",
    "omnihuman_2": "火山 OmniHuman 2",
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _audit(conn: sqlite3.Connection, admin_uid: str, action: str,
           target_type: str, target_id: str, before: dict, after: dict) -> None:
    conn.execute(
        "INSERT INTO admin_audit(id, admin_uid, action, target_type, target_id, "
        "before_json, after_json, created_at) VALUES (?,?,?,?,?,?,?,?)",
        (uuid.uuid4().hex, admin_uid, action, target_type, target_id,
         json.dumps(before, ensure_ascii=False, sort_keys=True),
         json.dumps(after, ensure_ascii=False, sort_keys=True), _now()))


def _tier_dict(row: sqlite3.Row, include_cost: bool = True) -> dict:
    out = dict(row)
    out["enabled"] = bool(out["enabled"])
    if not include_cost:
        out.pop("model_cost_cents", None)
        out.pop("model_code", None)
    return out


def get_tier(conn: sqlite3.Connection, code: str) -> dict:
    row = conn.execute("SELECT * FROM sale_tiers WHERE code=?", (code,)).fetchone()
    if row is None:
        raise HTTPException(400, "档位不存在")
    return _tier_dict(row)


def points_per_minute(tier: dict) -> int:
    """档位计价单价（积分/分钟）；老库未填时回落「每次积分」，口径仍是每分钟。"""
    ppm = int(tier.get("points_per_minute") or 0)
    return ppm if ppm > 0 else int(tier.get("point_cost") or 0)


def estimate_seconds(text) -> int:
    """按文案字数估一个秒数，只用于下单预扣；真实收费以成片实测为准。"""
    chars = len("".join(str(text or "").split()))
    return max(MIN_ESTIMATE_SECONDS, int(math.ceil(chars / CHARS_PER_SECOND)))


def cost_of(ppm: int, seconds: float) -> int:
    """价 = 每分钟积分 × 秒数 ÷ 60，向上取整到积分（不足 1 积分按 1 积分）。"""
    if ppm <= 0:
        return 0
    if seconds <= 0:
        return 0
    return max(1, int(math.ceil(float(seconds) * ppm / 60.0 - 1e-9)))


def project_seconds(conn: sqlite3.Connection, project_id: str) -> float:
    """成片真实秒数：口播音频时长即成片长度，tts 优先，其次 avatar 环节产物。"""
    for stage in ("tts", "avatar"):
        row = conn.execute(
            "SELECT result_json FROM jobs WHERE project_id=? AND stage=? "
            "AND state='succeeded' AND result_json IS NOT NULL "
            "ORDER BY finished_at DESC, created_at DESC LIMIT 1",
            (project_id, stage)).fetchone()
        if not row or not row["result_json"]:
            continue
        try:
            data = json.loads(row["result_json"])
        except (TypeError, ValueError):
            continue
        for box in ("payload", "metadata"):
            value = (data.get(box) or {}).get("duration")
            try:
                value = float(value or 0)
            except (TypeError, ValueError):
                value = 0.0
            if value > 0:
                return value
    return 0.0


def list_tiers(conn: sqlite3.Connection, include_disabled: bool = False,
               include_cost: bool = True) -> list[dict]:
    sql = "SELECT * FROM sale_tiers"
    if not include_disabled:
        sql += " WHERE enabled=1"
    sql += " ORDER BY sort_order, code"
    return [_tier_dict(r, include_cost=include_cost)
            for r in conn.execute(sql).fetchall()]


def model_status(model_code: str) -> dict:
    """档位模型是否具备真实生成条件；用于上架校验与管理端展示。"""
    if model_code == "omnihuman_2":
        from adapters.cloud import omnihuman
        ready, reason = omnihuman.available()
        return {"code": model_code, "ready": ready, "reason": reason}
    if model_code in ("default", "dashscope_lipsync"):
        return {"code": model_code, "ready": True, "reason": ""}
    return {"code": model_code, "ready": False, "reason": "该模型尚未接入"}


def model_label(model_code: str) -> str:
    """给客户看的模型标签：只说这套档位用哪套引擎，不暴露成本。"""
    code = (model_code or "").strip()
    if code == "default" and config.is_saas():
        # Web 版客户机没有本地模型，普通档同样走云唇形
        return "百炼云唇形"
    return MODEL_LABEL.get(code, "未接入")


def engine_of(code: str) -> str:
    """档位真实使用的生成引擎（provider）；未接入或沿用本地管线的返回空串。"""
    try:
        route = avatar_route(code)
    except HTTPException:
        return ""
    return str(route.get("provider") or "")


def same_engine_tier(conn: sqlite3.Connection, code: str) -> dict | None:
    """找在售且与目标档同引擎的档位：上架它等于多收钱、成片不变。"""
    mine = engine_of(code)
    if not mine:
        return None
    for row in list_tiers(conn, include_disabled=True):
        if row["code"] != code and row["enabled"] and engine_of(row["code"]) == mine:
            return row
    return None


def update_tier(conn: sqlite3.Connection, admin_uid: str, code: str,
                changes: dict) -> dict:
    before = get_tier(conn, code)
    allowed = {"name", "description", "model_cost_cents", "unit_price_cents",
               "point_cost", "points_per_minute", "default_trial_count", "enabled"}
    values = {k: v for k, v in changes.items() if k in allowed and v is not None}
    for key in ("model_cost_cents", "unit_price_cents", "point_cost",
                "points_per_minute", "default_trial_count"):
        if key in values and (not isinstance(values[key], int) or values[key] < 0):
            raise HTTPException(400, f"{key} 必须为非负整数")
    if "point_cost" in values and values["point_cost"] <= 0:
        raise HTTPException(400, "单次充值积分必须为正整数")
    if "points_per_minute" in values and values["points_per_minute"] <= 0:
        raise HTTPException(400, "每分钟积分必须为正整数")
    if "model_cost_cents" in values:
        cost = values["model_cost_cents"]
        # 加强档与标准档同用百炼云唇形（0.08 元/秒 = 4.8 元/分钟），区间下限跟着对齐
        valid = ((code == "ordinary" and cost < 500)
                 or (code == "enhanced" and 480 <= cost <= 1000)
                 or (code == "high_quality" and cost > 2000))
        if not valid:
            raise HTTPException(400, "模型成本不在该档位约定区间：普通<5元，加强4.8–10元，高品质>20元")
    if "name" in values and not str(values["name"]).strip():
        raise HTTPException(400, "档位名称不能为空")
    if "enabled" in values:
        values["enabled"] = 1 if values["enabled"] else 0
        if values["enabled"]:
            status = model_status(before["model_code"])
            if not status["ready"]:
                raise HTTPException(
                    400, f"该档位模型未就绪，不能上架：{status['reason']}")
            dup = same_engine_tier(conn, code)
            if dup:
                raise HTTPException(
                    400, f"与在售档位「{dup['name']}」用的是同一套生成引擎，"
                         "上架只会多收钱、成片完全一样；请先给它指定差异化模型再上架")
    if values:
        values["updated_at"] = _now()
        assignments = ",".join(f"{k}=?" for k in values)
        conn.execute(f"UPDATE sale_tiers SET {assignments} WHERE code=?",
                     tuple(values.values()) + (code,))
        after = get_tier(conn, code)
        _audit(conn, admin_uid, "tier.update", "tier", code, before, after)
        conn.commit()
    return get_tier(conn, code)


def avatar_route(tier_code: str) -> dict:
    """返回 avatar stage 的真实模型路由；普通档空字典表示完全沿用原管线。"""
    if tier_code == "ordinary":
        # Web 版（saas）客户机没有本地模型：普通档也走云唇形；
        # 本地终身版保持零回归，继续沿用原管线。
        if config.is_saas():
            return {"manual_override": "cloud", "provider": "dashscope"}
        return {}
    if tier_code == "enhanced":
        return {"manual_override": "cloud", "provider": "dashscope"}
    if tier_code == "high_quality":
        return {"manual_override": "cloud", "provider": "omnihuman"}
    raise HTTPException(503, "该档位模型尚未接入，暂不可生成")


def require_generatable(conn: sqlite3.Connection, code: str) -> dict:
    tier = get_tier(conn, code)
    if not tier["enabled"]:
        raise HTTPException(409, "该档位已下架，暂不可生成或购买")
    return tier


def wallet(conn: sqlite3.Connection, uid: str) -> dict:
    """站内余额唯一口径：积分钱包（整数、永久有效）。"""
    return {"points": points.balance(conn, uid), "rate": points.get_rate(conn)}


def _insert_paid_batch(conn: sqlite3.Connection, uid: str, tier_code: str,
                       count: int, validity_days: Optional[int], source_type: str,
                       source_id: Optional[str]) -> str:
    """历史按条批次写入（仅供历史迁移脚本调用；现行到账走积分）。"""
    if count <= 0:
        raise HTTPException(400, "到账条数必须为正整数")
    from datetime import timedelta
    now = datetime.now(timezone.utc)
    expires = (now + timedelta(days=validity_days)).isoformat(timespec="seconds") \
        if validity_days else None
    bid = uuid.uuid4().hex
    conn.execute(
        "INSERT INTO credit_batches(id, user_id, tier_code, total_count, remaining_count, "
        "source_type, source_id, purchased_at, expires_at) VALUES (?,?,?,?,?,?,?,?,?)",
        (bid, uid, tier_code, count, count, source_type, source_id,
         now.isoformat(timespec="seconds"), expires))
    return bid


def reserve(conn: sqlite3.Connection, uid: str, tier_code: str,
            seconds: Optional[float] = None) -> Optional[str]:
    """按下单预估秒数扣积分并记凭据；积分不足返回 None，档位下架抛 409。

    seconds 是文案估出来的秒数（只用于预估），成片出来由 settle 按实测结算。
    凭据里快照当时的单价，后台调价不影响在途订单。
    """
    tier = require_generatable(conn, tier_code)
    ppm = points_per_minute(tier)
    if ppm <= 0:
        raise HTTPException(409, "该档位每分钟积分未配置，暂不可生成")
    est = float(seconds) if seconds and float(seconds) > 0 else MIN_ESTIMATE_SECONDS
    cost = cost_of(ppm, est)
    if cost <= 0:
        raise HTTPException(409, "该档位每分钟积分未配置，暂不可生成")
    charge_id = uuid.uuid4().hex
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            "INSERT INTO reservations(id, user_id, tier_code, status, created_at, "
            "points_cost, price_per_minute) VALUES (?,?,?,'reserved',?,?,?)",
            (charge_id, uid, tier_code, _now(), cost, ppm))
        if not points.debit(conn, uid, cost, "consume", "reservation", charge_id,
                            f"{tier['name']}档 {est:.0f} 秒 · {cost} 积分"):
            conn.rollback()
            return None
        conn.commit()
        return charge_id
    except Exception:
        conn.rollback()
        raise


def reservation_items(conn: sqlite3.Connection, charge_id: str) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT * FROM reservation_items WHERE reservation_id=? ORDER BY id",
        (charge_id,)).fetchall()]


def settle(conn: sqlite3.Connection, charge_id: str,
           seconds: Optional[float] = None) -> bool:
    """成片成功后按真实秒数结算：多退少补，只动差额。

    - seconds 未知（老流程/读不到时长）→ 按已扣金额结账，不再补退。
    - 差额退回记为 refund，差额补扣记为 consume，ref 带 :back / :delta 后缀，
      天然幂等；状态条件保证重复结算不会重复加减。
    """
    row = conn.execute(
        "SELECT user_id, tier_code, points_cost, price_per_minute FROM reservations "
        "WHERE id=? AND status='reserved'", (charge_id,)).fetchone()
    if row is None:
        return False
    charged = int(row["points_cost"] or 0)
    ppm = int(row["price_per_minute"] or 0)
    if ppm <= 0:
        ppm = points_per_minute(get_tier(conn, row["tier_code"]))
    actual = float(seconds or 0)
    final = cost_of(ppm, actual) if actual > 0 else charged
    conn.execute("BEGIN IMMEDIATE")
    try:
        cur = conn.execute(
            "UPDATE reservations SET status='succeeded', resolved_at=?, seconds=?, "
            "points_cost=? WHERE id=? AND status='reserved'",
            (_now(), round(actual, 3) if actual > 0 else None, final, charge_id))
        if cur.rowcount != 1:
            conn.rollback()
            return False
        delta = final - charged
        if delta > 0:
            # 成片比预估长：补扣差额；余额不够就按已扣金额结账，不卡住交付。
            if not points.debit(conn, row["user_id"], delta, "consume", "reservation",
                                f"{charge_id}:delta",
                                f"实际 {actual:.0f} 秒，补扣 {delta} 积分"):
                final = charged
                conn.execute("UPDATE reservations SET points_cost=? WHERE id=?",
                             (final, charge_id))
        elif delta < 0:
            points.credit(conn, row["user_id"], -delta, "refund", "reservation",
                          f"{charge_id}:back",
                          f"实际 {actual:.0f} 秒，退回 {-delta} 积分")
        if actual > 0:
            # 流水说明写成人话：本条 42 秒 · 56 积分（不出现预扣/结算这类术语）
            conn.execute(
                "UPDATE points_ledger SET note=? WHERE ref_type='reservation' "
                "AND ref_id=? AND reason='consume'",
                (f"本条 {actual:.0f} 秒 · {final} 积分", charge_id))
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise


def refund(conn: sqlite3.Connection, charge_id: str) -> bool:
    """未产出成片时按原扣费金额退回积分；状态条件保证重复退款不重复加。"""
    conn.execute("BEGIN IMMEDIATE")
    try:
        cur = conn.execute(
            "UPDATE reservations SET status='refunded', resolved_at=? "
            "WHERE id=? AND status='reserved'", (_now(), charge_id))
        if cur.rowcount != 1:
            conn.rollback()
            return False
        row = conn.execute(
            "SELECT user_id, points_cost FROM reservations WHERE id=?", (charge_id,)).fetchone()
        cost = int(row["points_cost"] or 0)
        if cost > 0:
            points.credit(conn, row["user_id"], cost, "refund", "reservation", charge_id,
                          "生成失败退回")
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise


def _package_dict(row: sqlite3.Row) -> dict:
    out = dict(row)
    out["enabled"] = bool(out["enabled"])
    return out


def get_license_product(conn: sqlite3.Connection) -> dict:
    """本机永久授权商品（买断）：价格、显存要求、有效期均由管理员维护。"""
    row = conn.execute("SELECT * FROM sale_license WHERE id='default'").fetchone()
    if not row:
        return {"id": "default", "title": "本机永久授权", "price_cents": 0,
                "vram_gb": 8, "validity_days": 0, "enabled": False}
    out = dict(row)
    out["enabled"] = bool(out["enabled"])
    if config.is_saas():
        # Web 版不卖「本机永久授权」，卖的是积分；避免售卖页出现买断商品。
        out["enabled"] = False
    return out


def update_license_product(conn: sqlite3.Connection, admin_uid: str,
                           changes: dict) -> dict:
    before = get_license_product(conn)
    allowed = {"title", "price_cents", "vram_gb", "validity_days", "enabled"}
    values = {k: v for k, v in changes.items() if k in allowed and v is not None}
    for key in ("price_cents", "vram_gb", "validity_days"):
        if key in values and (not isinstance(values[key], int) or values[key] < 0):
            raise HTTPException(400, f"{key} 必须为非负整数")
    if "title" in values and not str(values["title"]).strip():
        raise HTTPException(400, "授权名称不能为空")
    if "enabled" in values:
        values["enabled"] = 1 if values["enabled"] else 0
    if values:
        values["updated_at"] = _now()
        assignments = ",".join(f"{k}=?" for k in values)
        conn.execute(f"UPDATE sale_license SET {assignments} WHERE id='default'",
                     tuple(values.values()))
        after = get_license_product(conn)
        _audit(conn, admin_uid, "license_product.update", "license", "default", before, after)
        conn.commit()
        return after
    return before


def list_packages(conn: sqlite3.Connection, tier_code: Optional[str] = None,
                  include_disabled: bool = False) -> list[dict]:
    where, args = [], []
    if tier_code:
        where.append("tier_code=?")
        args.append(tier_code)
    if not include_disabled:
        where.append("enabled=1")
    sql = "SELECT * FROM sale_packages"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY point_amount, created_at DESC"
    return [_package_dict(r) for r in conn.execute(sql, args).fetchall()]


def _check_package(data: dict, partial: bool = False) -> None:
    amount = data.get("point_amount")
    if amount is not None or not partial:
        if not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0:
            raise HTTPException(400, "套餐积分必须为正整数")
    price = data.get("price_cents")
    if price is not None or not partial:
        if not isinstance(price, int) or isinstance(price, bool) or price < 0:
            raise HTTPException(400, "套餐价格必须为非负整数")


def create_package(conn: sqlite3.Connection, admin_uid: str, data: dict) -> dict:
    """充值套餐 = 固定积分 + 售价（积分钱包统一，不再按档位分账）。"""
    _check_package(data)
    name = str(data.get("name") or "").strip()
    if not name:
        raise HTTPException(400, "套餐名称不能为空")
    pid = uuid.uuid4().hex
    now = _now()
    conn.execute(
        "INSERT INTO sale_packages(id, tier_code, name, credit_count, validity_days, "
        "price_cents, enabled, created_at, updated_at, point_amount) "
        "VALUES (?,?,?,0,0,?,?,?,?,?)",
        (pid, data.get("tier_code") or "ordinary", name, data["price_cents"],
         1 if data.get("enabled", True) else 0, now, now, data["point_amount"]))
    after = _package_dict(conn.execute(
        "SELECT * FROM sale_packages WHERE id=?", (pid,)).fetchone())
    _audit(conn, admin_uid, "package.create", "package", pid, {}, after)
    conn.commit()
    return after


def update_package(conn: sqlite3.Connection, admin_uid: str, pid: str,
                   changes: dict) -> dict:
    row = conn.execute("SELECT * FROM sale_packages WHERE id=?", (pid,)).fetchone()
    if row is None:
        raise HTTPException(404, "套餐不存在")
    before = _package_dict(row)
    allowed = {"name", "point_amount", "price_cents", "enabled"}
    values = {k: v for k, v in changes.items() if k in allowed and v is not None}
    _check_package(values, partial=True)
    if "enabled" in values:
        values["enabled"] = 1 if values["enabled"] else 0
    if values:
        values["updated_at"] = _now()
        conn.execute(
            f"UPDATE sale_packages SET {','.join(f'{k}=?' for k in values)} WHERE id=?",
            tuple(values.values()) + (pid,))
        after = _package_dict(conn.execute(
            "SELECT * FROM sale_packages WHERE id=?", (pid,)).fetchone())
        _audit(conn, admin_uid, "package.update", "package", pid, before, after)
        conn.commit()
    return _package_dict(conn.execute(
        "SELECT * FROM sale_packages WHERE id=?", (pid,)).fetchone())


def payment_configured(provider: str) -> bool:
    required = {
        "wechat": ("AIV_WECHAT_APPID", "AIV_WECHAT_MCHID",
                   "AIV_WECHAT_PRIVATE_KEY_PATH", "AIV_WECHAT_SERIAL_NO",
                   "AIV_WECHAT_API_V3_KEY", "AIV_WECHAT_NOTIFY_URL"),
        "alipay": ("AIV_ALIPAY_APPID", "AIV_ALIPAY_PRIVATE_KEY_PATH",
                   "AIV_ALIPAY_PUBLIC_KEY_PATH", "AIV_ALIPAY_NOTIFY_URL"),
    }.get(provider)
    return bool(required and all(os.environ.get(k, "").strip() for k in required))


def create_order(conn: sqlite3.Connection, uid: str, tier_code: Optional[str],
                 package_id: Optional[str], provider: str) -> dict:
    if provider not in ("wechat", "alipay", "offline"):
        raise HTTPException(400, "不支持的支付方式")
    package = None
    if package_id:
        rows = list_packages(conn, include_disabled=True)
        package = next((x for x in rows if x["id"] == package_id), None)
        if package is None or not package["enabled"]:
            raise HTTPException(404, "套餐不存在或已下架")
        tier_code = package["tier_code"]
    tier = require_generatable(conn, tier_code or "ordinary")
    # 线下转账（对公/扫码）不依赖商户号：下单后由管理员在后台确认到账，
    # 到账仍走同一个 fulfill_paid_order，积分与流水口径与在线支付完全一致。
    if provider != "offline" and not payment_configured(provider):
        raise HTTPException(503, "在线支付未配置商户参数，暂不可购买；未创建订单、未扣款")
    point_amount = int(package["point_amount"]) if package else int(tier["point_cost"])
    price_cents = int(package["price_cents"]) if package else int(tier["unit_price_cents"])
    if point_amount <= 0 or price_cents <= 0:
        raise HTTPException(409, "该商品积分或价格未配置，暂不可购买")
    oid = uuid.uuid4().hex
    conn.execute(
        "INSERT INTO orders(id, user_id, tier_code, package_id, credit_count, validity_days, "
        "quantity, unit_price_cents, total_amount_cents, status, payment_provider, created_at, "
        "points) VALUES (?,?,?,?,0,0,1,?,?,'pending',?,?,?)",
        (oid, uid, tier_code, package_id, price_cents, price_cents, provider, _now(),
         point_amount))
    conn.commit()
    return dict(conn.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone())


def create_license_order(conn: sqlite3.Connection, uid: str, provider: str) -> dict:
    """买断授权订单：付款成功后由回调签发绑定本机的激活码。"""
    if provider not in ("wechat", "alipay", "offline"):
        raise HTTPException(400, "不支持的支付方式")
    product = get_license_product(conn)
    if not product["enabled"]:
        raise HTTPException(409, "买断授权尚未上架")
    if int(product["price_cents"]) <= 0:
        raise HTTPException(409, "买断授权价格未配置")
    if provider != "offline" and not payment_configured(provider):
        raise HTTPException(503, "在线支付未配置商户参数，暂不可购买；未创建订单、未扣款")
    from license import machine_id as _mid
    oid = uuid.uuid4().hex
    conn.execute(
        "INSERT INTO orders(id, user_id, tier_code, package_id, credit_count, validity_days, "
        "quantity, unit_price_cents, total_amount_cents, status, payment_provider, created_at, "
        "product_type, machine_fp) "
        "VALUES (?,?,?,?,?,?,?,?,?,'pending',?,?,?,?)",
        (oid, uid, "ordinary", None, 0, int(product["validity_days"] or 0), 1,
         int(product["price_cents"]), int(product["price_cents"]), provider, _now(),
         "license", _mid.machine_fingerprint()))
    conn.commit()
    return dict(conn.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone())


def fulfill_paid_order(conn: sqlite3.Connection, order_id: str, event_id: str,
                       provider_trade_no: str) -> bool:
    """仅供验签成功的支付通知调用；同一事件/订单幂等到账。"""
    conn.execute("BEGIN IMMEDIATE")
    try:
        if conn.execute("SELECT 1 FROM payment_events WHERE event_id=?", (event_id,)).fetchone():
            conn.rollback()
            return False
        order = conn.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
        if order is None:
            raise HTTPException(404, "订单不存在")
        if order["status"] == "paid":
            conn.rollback()
            return False
        if order["status"] != "pending":
            raise HTTPException(409, "订单当前状态不可到账")
        now = _now()
        if (order["product_type"] if "product_type" in order.keys() else "credits") == "license":
            from license import issue as _issue
            days = int(order["validity_days"] or 0) or 3650
            code = _issue.issue(machine_fp=order["machine_fp"] or "",
                                license_id=order_id[:12], tier="buyout",
                                days=days, role="admin")
            conn.execute(
                "UPDATE orders SET status='paid', provider_trade_no=?, paid_at=?, "
                "license_code=? WHERE id=?", (provider_trade_no, now, code, order_id))
        else:
            conn.execute(
                "UPDATE orders SET status='paid', provider_trade_no=?, paid_at=? WHERE id=?",
                (provider_trade_no, now, order_id))
            amount = int(order["points"] or 0)
            if amount <= 0:
                # 兼容历史订单：按条数 × 该档积分单价折算
                amount = int(order["credit_count"] or 0) * int(
                    get_tier(conn, order["tier_code"])["point_cost"])
            if amount <= 0:
                raise HTTPException(409, "订单积分数量为 0，无法到账")
            points.credit(conn, order["user_id"], amount, "recharge", "order", order_id,
                          "订单支付到账")
        conn.execute(
            "INSERT INTO payment_events(event_id, order_id, provider, processed_at) VALUES (?,?,?,?)",
            (event_id, order_id, order["payment_provider"], now))
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise


def confirm_offline_order(conn: sqlite3.Connection, admin_uid: str, order_id: str,
                          note: str = "") -> dict:
    """线下转账订单人工确认到账（没有商户号时的唯一收款通路）。

    到账动作仍复用 fulfill_paid_order：同一事务里写 payment_events + 积分流水，
    重复点击因订单状态与事件唯一性双重幂等，不会重复加积分。
    """
    row = conn.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "订单不存在")
    if row["status"] == "paid":
        raise HTTPException(409, "该订单已到账，无需重复确认")
    if row["status"] != "pending":
        raise HTTPException(409, "该订单当前状态不可确认到账")
    if (row["payment_provider"] or "") != "offline":
        raise HTTPException(409, "仅线下转账订单可人工确认；在线支付以渠道回调为准")
    fulfill_paid_order(conn, order_id, f"manual:{order_id}", f"manual:{admin_uid}")
    _audit(conn, admin_uid, "order.confirm", "order", order_id,
           {"status": "pending"},
           {"status": "paid", "total_amount_cents": row["total_amount_cents"],
            "points": row["points"], "note": note})
    conn.commit()
    return dict(conn.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone())

