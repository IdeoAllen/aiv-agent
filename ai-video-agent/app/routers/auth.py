"""本地账号体系（功能归类定版见 ADR-0003）。

产品唯一入口：账号密码注册/登录（/auth/register-account、/auth/login-account）
→ 本机离线授权（/api/license/*，左右分栏式分步揭示，在登录页内完成）。

下列验证码接口（/auth/send-code、/auth/login）为 ADR-0002 遗留的
后端兼容/内部接口：前端已不再暴露，仅供单测与冒烟回归使用。
验证码不入库，内存 dict + 开发态日志直显；短信/邮件通道留 provider 接口（二期）。
职责边界不变：授权管「这台机器能不能用」，登录管「谁在用」。
"""
from __future__ import annotations

import logging
import random
import re
import uuid
from datetime import datetime, timezone
from typing import Dict, Optional, Tuple

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, EmailStr

from .. import db

router = APIRouter(prefix="/api/auth", tags=["auth"])

log = logging.getLogger("aiv.auth")

_EMAIL_RE = re.compile(r"^[\w.+-]+@[\w-]+\.[\w.-]+$")
_PHONE_RE = re.compile(r"^1[3-9]\d{9}$")

# 内存验证码：{account: (code, expire_epoch)}；重启即失效
_codes: Dict[str, Tuple[str, float]] = {}
_CODE_TTL = 300          # 5 分钟
_DEV_DISPLAY = True      # 开发态：验证码随响应直显（生产置 False）

_sessions: Dict[str, str] = {}   # token -> account（一期内存会话）


def _conn():
    return db.init()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _validate(account: str, channel: str) -> None:
    if channel == "phone" and not _PHONE_RE.match(account):
        raise HTTPException(400, "手机号格式不正确")
    if channel == "email" and not _EMAIL_RE.match(account):
        raise HTTPException(400, "邮箱格式不正确")


class SendCodeIn(BaseModel):
    channel: str            # phone | email
    account: str


class LoginIn(BaseModel):
    channel: str
    account: str
    code: str
    nickname: Optional[str] = None


@router.post("/send-code")
def send_code(body: SendCodeIn):
    _validate(body.account, body.channel)
    code = f"{random.randint(0, 999999):06d}"
    import time
    _codes[body.account] = (code, time.time() + _CODE_TTL)
    # 开发态：日志直显；生产环境替换为 provider 发送（二期）
    log.warning("[DEV] 验证码 %s -> %s（%s）", code, body.account, body.channel)
    print(f"[DEV] 验证码 {code} -> {body.account}（{body.channel}，5 分钟内有效）")
    return {"ok": True, "ttl": _CODE_TTL,
            "dev_code": code if _DEV_DISPLAY else None,
            "message": "验证码已发送（开发态直显；短信/邮件通道二期接入）"}


@router.post("/login")
def login(body: LoginIn):
    import time
    _validate(body.account, body.channel)
    saved = _codes.get(body.account)
    if not saved or time.time() > saved[1]:
        raise HTTPException(400, "验证码已过期，请重新发送")
    if body.code != saved[0]:
        raise HTTPException(400, "验证码不正确")
    _codes.pop(body.account, None)

    conn = _conn()
    row = conn.execute("SELECT * FROM users WHERE account=?",
                       (body.account,)).fetchone()
    if row is None:
        uid = str(uuid.uuid4())
        conn.execute(
            """INSERT INTO users(id, channel, account, nickname,
                   created_at, last_login_at) VALUES (?,?,?,?,?,?)""",
            (uid, body.channel, body.account,
             body.nickname or body.account, _now(), _now()))
        conn.commit()
        registered = True
        uid = uid
    else:
        uid = row["id"]
        conn.execute("UPDATE users SET last_login_at=? WHERE id=?",
                     (_now(), uid))
        conn.commit()
        registered = False

    token = uuid.uuid4().hex
    _sessions[token] = body.account
    return {"ok": True, "token": token, "user_id": uid,
            "account": body.account, "channel": body.channel,
            "registered": registered,
            "message": "新账号已自动注册" if registered else "登录成功"}


@router.get("/me")
def me(token: str = ""):
    account = _sessions.get(token)
    if not account:
        raise HTTPException(401, "未登录或会话已过期")
    conn = _conn()
    row = conn.execute("SELECT id, channel, account, nickname, created_at, "
                       "last_login_at FROM users WHERE account=?",
                       (account,)).fetchone()
    return {"user": dict(row) if row else None}


@router.post("/logout")
def logout(token: str = ""):
    _sessions.pop(token, None)
    return {"ok": True}


# ==================== 左右分栏式账号密码 + 授权验证 ====================
# 流程：账号注册/登录 → 前端检查授权 → LICENSE_REQUIRED 时展示机器码+管理员授权码。
# 账号库仍为本机 SQLite（users.channel='account'），不依赖云端；授权仍走 license/ 离线验签。

import hashlib  # noqa: E402


def _hash_password(password: str, salt: str) -> str:
    return hashlib.sha256(f"{salt}:{password}".encode("utf-8")).hexdigest()


class AccountRegisterIn(BaseModel):
    username: str
    password: str
    confirm: str


class AccountLoginIn(BaseModel):
    username: str
    password: str


def _validate_account(username: str, password: str) -> None:
    if not re.match(r"^[\w.\-\u4e00-\u9fa5]{3,32}$", username):
        raise HTTPException(400, "用户名需为 3–32 位字母、数字、中文或 _.-")
    if len(password) < 10:
        raise HTTPException(400, "密码至少 10 位")


def _issue_session(account: str, uid: str, registered: bool):
    token = uuid.uuid4().hex
    _sessions[token] = account
    return {"ok": True, "token": token, "user_id": uid,
            "account": account, "channel": "account",
            "registered": registered,
            "message": "注册成功，请使用刚才的账号登录" if registered else "登录成功"}


@router.post("/register-account")
def register_account(body: AccountRegisterIn):
    _validate_account(body.username, body.password)
    if body.password != body.confirm:
        raise HTTPException(400, "两次输入的密码不一致")
    conn = _conn()
    if conn.execute("SELECT 1 FROM users WHERE account=?", (body.username,)).fetchone():
        raise HTTPException(400, "该用户名已注册，请直接登录")
    uid = str(uuid.uuid4())
    salt = uuid.uuid4().hex[:16]
    conn.execute(
        """INSERT INTO users(id, channel, account, nickname, password_hash,
               created_at, last_login_at) VALUES (?,?,?,?,?,?,?)""",
        (uid, "account", body.username, body.username,
         f"{salt}${_hash_password(body.password, salt)}", _now(), _now()))
    conn.commit()
    # 画布工具交互：注册成功不自动登录，回登录页
    return {"ok": True, "registered": True,
            "message": "注册成功，请使用刚才的账号登录"}


@router.post("/login-account")
def login_account(body: AccountLoginIn):
    conn = _conn()
    row = conn.execute("SELECT * FROM users WHERE account=? AND channel='account'",
                       (body.username,)).fetchone()
    if row is None or not row["password_hash"]:
        raise HTTPException(400, "账号不存在，请先注册")
    salt, saved = row["password_hash"].split("$", 1)
    if _hash_password(body.password, salt) != saved:
        raise HTTPException(400, "用户名或密码不正确")
    conn.execute("UPDATE users SET last_login_at=? WHERE id=?", (_now(), row["id"]))
    conn.commit()
    return _issue_session(body.username, row["id"], False)
