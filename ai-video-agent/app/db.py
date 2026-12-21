"""SQLite 连接 + 迁移执行器。纯标准库（sqlite3）。

迁移按文件名排序执行，_migrations 表记录已应用版本，可重复调用（幂等）。
0001 原样复用 license/schema.sql；0003 账号体系；0004 真实音频输入与产物列。
（0002 画布版迁移已随 ADR-0002 废止归档，编号跳号不影响按文件名排序执行。）
"""
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from . import config


def connect(path: Optional[Path] = None) -> sqlite3.Connection:
    # 路径每次按当前 AIV_DATA_DIR 解析：测试/多实例各自设环境变量时，
    # 不会被模块首次导入时缓存的 config.DB_PATH 钉死，避免跨模块共用一个库。
    if path is not None:
        db_path = Path(path)
    else:
        data_dir = Path(os.environ.get("AIV_DATA_DIR", str(config.ROOT / "data")))
        db_path = data_dir / "app.db"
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


def _seed_default_user(conn: sqlite3.Connection) -> None:
    """零配置：全新安装包首次启动自动播种默认账号，客户开箱即可登录。

    只在 users 表为空时插入；已有账号的库（升级/客户自己注册过）一律不动，
    绝不覆盖用户数据。可用 AIV_DEFAULT_ACCOUNT / AIV_DEFAULT_PASSWORD 覆盖。
    """
    import hashlib
    import os
    import uuid
    try:
        if conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]:
            return
    except sqlite3.OperationalError:
        return
    account = os.environ.get("AIV_DEFAULT_ACCOUNT", "review_v9")
    password = os.environ.get("AIV_DEFAULT_PASSWORD", "ReviewV9!2026")
    salt = uuid.uuid4().hex[:16]
    digest = hashlib.sha256(f"{salt}:{password}".encode("utf-8")).hexdigest()
    conn.execute(
        """INSERT INTO users(id, channel, account, nickname,
           password_hash, role, created_at, last_login_at) VALUES (?, ?, ?, ?, ?, 'admin', ?, ?)""",
        # channel 必须与 auth.login-account 的查询条件一致（'account'），否则登录查不到
        (uuid.uuid4().hex, "account", account, account, f"{salt}${digest}", _now(), _now()))
    conn.commit()


def _seed_local_license(conn: sqlite3.Connection) -> None:
    """零配置本地版：首次启动自动生成本机离线授权，客户无需激活码即可进入工作台。

    这是自有产品的本地离线版自激活，不涉及任何第三方授权；已有 active 授权的库不动。
    """
    import uuid
    try:
        if conn.execute("SELECT 1 FROM licenses WHERE status='active' LIMIT 1").fetchone():
            return
        from license import machine_id as _mid
        fp = _mid.machine_fingerprint()
    except sqlite3.OperationalError:
        return
    except Exception:
        fp = "local"
    now = _now()
    conn.execute(
        """INSERT INTO licenses(id, license_id, machine_fp, role, tier,
           features_json, payload_b64, sig_b64, issued_at, expire_at,
           activated_at, status) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
        (uuid.uuid4().hex[:12], "LOCAL-OFFLINE", fp, "admin", "local",
         '{"profile":["local"],"offline":true}', "", "", now, None, now, "active"))
    conn.commit()


def _seed_local_user(conn: sqlite3.Connection) -> None:
    """单机模式身份兜底：单机请求的 uid 恒为 identity.LOCAL_UID，
    而 trial_quotas / credit_batches 的 user_id 外键指向 users(id)；
    缺这一行会让三档查询与下单外键校验失败（充值页直接 500）。
    只补一行，不覆盖任何已有账号。
    """
    from . import identity
    try:
        if conn.execute("SELECT 1 FROM users WHERE id=?", (identity.LOCAL_UID,)).fetchone():
            return
    except sqlite3.OperationalError:
        return
    conn.execute(
        """INSERT OR IGNORE INTO users(id, channel, account, nickname, role, created_at, last_login_at)
           VALUES (?, 'local', ?, ?, 'user', ?, ?)""",
        (identity.LOCAL_UID, identity.LOCAL_UID, "本机", _now(), _now()))
    conn.commit()


def init(path: Optional[Path] = None) -> sqlite3.Connection:
    conn = connect(path)
    migrate(conn)
    # 先播种默认账号（其判定条件是 users 为空），再补单机身份行，顺序不能反
    _seed_default_user(conn)
    _seed_local_user(conn)
    _seed_local_license(conn)
    return conn
