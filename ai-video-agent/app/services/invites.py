"""邀请码：Web 版注册必需，一码一人。

占用是单条原子 UPDATE（used_by IS NULL），并发注册同一码只有一个成功；
不使用先查后改，避免两个人抢同一码。虚拟货币相关的积分不在此处发放。
"""
import secrets
import sqlite3
from datetime import datetime, timezone

from fastapi import HTTPException

# 去掉易混字符 0/O/1/I，方便口头/微信转发
_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _new_code() -> str:
    return "".join(secrets.choice(_ALPHABET) for _ in range(10))


def create_codes(conn, admin_uid: str, count: int, note: str = "") -> list:
    count = int(count)
    if count < 1 or count > 200:
        raise HTTPException(400, "一次可生成 1–200 个邀请码")
    note = (note or "").strip()[:200]
    out = []
    for _ in range(count):
        for _retry in range(5):
            code = _new_code()
            try:
                conn.execute(
                    "INSERT INTO invite_codes(code, note, created_by, created_at) VALUES (?,?,?,?)",
                    (code, note, admin_uid, _now()))
                out.append(code)
                break
            except sqlite3.IntegrityError:
                continue
    conn.commit()
    return out


def list_codes(conn, limit: int = 200) -> list:
    rows = conn.execute(
        "SELECT * FROM invite_codes ORDER BY created_at DESC LIMIT ?", (int(limit),)).fetchall()
    return [{"code": r["code"], "note": r["note"], "created_by": r["created_by"],
             "used": bool(r["used_by"]), "used_by": r["used_by"], "used_at": r["used_at"],
             "disabled": bool(r["disabled"]), "created_at": r["created_at"]}
            for r in rows]


def consume(conn, code: str, uid: str) -> None:
    """把邀请码原子地划给 uid；已用/不存在/禁用一律拒绝。"""
    code = (code or "").strip().upper().replace(" ", "")
    if not code:
        raise HTTPException(400, "请输入邀请码")
    cur = conn.execute(
        "UPDATE invite_codes SET used_by=?, used_at=? "
        "WHERE code=? AND used_by IS NULL AND disabled=0",
        (uid, _now(), code))
    if cur.rowcount != 1:
        raise HTTPException(400, "邀请码无效或已被使用")
