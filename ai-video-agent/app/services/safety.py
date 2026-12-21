"""数据安全三件事：每日备份、余额与流水对账、重复扣费说明。

owner 2026-12-18：所谓「安全」是数据不丢、不被改、不算错，不是讲加密算法。
- 备份：每天首次启动把 app.db 复制到 data/backups/，保留 7 份；迁移前先备份，
  升级出问题还能回到昨天。
- 对账：钱包余额必须等于该账号流水 delta 合计；不一致时以流水为准修正并记账，
  宁可留下一条修正流水，也不让账面上出现对不上的数。
- 幂等：扣费/退款靠流水 (ref_type, ref_id, reason) 唯一约束，重复回调不重复加减
  （见 app/services/points.py）。
"""
from __future__ import annotations

import shutil
import sqlite3
from datetime import datetime
from pathlib import Path

from .. import config


def daily_backup(keep: int = 7) -> str:
    """每天一份数据库快照；同一天重复启动不重复备份。返回说明文字。"""
    src = config.DB_PATH
    if not src.exists():
        return "首次启动，无需备份"
    folder = config.BACKUP_DIR
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"app-{datetime.now().strftime('%Y%m%d')}.db"
    if not target.exists():
        shutil.copy2(src, target)
        done = f"已备份 → {target.name}"
    else:
        done = f"今日已有备份 {target.name}"
    snaps = sorted(folder.glob("app-*.db"))
    for old in snaps[:-keep] if len(snaps) > keep else []:
        try:
            old.unlink()
        except OSError:
            pass
    return done


def wallet_audit(conn: sqlite3.Connection) -> dict:
    """余额 vs 流水对账：以流水为准修正余额，并补一条修正流水。"""
    rows = conn.execute(
        "SELECT w.user_id AS uid, w.balance AS balance, "
        "COALESCE((SELECT SUM(delta) FROM points_ledger l WHERE l.user_id=w.user_id),0) AS total "
        "FROM points_wallets w").fetchall()
    fixed = []
    for row in rows:
        if int(row["balance"]) == int(row["total"]):
            continue
        conn.execute("UPDATE points_wallets SET balance=?, updated_at=? WHERE user_id=?",
                     (int(row["total"]), datetime.now().isoformat(timespec="seconds"),
                      row["uid"]))
        conn.execute(
            "INSERT INTO points_ledger(user_id, delta, balance_after, reason, ref_type, "
            "ref_id, note, created_at) VALUES (?,?,?,?,?,?,?,?)",
            (row["uid"], int(row["total"]) - int(row["balance"]), int(row["total"]),
             "adjust", "safety", f"audit-{row['uid']}-{datetime.now().strftime('%Y%m%d')}",
             "启动对账：余额与流水不一致，已按流水合计修正",
             datetime.now().isoformat(timespec="seconds")))
        fixed.append({"user_id": row["uid"], "before": int(row["balance"]),
                      "after": int(row["total"])})
    conn.commit()
    return {"checked": len(rows), "fixed": fixed}


def run(conn: sqlite3.Connection) -> dict:
    """启动时统一入口：先备份（迁移前），再对账。"""
    backup = daily_backup()
    try:
        audit = wallet_audit(conn)
    except Exception as e:  # 对账失败不能挡住启动
        audit = {"checked": 0, "fixed": [], "error": str(e)}
    return {"backup": backup, "audit": audit}
