"""按条售卖：用户额度 + 兑换码（ADR-0124 扩展，owner 2026-12-12）。

口径：
- 额度挂 ``users.credits_balance``，按 uid 主键读取 → 天然不可越权。
- 扣条用单条 ``UPDATE ... WHERE credits_balance >= n`` 判断 rowcount，原子防超扣（AC-10）。
- 兑换码核销：``UPDATE ... WHERE code=? AND status='unused'`` + 余额 +value，同一事务。
- 初始试用条数由 ``AIV_CREDITS_INITIAL`` 控制，发放一次（credits_granted 标记）。
- 纯标准库 + sqlite3，与 app/db.py 一致。
"""
from __future__ import annotations

import os
import secrets
import sqlite3
import string
from datetime import datetime, timezone
from typing import List, Optional

from fastapi import HTTPException

# 易混淆字符剔除：0/O、1/I
_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_INITIAL = int(os.environ.get("AIV_CREDITS_INITIAL", "0") or "0")
_PREFIX = "AIV"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------------- 初始试用 ----------------

def ensure_initial_grant(conn: sqlite3.Connection, uid: str) -> None:
    """新用户首次读取额度时发放 AIV_CREDITS_INITIAL 条试用（只发一次）。"""
    if _INITIAL <= 0:
        return
    cur = conn.execute(
        "UPDATE users SET credits_balance = COALESCE(credits_balance,0) + ?, "
        "credits_granted = 1, credits_updated_at = ? "
        "WHERE id = ? AND (credits_granted IS NULL OR credits_granted = 0)",
        (_INITIAL, _now(), uid))
    if cur.rowcount:
        conn.commit()


# ---------------- 额度读写 ----------------

def get_balance(conn: sqlite3.Connection, uid: str) -> int:
    ensure_initial_grant(conn, uid)
    row = conn.execute(
        "SELECT COALESCE(credits_balance,0) AS b FROM users WHERE id=?",
        (uid,)).fetchone()
    return int(row["b"]) if row else 0


def try_consume(conn: sqlite3.Connection, uid: str, n: int = 1) -> bool:
    """原子扣减 n 条；余额不足返回 False（不扣）。成功返回 True。"""
    if n <= 0:
        return True
    cur = conn.execute(
        "UPDATE users SET credits_balance = credits_balance - ?, "
        "credits_updated_at = ? WHERE id = ? AND credits_balance >= ?",
        (n, _now(), uid, n))
    ok = cur.rowcount >= 1
    conn.commit()
    return ok


def refund(conn: sqlite3.Connection, uid: str, n: int = 1) -> None:
    """生成失败退回 n 条（由调用方在确认失败后调用）。"""
    if n <= 0:
        return
    conn.execute(
        "UPDATE users SET credits_balance = COALESCE(credits_balance,0) + ?, "
        "credits_updated_at = ? WHERE id = ?",
        (n, _now(), uid))
    conn.commit()


# ---------------- 兑换码 ----------------

def _gen_code() -> str:
    body = "".join(secrets.choice(_ALPHABET) for _ in range(16))
    check = _checksum(body)
    groups = [body[i:i + 4] for i in range(0, 16, 4)]
    return f"{_PREFIX}-{'-'.join(groups)}-{check}"


def _checksum(body: str) -> str:
    total = sum((i + 1) * _ALPHABET.index(c) for i, c in enumerate(body))
    return _ALPHABET[total % len(_ALPHABET)]


def _check_code_format(code: str) -> bool:
    """客户端格式校验（不含 DB 查询）：前缀 + 4x4 字母数字 + 1 校验位。"""
    if not code:
        return False
    c = code.strip().upper()
    parts = c.split("-")
    if len(parts) != 6 or parts[0] != _PREFIX:
        return False
    body = "".join(parts[1:5])
    if len(body) != 16 or any(ch not in _ALPHABET for ch in body):
        return False
    return parts[5] == _checksum(body)


def _normalize_code(code: str) -> str:
    return code.strip().upper()


def redeem(conn: sqlite3.Connection, uid: str, code: str) -> dict:
    """核销兑换码：成功返回 {balance, value}；无效/已用抛 HTTPException，余额不变。"""
    norm = _normalize_code(code)
    if not _check_code_format(norm):
        raise HTTPException(400, "兑换码格式不正确")
    # 原子：标记已用 + 取面值，同一事务内再加余额
    cur = conn.execute(
        "UPDATE redemption_codes SET status='used', owner_user_id=?, used_at=? "
        "WHERE code=? AND status='unused'",
        (uid, _now(), norm))
    if cur.rowcount != 1:
        # 已用 / 作废 / 不存在
        exists = conn.execute(
            "SELECT status FROM redemption_codes WHERE code=?", (norm,)).fetchone()
        if exists and exists["status"] == "used":
            raise HTTPException(400, "该兑换码已被使用")
        raise HTTPException(400, "兑换码无效")
    row = conn.execute(
        "SELECT value FROM redemption_codes WHERE code=?", (norm,)).fetchone()
    value = int(row["value"])
    conn.execute(
        "UPDATE users SET credits_balance = COALESCE(credits_balance,0) + ?, "
        "credits_updated_at = ? WHERE id = ?",
        (value, _now(), uid))
    conn.commit()
    return {"balance": get_balance(conn, uid), "value": value}


# ---------------- 运营后台 ----------------

def issue_codes(conn: sqlite3.Connection, value: int, count: int,
                batch_id: Optional[str] = None, note: Optional[str] = None) -> List[str]:
    """签发 count 张面值 value 条的兑换码。返回码列表。"""
    if value <= 0 or count <= 0:
        raise HTTPException(400, "面值与数量必须为正整数")
    now = _now()
    bid = batch_id or secrets.token_hex(6)
    out: List[str] = []
    for _ in range(count):
        code = _gen_code()
        conn.execute(
            "INSERT OR IGNORE INTO redemption_codes"
            "(code, value, status, batch_id, created_at, note) VALUES (?,?,?,?,?,?)",
            (code, value, "unused", bid, now, note))
        out.append(code)
    conn.commit()
    return out


def list_codes(conn: sqlite3.Connection, status: Optional[str] = None,
               batch_id: Optional[str] = None) -> List[dict]:
    sql = "SELECT code, value, status, owner_user_id, batch_id, created_at, used_at, note FROM redemption_codes"
    where, args = [], []
    if status:
        where.append("status = ?"); args.append(status)
    if batch_id:
        where.append("batch_id = ?"); args.append(batch_id)
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY created_at DESC LIMIT 500"
    return [dict(r) for r in conn.execute(sql, args).fetchall()]
