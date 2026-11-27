"""SQLite 连接 + 迁移执行器。纯标准库（sqlite3）。

迁移按文件名排序执行，_migrations 表记录已应用版本，可重复调用（幂等）。
0001 原样复用 license/schema.sql；0003 账号体系；0004 真实音频输入与产物列。
（0002 画布版迁移已随 ADR-0002 废止归档，编号跳号不影响按文件名排序执行。）
"""
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from . import config


def connect(path: Optional[Path] = None) -> sqlite3.Connection:
    db_path = Path(path) if path else config.DB_PATH
    if str(db_path) != ":memory:":
        db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), check_same_thread=False, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def migrate(conn: sqlite3.Connection, migrations_dir: Optional[Path] = None) -> list:
    mdir = Path(migrations_dir) if migrations_dir else config.MIGRATIONS_DIR
    conn.execute("""CREATE TABLE IF NOT EXISTS _migrations (
        name TEXT PRIMARY KEY, applied_at TEXT NOT NULL)""")
    applied = {r["name"] for r in conn.execute("SELECT name FROM _migrations")}
    done = []
    for f in sorted(mdir.glob("*.sql")):
        if f.name in applied:
            continue
        sql = f.read_text(encoding="utf-8")
        # ALTER TABLE ADD COLUMN 无 IF NOT EXISTS：按行逐条执行并忽略 "duplicate column"
        for stmt in _split_statements(sql):
            try:
                conn.execute(stmt)
            except sqlite3.OperationalError as e:
                if "duplicate column" in str(e).lower() or "already exists" in str(e).lower():
                    continue
                raise
        conn.execute("INSERT INTO _migrations(name, applied_at) VALUES (?, ?)",
                     (f.name, _now()))
        conn.commit()
        done.append(f.name)
    return done


def _split_statements(sql: str) -> list:
    """去掉整行注释后按分号切分；本项目 DDL 无函数体/触发器，简单切分足够。"""
    lines = [ln for ln in sql.splitlines() if not ln.strip().startswith("--")]
    body = "\n".join(lines)
    return [s.strip() for s in body.split(";") if s.strip()]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def init(path: Optional[Path] = None) -> sqlite3.Connection:
    conn = connect(path)
    migrate(conn)
    return conn
