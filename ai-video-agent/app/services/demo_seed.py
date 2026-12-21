"""首次启动的销售演示数据：让「客户 / 套餐 / 订单 / 余额 / 充值记录 / 消费记录」
开箱就是一套完整的、账目自洽的案例，而不是一屏空表格。

口径（与真实链路一致，不造孤立数字）：
- 余额只由 points_ledger 推导：赠送到账 → 订单充值 → 消费预扣 → 失败退回，
  按时间顺序逐条写流水，钱包余额等于流水累计，绝不出现「有余额没流水」。
- 每笔订单都有对应的 recharge 流水（ref_type='order'）；每笔消费都有对应的
  succeeded 预留记录（毛利看板按它算已出片条数），失败退回是 refunded 预留。
- 只在「库里还没有任何订单」时写一次；已有真实数据的库一律不动。
- 关掉：AIV_DEMO_SEED=0（多用户 SaaS 态默认不写，避免把演示客户混进真实账）。
"""
from __future__ import annotations

import os
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone

# (账号, 昵称, 注册于几天前)：三条不同生命周期的客户档案，覆盖「刚充值 / 用完再充 / 有退款」
DEMO_USERS = (
    ("demo_lin", "林女士 · 美妆代运营", 46),
    ("demo_chen", "陈先生 · 口播博主", 31),
    ("demo_wang", "王老师 · 职业教育", 18),
)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def _enabled(conn: sqlite3.Connection) -> bool:
    flag = os.environ.get("AIV_DEMO_SEED", "").strip().lower()
    if flag in ("0", "false", "no", "off"):
        return False
    from .. import identity
    if identity.is_multi():
        return False
    if flag in ("1", "true", "yes", "on"):
        return True
    # 只在「全新建库」时播种：已经有订单或项目的库一律视为真实使用中，绝不写入演示客户。
    if conn.execute("SELECT 1 FROM orders LIMIT 1").fetchone():
        return False
    return not conn.execute("SELECT 1 FROM projects LIMIT 1").fetchone()


def _wallet(conn: sqlite3.Connection, uid: str) -> int:
    row = conn.execute("SELECT balance FROM points_wallets WHERE user_id=?", (uid,)).fetchone()
    return int(row["balance"]) if row else 0


def _post(conn: sqlite3.Connection, uid: str, delta: int, reason: str,
          ref_type: str | None, ref_id: str | None, note: str, at: str) -> int:
    """写一条流水并同步钱包余额（与 points 服务同口径：先流水、后余额）。"""
    balance = max(0, _wallet(conn, uid) + int(delta))
    conn.execute(
        "INSERT INTO points_ledger(user_id, delta, balance_after, reason, ref_type, ref_id, "
        "note, created_at) VALUES (?,?,?,?,?,?,?,?)",
        (uid, int(delta), balance, reason, ref_type, ref_id, note, at))
    conn.execute(
        "INSERT INTO points_wallets(user_id, balance, updated_at) VALUES (?,?,?) "
        "ON CONFLICT(user_id) DO UPDATE SET balance=excluded.balance, "
        "updated_at=excluded.updated_at", (uid, balance, at))
    return balance


def _ensure_user(conn: sqlite3.Connection, uid: str, account: str, nickname: str,
                 created_at: str) -> None:
    if conn.execute("SELECT 1 FROM users WHERE id=?", (uid,)).fetchone():
        return
    conn.execute(
        "INSERT INTO users(id, channel, account, nickname, role, created_at, last_login_at) "
        "VALUES (?, 'account', ?, ?, 'user', ?, ?)",
        (uid, account, nickname, created_at, created_at))


def _order(conn: sqlite3.Connection, uid: str, package, tier, points: int, cents: int,
           created_at: str, paid: bool, provider: str = "offline") -> str:
    oid = uuid.uuid4().hex
    conn.execute(
        "INSERT INTO orders(id, user_id, tier_code, package_id, credit_count, validity_days, "
        "quantity, unit_price_cents, total_amount_cents, status, payment_provider, created_at, "
        "paid_at, provider_trade_no, points, product_type) "
        "VALUES (?,?,?,?,0,0,1,?,?,?,?,?,?,?,?,'credits')",
        (oid, uid, "ordinary", package["id"] if package else None, cents, cents,
         "paid" if paid else "pending", provider, created_at,
         created_at if paid else None,
         f"demo-{oid[:10]}" if paid else None, points))
    if paid:
        _post(conn, uid, points, "recharge", "order", oid,
              (package["name"] if package else "标准档单条"), created_at)
    return oid


def _consume(conn: sqlite3.Connection, uid: str, tier, at: str, refund: bool = False) -> None:
    rid = uuid.uuid4().hex
    cost = int(tier["point_cost"] or 0)
    conn.execute(
        "INSERT INTO reservations(id, user_id, tier_code, status, created_at, resolved_at, "
        "points_cost) VALUES (?,?,?,?,?,?,?)",
        (rid, uid, tier["code"], "refunded" if refund else "succeeded", at, at, cost))
    _post(conn, uid, -cost, "consume", "reservation", rid, f"{tier['name']}档生成预扣", at)
    if refund:
        _post(conn, uid, cost, "refund", "reservation", rid, "生成失败退回", at)


def seed(conn: sqlite3.Connection) -> dict:
    """写一套演示销售数据；已有订单返回 seeded=False。"""
    if not _enabled(conn):
        return {"seeded": False}
    tier = conn.execute(
        "SELECT * FROM sale_tiers WHERE code='ordinary'").fetchone()
    if tier is None:
        return {"seeded": False}
    packages = conn.execute(
        "SELECT * FROM sale_packages WHERE enabled=1 AND point_amount>0 "
        "ORDER BY point_amount").fetchall()
    now = datetime.now(timezone.utc)
    welcome = int(tier["default_trial_count"] or 0) * int(tier["point_cost"] or 0)

    conn.execute("BEGIN IMMEDIATE")
    try:
        # 本机（单机态真实操作人）先建号：客户自己点「充值 / 制作」用的就是这条钱包。
        from .. import identity
        _ensure_user(conn, identity.LOCAL_UID, "本机", "本机", _iso(now - timedelta(days=7)))
        if welcome > 0 and not conn.execute(
                "SELECT 1 FROM points_wallets WHERE user_id=?", (identity.LOCAL_UID,)).fetchone():
            _post(conn, identity.LOCAL_UID, welcome, "welcome", "wallet", identity.LOCAL_UID,
                  "新用户赠送积分", _iso(now - timedelta(days=7)))
        _seed_local(conn, tier, packages, now)

        for index, (account, nickname, days) in enumerate(DEMO_USERS):
            uid = f"demo-{account}"
            birth = now - timedelta(days=days)
            _ensure_user(conn, uid, account, nickname, _iso(birth))
            if welcome > 0:
                _post(conn, uid, welcome, "welcome", "wallet", uid, "新用户赠送积分", _iso(birth))
            _seed_customer(conn, uid, tier, packages, now, days, index)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return {"seeded": True, "users": len(DEMO_USERS) + 1,
            "orders": conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]}


def _pick(packages, index: int):
    """按积分从小到大取套餐，取不到就返回 None（退化为单条订单）。"""
    if not packages:
        return None
    return packages[min(index, len(packages) - 1)]


def _buy(conn: sqlite3.Connection, uid: str, pkg, tier, at: str, paid: bool = True) -> str:
    if pkg is not None:
        return _order(conn, uid, pkg, tier, int(pkg["point_amount"]),
                      int(pkg["price_cents"]), at, paid)
    return _order(conn, uid, None, tier, int(tier["point_cost"]),
                  int(tier["unit_price_cents"]), at, paid)


def _seed_local(conn: sqlite3.Connection, tier, packages, now: datetime) -> None:
    from .. import identity
    uid = identity.LOCAL_UID
    _buy(conn, uid, _pick(packages, 0), tier, _iso(now - timedelta(days=10)))
    # 本机留一段连续使用记录：客户打开「我的」就能看到真实节奏的消费流水
    for i in range(9):
        _consume(conn, uid, tier, _iso(now - timedelta(days=9 - i, hours=3)))


def _seed_customer(conn: sqlite3.Connection, uid: str, tier, packages,
                   now: datetime, days: int, index: int) -> None:
    """三位客户各走一条不同的路径：用完再充 / 稳定小额 / 大额且有退款。"""
    big = _pick(packages, len(packages) - 1)
    mid = _pick(packages, 0)
    if index == 0:      # 林女士：两次充值 + 一条待确认订单 + 高频消费
        _buy(conn, uid, mid, tier, _iso(now - timedelta(days=days - 6)))
        _buy(conn, uid, big, tier, _iso(now - timedelta(days=21)))
        _buy(conn, uid, mid, tier, _iso(now - timedelta(days=1, hours=3)), paid=False)
        for i in range(14):
            _consume(conn, uid, tier, _iso(now - timedelta(days=18 - i, hours=i % 5)))
    elif index == 1:    # 陈先生：稳定小额，够用即止
        _buy(conn, uid, mid, tier, _iso(now - timedelta(days=days - 5)))
        _buy(conn, uid, mid, tier, _iso(now - timedelta(days=12)))
        for i in range(6):
            _consume(conn, uid, tier, _iso(now - timedelta(days=10 - i, hours=2)))
    else:               # 王老师：大额充值 + 一次失败退回
        _buy(conn, uid, big, tier, _iso(now - timedelta(days=days - 6)))
        for i in range(9):
            _consume(conn, uid, tier, _iso(now - timedelta(days=9 - i, hours=1)))
        _consume(conn, uid, tier, _iso(now - timedelta(days=2)), refund=True)
