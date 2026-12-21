"""先做后付：无套餐余额时的待支付记录。

规则（owner 拍板）：
- 充值 = 买套餐；有余额时优先扣套餐（credit_batches），再扣免费试用。
- 余额为 0 时仍允许生成，但产物进入「待支付」：不能下载、不能发布。
- 支付由线下完成（扫码/对公），管理员在后台「确认已收款」即解锁。
"""
from __future__ import annotations

import sqlite3
import uuid
from datetime import datetime, timezone
from typing import Optional

from fastapi import HTTPException


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def add_pending(conn: sqlite3.Connection, uid: str, project_id: Optional[str],
                tier_code: str, amount_cents: int, quantity: int = 1) -> str:
    # 同一个项目的同一档位只挂一条待支付：重跑/重试不重复累加
    existed = conn.execute(
        "SELECT id FROM unpaid_outputs WHERE user_id=? AND state='pending' AND tier_code=? "
        "AND COALESCE(project_id,'')=COALESCE(?,'')",
        (uid, tier_code, project_id)).fetchone()
    if existed:
        return str(existed["id"])
    rid = uuid.uuid4().hex
    conn.execute(
        "INSERT INTO unpaid_outputs(id, user_id, project_id, tier_code, quantity, "
        "amount_cents, state, created_at) VALUES (?,?,?,?,?,?,'pending',?)",
        (rid, uid, project_id, tier_code, quantity, amount_cents, _now()))
    conn.commit()
    return rid


def drop(conn: sqlite3.Connection, rid: str) -> None:
    """系统撤销（不是用户/管理员操作）：本次没出成片时撤掉待支付记录。"""
    if not rid:
        return
    conn.execute("UPDATE unpaid_outputs SET state='void' WHERE id=? AND state='pending'", (rid,))
    conn.commit()


def pending_for_project(conn: sqlite3.Connection, uid: str,
                        project_id: Optional[str]) -> list[dict]:
    if not project_id:
        return []
    rows = conn.execute(
        "SELECT * FROM unpaid_outputs WHERE user_id=? AND project_id=? AND state='pending' "
        "ORDER BY created_at", (uid, project_id)).fetchall()
    return [dict(r) for r in rows]


def pending_total(conn: sqlite3.Connection, uid: str) -> dict:
    rows = conn.execute(
        "SELECT * FROM unpaid_outputs WHERE user_id=? AND state='pending' "
        "ORDER BY created_at", (uid,)).fetchall()
    items = [dict(r) for r in rows]
    return {"items": items, "count": len(items),
            "total_cents": sum(int(r["amount_cents"]) for r in items)}


def list_for_admin(conn: sqlite3.Connection, state: str = "pending") -> list[dict]:
    rows = conn.execute(
        "SELECT u.*, us.account AS account, p.title AS project_title FROM unpaid_outputs u "
        "LEFT JOIN users us ON us.id = u.user_id "
        "LEFT JOIN projects p ON p.id = u.project_id "
        "WHERE u.state=? ORDER BY u.created_at DESC LIMIT 200", (state,)).fetchall()
    return [dict(r) for r in rows]


def confirm_paid(conn: sqlite3.Connection, admin_uid: str, rid: str,
                 note: str = "") -> dict:
    row = conn.execute("SELECT * FROM unpaid_outputs WHERE id=?", (rid,)).fetchone()
    if not row:
        raise HTTPException(404, "待支付记录不存在")
    if row["state"] != "pending":
        raise HTTPException(409, "该记录已处理")
    conn.execute("UPDATE unpaid_outputs SET state='paid', paid_at=?, paid_by=?, note=? "
                 "WHERE id=?", (_now(), admin_uid, note or None, rid))
    conn.commit()
    out = dict(conn.execute("SELECT * FROM unpaid_outputs WHERE id=?", (rid,)).fetchone())
    return out


def void_pending(conn: sqlite3.Connection, admin_uid: str, rid: str) -> dict:
    row = conn.execute("SELECT * FROM unpaid_outputs WHERE id=?", (rid,)).fetchone()
    if not row:
        raise HTTPException(404, "待支付记录不存在")
    conn.execute("UPDATE unpaid_outputs SET state='void', paid_at=?, paid_by=? WHERE id=?",
                 (_now(), admin_uid, rid))
    conn.commit()
    return dict(conn.execute("SELECT * FROM unpaid_outputs WHERE id=?", (rid,)).fetchone())


def assert_settled(conn: sqlite3.Connection, uid: str, project_id: Optional[str],
                   action: str = "下载") -> None:
    pending = pending_for_project(conn, uid, project_id)
    if pending:
        total = sum(int(x["amount_cents"]) for x in pending)
        raise HTTPException(
            402, f"该内容有 ¥{total / 100:.2f} 待支付，支付确认后才能{action}")
