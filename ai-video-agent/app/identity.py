"""ADR-0117 · 多用户身份与资源分片（唯一真源）。

owner 2026-12-05「开工」授权的自创扩展（非 4.0 复刻）。

口径：
- **单机零配置（默认，未设 AIV_MULTI_USER）**：一切回落到 ``LOCAL_UID``，
  所有路径 == config 原全局常量、所有 SQL 不加条件 → 与 ADR-0116 行为逐字节一致，
  客户机双方案（本地算力版 / 云端服务包）零回归。
- **服务器多用户（AIV_MULTI_USER=1）**：强制 token 鉴权；SQL 按 owner_user_id 过滤；
  uploads / artifacts / media_state / project_backups / chrome_profile 按 uid 分片。
- uid 由 contextvars 承载；后台 worker 通过 ``copy_context().run`` 继承（见 routers/jobs.py），
  调度器 / 适配器无需改签名即可拿到当前身份。
- 静态直链鉴权走登录时下发的 HttpOnly Cookie（或 ?token= 兜底），
  前端 <img>/<video>/WebSocket 零改动 → 「界面绝不改」红线保持不破。
"""
from __future__ import annotations

import contextvars
import os
from pathlib import Path
from typing import Optional

from fastapi import HTTPException

from . import config

MULTI = (os.environ.get("AIV_MULTI_USER", "").strip().lower() in ("1", "true", "yes", "on")
         or config.is_saas())
LOCAL_UID = "__local__"

_uid_var: contextvars.ContextVar[str] = contextvars.ContextVar("aiv_uid", default=LOCAL_UID)
_tok_var: contextvars.ContextVar[str] = contextvars.ContextVar("aiv_token", default="")


# ---------------- 身份上下文 ----------------

def is_multi() -> bool:
    return MULTI


def uid() -> str:
    return _uid_var.get()


def token() -> str:
    return _tok_var.get()


def bind(uid_: str, token_: str = "") -> None:
    """在请求 / 任务开始处绑定身份。worker 线程用 copy_context().run 继承。"""
    _uid_var.set(uid_ or LOCAL_UID)
    _tok_var.set(token_ or "")


def context() -> contextvars.Context:
    """返回当前身份上下文的可继承副本（供后台线程使用）。"""
    return contextvars.copy_context()


# ---------------- 路径分片 ----------------

def _scoped_root(u: Optional[str] = None) -> Path:
    if not MULTI:
        return config.DATA_DIR
    return config.DATA_DIR / "users" / (u or uid())


def data_dir(u: Optional[str] = None) -> Path:
    return _scoped_root(u)


def uploads_dir(u: Optional[str] = None) -> Path:
    return config.UPLOADS_DIR if not MULTI else _scoped_root(u) / "uploads"


def artifacts_dir(u: Optional[str] = None) -> Path:
    return config.ARTIFACTS_DIR if not MULTI else _scoped_root(u) / "artifacts"


def static_media_dir() -> Path:
    """4.0 随包内置素材：产品自带只读资产，多用户下共享、不分片。"""
    return config.APP_DIR / "static_media"


def state_file(u: Optional[str] = None) -> Path:
    return data_dir(u) / "media_state" / "state.json"


def project_backups_dir(u: Optional[str] = None) -> Path:
    return data_dir(u) / "project_backups"


def chrome_profile_dir(u: Optional[str] = None) -> Path:
    return data_dir(u) / "chrome_profile"


def ensure_user_dirs(u: Optional[str] = None) -> None:
    """多用户模式下一次性建好该 uid 的分片目录（单机模式 no-op，零回归）。"""
    if not MULTI:
        return
    for d in (data_dir(u), uploads_dir(u), uploads_dir(u) / "assets",
              artifacts_dir(u), data_dir(u) / "media_state",
              project_backups_dir(u)):
        d.mkdir(parents=True, exist_ok=True)


# ---------------- SQL 归属 ----------------
# 单机模式返回空串 / 空元组 → 原 SQL 字面与参数完全不变。

def pred_where() -> str:
    return "WHERE owner_user_id = ?" if MULTI else ""


def pred_and() -> str:
    return "AND owner_user_id = ?" if MULTI else ""


def args() -> tuple:
    return (uid(),) if MULTI else ()


def assert_project(conn, pid: str) -> None:
    """入口归属校验：任何按 project_id 的请求先过这里。

    多用户下不属当前账号一律 404（不泄露存在性）；单机模式 no-op。
    """
    if not MULTI:
        return
    r = conn.execute("SELECT owner_user_id FROM projects WHERE id=?", (pid,)).fetchone()
    if r is None or (r["owner_user_id"] or LOCAL_UID) != uid():
        raise HTTPException(404, "project not found")


def assert_job(conn, job_id: str) -> None:
    """按 job_id 的请求：经 jobs.project_id 反查项目归属。"""
    if not MULTI:
        return
    r = conn.execute("SELECT project_id FROM jobs WHERE id=?", (job_id,)).fetchone()
    if r is None:
        raise HTTPException(404, "job not found")
    assert_project(conn, r["project_id"])


def assert_inspiration(conn, iid: str) -> None:
    """按 inspiration id 反查其关联项目归属（未关联项目的草稿不额外校验）。"""
    if not MULTI:
        return
    r = conn.execute("SELECT project_id FROM inspirations WHERE id=?", (iid,)).fetchone()
    if r and (r["project_id"] or "").strip():
        assert_project(conn, r["project_id"])


def owner_value() -> Optional[str]:
    """写库时的 owner 值：单机返回 None（列为 NULL，SQL 不过滤）；多用户返回 uid。"""
    return uid() if MULTI else None
