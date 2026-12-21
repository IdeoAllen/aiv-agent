"""站内积分钱包：充值、消费、退款、流水（虚拟货币）。

约束（owner 2026-12-16）：
- 一个账号一个钱包，站内余额只有积分一个口径（不按档位分账）。
- 积分只允许整数，余额永不为负，不清零、不设有效期。
- 每次余额变动都必须与流水同事务写入；流水 (ref_type, ref_id, reason) 唯一，
  重复支付回调 / 重复退款不会重复加减。
"""
from __future__ import annotations

import sqlite3
import uuid
from datetime import datetime, timezone

from fastapi import HTTPException

DEFAULT_RATE = 10  # 1 元 = 10 积分

REASONS = ("welcome", "recharge", "consume", "refund", "adjust", "migrate")

REASON_LABEL = {
    "welcome": "新用户赠送",
    "recharge": "充值到账",
    "consume": "生成消费",
    "refund": "生成失败退回",
    "adjust": "管理员调整",
    "migrate": "历史余额迁移",
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def get_rate(conn: sqlite3.Connection) -> int:
    """1 元兑换多少积分；缺失/非法时回落默认 10。"""
    row = conn.execute(
        "SELECT value FROM app_settings WHERE key='points_per_yuan'").fetchone()
    try:
        rate = int(str(row[0]).strip()) if row and str(row[0]).strip() else DEFAULT_RATE
    except (TypeError, ValueError):
        rate = DEFAULT_RATE
    return rate if rate > 0 else DEFAULT_RATE


def set_rate(conn: sqlite3.Connection, rate: int) -> int:
    if not isinstance(rate, int) or isinstance(rate, bool) or rate <= 0:
        raise HTTPException(400, "兑换比例必须为正整数")
    conn.execute(
        "INSERT INTO app_settings(key, value, updated_at) VALUES ('points_per_yuan', ?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
        (str(rate), _now()))
    conn.commit()
    return rate


def yuan_to_points(conn: sqlite3.Connection, cents: int) -> int:
    """人民币分 → 积分：向下取整，绝不出现小数。"""
    return int(cents) * get_rate(conn) // 100


def _open(conn: sqlite3.Connection) -> bool:
    """调用方没有事务时自己开一个；已有事务则并入，保证原子性。"""
    if conn.in_transaction:
        return False
    conn.execute("BEGIN IMMEDIATE")
    return True


def _wallet(conn: sqlite3.Connection, uid: str) -> int:
    row = conn.execute("SELECT balance FROM points_wallets WHERE user_id=?", (uid,)).fetchone()
    return int(row["balance"]) if row else 0


def _welcome_points(conn: sqlite3.Connection) -> int:
    """新用户赠送 = 标准档赠送条数 × 标准档积分单价（沿用原「默认试用」配置）。"""
    row = conn.execute(
        "SELECT COALESCE(default_trial_count,0) AS n, COALESCE(point_cost,0) AS c "
        "FROM sale_tiers WHERE code='ordinary'").fetchone()
    return int(row["n"]) * int(row["c"]) if row else 0


def _insert_ledger(conn: sqlite3.Connection, uid: str, delta: int, balance_after: int,
                   reason: str, ref_type: str | None, ref_id: str | None, note: str) -> None:
    conn.execute(
        "INSERT INTO points_ledger(user_id, delta, balance_after, reason, ref_type, ref_id, "
        "note, created_at) VALUES (?,?,?,?,?,?,?,?)",
        (uid, delta, balance_after, reason, ref_type, ref_id,
         note or REASON_LABEL.get(reason, ""), _now()))


def _duplicated(conn: sqlite3.Connection, reason: str,
                ref_type: str | None, ref_id: str | None) -> bool:
    if not ref_id:
        return False
    return conn.execute(
        "SELECT 1 FROM points_ledger WHERE ref_type=? AND ref_id=? AND reason=?",
        (ref_type, ref_id, reason)).fetchone() is not None


def _ensure_locked(conn: sqlite3.Connection, uid: str) -> int:
    """事务内建钱包（首次访问时发一次新用户赠送），返回当前余额。"""
    row = conn.execute("SELECT balance FROM points_wallets WHERE user_id=?", (uid,)).fetchone()
    if row is not None:
        return int(row["balance"])
    if not conn.execute("SELECT 1 FROM users WHERE id=?", (uid,)).fetchone():
        raise HTTPException(404, "账号不存在")
    welcome = _welcome_points(conn)
    conn.execute(
        "INSERT INTO points_wallets(user_id, balance, updated_at) VALUES (?,?,?)",
        (uid, welcome, _now()))
    if welcome > 0:
        _insert_ledger(conn, uid, welcome, welcome, "welcome", "wallet", uid, "新用户赠送积分")
    return welcome


def balance(conn: sqlite3.Connection, uid: str) -> int:
    started = _open(conn)
    try:
        value = _ensure_locked(conn, uid)
        if started:
            conn.commit()
        return value
    except Exception:
        if started:
            conn.rollback()
        raise


def credit(conn: sqlite3.Connection, uid: str, amount: int, reason: str = "recharge",
           ref_type: str | None = None, ref_id: str | None = None,
           note: str = "") -> int:
    """加积分；同一 ref 幂等，返回变动后余额。"""
    if not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0:
        raise HTTPException(400, "积分变动必须为正整数")
    if reason not in REASONS:
        raise HTTPException(400, "未知的积分变动类型")
    started = _open(conn)
    try:
        if _duplicated(conn, reason, ref_type, ref_id):
            value = _wallet(conn, uid)
            if started:
                conn.commit()
            return value
        value = _ensure_locked(conn, uid) + amount
        conn.execute("UPDATE points_wallets SET balance=?, updated_at=? WHERE user_id=?",
                     (value, _now(), uid))
        _insert_ledger(conn, uid, amount, value, reason, ref_type, ref_id, note)
        if started:
            conn.commit()
        return value
    except Exception:
        if started:
            conn.rollback()
        raise


def debit(conn: sqlite3.Connection, uid: str, amount: int, reason: str = "consume",
          ref_type: str | None = None, ref_id: str | None = None,
          note: str = "") -> bool:
    """扣积分；余额不足返回 False 且不产生任何变动。"""
    if not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0:
        raise HTTPException(400, "积分变动必须为正整数")
    if reason not in REASONS:
        raise HTTPException(400, "未知的积分变动类型")
    started = _open(conn)
    try:
        if _duplicated(conn, reason, ref_type, ref_id):
            if started:
                conn.commit()
            return True
        _ensure_locked(conn, uid)
        cur = conn.execute(
            "UPDATE points_wallets SET balance=balance-?, updated_at=? "
            "WHERE user_id=? AND balance>=?", (amount, _now(), uid, amount))
        if cur.rowcount != 1:
            if started:
                conn.rollback()
            return False
        value = _wallet(conn, uid)
        _insert_ledger(conn, uid, -amount, value, reason, ref_type, ref_id, note)
        if started:
            conn.commit()
        return True
    except Exception:
        if started:
            conn.rollback()
        raise


def adjust(conn: sqlite3.Connection, admin_uid: str, uid: str, delta: int,
           note: str = "") -> int:
    """管理员加减积分；扣减不允许把余额扣成负数。"""
    if not isinstance(delta, int) or isinstance(delta, bool) or delta == 0:
        raise HTTPException(400, "调整积分必须为非零整数")
    if not conn.execute("SELECT 1 FROM users WHERE id=?", (uid,)).fetchone():
        raise HTTPException(404, "账号不存在")
    if delta > 0:
        return credit(conn, uid, delta, "adjust", "admin", uuid.uuid4().hex,
                      note or f"管理员 {admin_uid} 充值")
    started = _open(conn)
    try:
        current = _ensure_locked(conn, uid)
        if current + delta < 0:
            raise HTTPException(400, "扣减后余额不能为负")
        value = current + delta
        conn.execute("UPDATE points_wallets SET balance=?, updated_at=? WHERE user_id=?",
                     (value, _now(), uid))
        _insert_ledger(conn, uid, delta, value, "adjust", "admin", uuid.uuid4().hex,
                       note or f"管理员 {admin_uid} 扣减")
        if started:
            conn.commit()
        return value
    except HTTPException:
        if started:
            conn.rollback()
        raise
    except Exception:
        if started:
            conn.rollback()
        raise


def ledger(conn: sqlite3.Connection, uid: str, limit: int = 100) -> list[dict]:
    """流水：把扣费单里的成片秒数与档位名一并带出，前端才能说清「这条花在哪」。

    老账（按条计费时代）没有秒数，note 里写的还是「生成预扣」；对外一律改称
    「成片消费」，不给用户看到内部术语。
    """
    rows = conn.execute(
        "SELECT l.id, l.delta, l.balance_after, l.reason, l.ref_type, l.ref_id, l.note, "
        "l.created_at, r.seconds AS seconds, t.name AS tier_name "
        "FROM points_ledger l "
        "LEFT JOIN reservations r ON l.ref_type='reservation' AND r.id=l.ref_id "
        "LEFT JOIN sale_tiers t ON t.code=r.tier_code "
        "WHERE l.user_id=? ORDER BY l.id DESC LIMIT ?",
        (uid, max(1, min(int(limit), 500)))).fetchall()
    rate = get_rate(conn)
    items = []
    for row in rows:
        item = dict(row)
        item["reason_label"] = REASON_LABEL.get(item["reason"], item["reason"])
        note = str(item.get("note") or "")
        if "预扣" in note:
            item["note"] = note.replace("生成预扣", "成片消费").replace("预扣", "消费")
        # 折算成人民币分，账单上「积分」和「多少钱」永远同时出现
        item["yuan_cents"] = round(abs(int(item["delta"])) * 100 / max(1, rate))
        items.append(item)
    return items
