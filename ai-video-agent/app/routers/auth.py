"""本地账号体系（功能归类定版见 ADR-0003）。

产品唯一入口：账号密码注册/登录（/auth/register-account、/auth/login-account）
→ 本机离线授权（/api/license/*，左右分栏式分步揭示，在登录页内完成）。

下列验证码接口（/auth/send-code、/auth/login）为 ADR-0002 遗留的
后端兼容/内部接口：前端已不再暴露，仅供单测与冒烟回归使用。
验证码不入库，内存 dict + 开发态日志直显；短信/邮件通道留 provider 接口（二期）。
职责边界不变：授权管「这台机器能不能用」，登录管「谁在用」。

ADR-0117（owner 2026-12-05「开工」授权的自创扩展）：
- 新增统一鉴权依赖 require_user / token 解析口 user_id_for_token；
- 登录成功下发 HttpOnly Cookie（静态直链、WebSocket 零改动即可带身份）；
- 服务器多用户态（AIV_MULTI_USER=1）会话落盘，重启不丢；
- **单机零配置态保持纯内存会话 + 不校验，行为与 ADR-0116 一致**。
"""
from __future__ import annotations

import json
import logging
import os
import random
import re
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Optional, Tuple

from fastapi import APIRouter, File, HTTPException, Request, Response, UploadFile
from pydantic import BaseModel, EmailStr

from .. import config, db, identity
from ..services import invites

router = APIRouter(prefix="/api/auth", tags=["auth"])

log = logging.getLogger("aiv.auth")

_EMAIL_RE = re.compile(r"^[\w.+-]+@[\w-]+\.[\w.-]+$")
_PHONE_RE = re.compile(r"^1[3-9]\d{9}$")

# 内存验证码：{account: (code, expire_epoch)}；重启即失效
_codes: Dict[str, Tuple[str, float]] = {}
_CODE_TTL = 300          # 5 分钟
_DEV_DISPLAY = True      # 开发态：验证码随响应直显（生产置 False）

_sessions: Dict[str, Dict[str, str]] = {}   # token -> {account, user_id}
_sessions_lock = threading.Lock()
_SESSIONS_FILE = config.DATA_DIR / "sessions.json"
_COOKIE = "aiv_token"


def _load_sessions() -> None:
    """服务器多用户态：重启后恢复会话；单机态保持纯内存（零回归）。"""
    global _sessions
    if not identity.is_multi():
        return
    try:
        data = json.loads(Path(_SESSIONS_FILE).read_text(encoding="utf-8"))
        if isinstance(data, dict):
            _sessions.update({k: v for k, v in data.items() if isinstance(v, dict)})
    except Exception:
        pass


def _save_sessions() -> None:
    if not identity.is_multi():
        return
    try:
        Path(_SESSIONS_FILE).parent.mkdir(parents=True, exist_ok=True)
        tmp = Path(str(_SESSIONS_FILE) + ".tmp")
        tmp.write_text(json.dumps(_sessions, ensure_ascii=False), encoding="utf-8")
        tmp.replace(_SESSIONS_FILE)
    except Exception as e:
        log.warning("persist sessions failed: %s", e)


_load_sessions()


def _put_session(tok: str, account: str, uid: str) -> None:
    with _sessions_lock:
        _sessions[tok] = {"account": account, "user_id": uid}
        _save_sessions()


def _drop_session(tok: str) -> None:
    with _sessions_lock:
        _sessions.pop(tok, None)
        _save_sessions()


def _conn():
    return db.init()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _validate(account: str, channel: str) -> None:
    if channel == "phone" and not _PHONE_RE.match(account):
        raise HTTPException(400, "手机号格式不正确")
    if channel == "email" and not _EMAIL_RE.match(account):
        raise HTTPException(400, "邮箱格式不正确")


# ==================== ADR-0117 统一身份口 ====================

def token_from_request(request) -> str:
    """?token= 深链 > Header Bearer > Cookie aiv_token。

    深链优先：已有旧 Cookie 时 ?token= 仍可直登（不被旧会话覆盖）。
    """
    q = request.query_params.get("token")
    if q:
        return q.strip()
    h = request.headers.get("authorization") or ""
    if h.lower().startswith("bearer "):
        return h[7:].strip()
    return (request.cookies.get(_COOKIE) or "").strip()


def user_id_for_token(tok: str) -> Optional[str]:
    """供统一鉴权依赖 / 静态直链 / WebSocket 复用的唯一 token 解析口。"""
    s = _sessions.get(tok or "")
    return s.get("user_id") if s else None


def require_user(request: Request) -> str:
    """ADR-0117 统一鉴权依赖（挂在各业务 router，见 main.py）。

    单机零配置态：不校验、绑定 LOCAL_UID → 与 ADR-0116 逐字节一致。
    服务器多用户态：无有效 token 直接 401；有效则绑定 uid 并建分片目录。
    """
    if not identity.is_multi():
        identity.bind(identity.LOCAL_UID)
        return identity.LOCAL_UID
    tok = token_from_request(request)
    u = user_id_for_token(tok)
    if not u:
        raise HTTPException(401, "未登录或会话已过期")
    identity.bind(u, tok)
    identity.ensure_user_dirs(u)
    # ADR-0124 第 5 条：云端版正版发布服务器，一用户一码。
    # 仅 AIV_CLOUD_REQUIRE_LICENSE=1 时生效；本地/工程版不设该变量 → 逐字零回归。
    # 登录/注册/授权激活等路由未挂 _GUARD（见 main.py），天然白名单，不会自锁。
    if os.environ.get("AIV_CLOUD_REQUIRE_LICENSE", "").strip().lower() in ("1", "true", "yes", "on"):
        from ..routers import license_v2_api as _v2
        if not _v2.is_entitled(u):
            raise HTTPException(403, "该账号尚未激活正版授权，请先输入本账号注册码")
    return u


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
def login(body: LoginIn, response: Response):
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
    _put_session(token, body.account, uid)
    response.set_cookie(_COOKIE, token, httponly=True, samesite="lax", path="/")
    return {"ok": True, "token": token, "user_id": uid,
            "account": body.account, "channel": body.channel,
            "registered": registered,
            "message": "新账号已自动注册" if registered else "登录成功"}


@router.get("/me")
def me(request: Request, token: str = ""):
    tok = token_from_request(request) or token
    s = _sessions.get(tok)
    if not s:
        raise HTTPException(401, "未登录或会话已过期")
    conn = _conn()
    row = conn.execute("SELECT id, channel, account, nickname, role, created_at, "
                       "last_login_at, avatar FROM users WHERE id=?",
                       (s["user_id"],)).fetchone()
    return {"user": dict(row) if row else None}


@router.post("/avatar")
async def upload_avatar(request: Request, file: UploadFile = File(...)):
    """上传本机头像：只收 png/jpg/webp、≤2MB，落 data/avatars/<uid>.<ext>。

    头像是公开展示物，走 /media-avatars 免登录直读；仍按 uid 命名，
    重复上传覆盖旧文件，不会在磁盘上攒垃圾。
    """
    tok = token_from_request(request)
    s = _sessions.get(tok)
    if not s:
        raise HTTPException(401, "未登录或会话已过期")
    ext = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}.get(
        (file.content_type or "").lower())
    if not ext:
        raise HTTPException(400, "仅支持 PNG / JPG / WEBP 图片")
    raw = await file.read()
    if not raw:
        raise HTTPException(400, "图片为空")
    if len(raw) > 2 * 1024 * 1024:
        raise HTTPException(400, "头像不能超过 2MB")
    folder = config.DATA_DIR / "avatars"
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{s['user_id']}{ext}"
    for old in folder.glob(f"{s['user_id']}.*"):
        old.unlink(missing_ok=True)
    (folder / name).write_bytes(raw)
    conn = _conn()
    conn.execute("UPDATE users SET avatar=? WHERE id=?", (name, s["user_id"]))
    conn.commit()
    return {"ok": True, "avatar": name, "url": f"/media-avatars/{name}"}


@router.post("/logout")
def logout(request: Request, response: Response, token: str = ""):
    tok = token_from_request(request) or token
    _drop_session(tok)
    response.delete_cookie(_COOKIE, path="/")
    return {"ok": True}


# ==================== 左右分栏式账号密码 + 授权验证 ====================
# 流程：账号注册/登录 → 前端检查授权 → LICENSE_REQUIRED 时展示机器码+管理员授权码。
# 账号库仍为本机 SQLite（users.channel='account'），不依赖云端；授权仍走 license/ 离线验签。

import hashlib  # noqa: E402
import hmac  # noqa: E402

PBKDF2_ROUNDS = 120_000


def _hash_password(password: str, salt: str, rounds: int = PBKDF2_ROUNDS) -> str:
    """PBKDF2-SHA256 慢哈希：存 `pbkdf2$轮次$摘要`。

    早期版本是单次 sha256，容易被离线爆破；旧账号不改数据，
    在下次登录校验通过时自动升级成 pbkdf2（见 `_verify_password`）。
    """
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"),
                                 salt.encode("utf-8"), rounds).hex()
    return f"pbkdf2${rounds}${digest}"


def _verify_password(password: str, salt: str, saved: str) -> tuple[bool, bool]:
    """校验密码，返回 (是否通过, 是否需要按新算法重写)。"""
    if saved.startswith("pbkdf2$"):
        try:
            _, rounds, digest = saved.split("$", 2)
            calc = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"),
                                       salt.encode("utf-8"), int(rounds)).hex()
        except (ValueError, TypeError):
            return False, False
        return hmac.compare_digest(calc, digest), False
    legacy = hashlib.sha256(f"{salt}:{password}".encode("utf-8")).hexdigest()
    ok = hmac.compare_digest(legacy, saved)
    return ok, ok


class AccountRegisterIn(BaseModel):
    username: str
    password: str
    confirm: str
    invite: str = ""      # Web 版（saas）必填；本地终身版忽略


class AccountLoginIn(BaseModel):
    username: str
    password: str


def _validate_account(username: str, password: str) -> None:
    if not re.match(r"^[\w.\-\u4e00-\u9fa5]{3,32}$", username):
        raise HTTPException(400, "用户名需为 3–32 位字母、数字、中文或 _.-")
    if len(password) < 10:
        raise HTTPException(400, "密码至少 10 位")


def _issue_session(account: str, uid: str, registered: bool, response: Response):
    token = uuid.uuid4().hex
    _put_session(token, account, uid)
    response.set_cookie(_COOKIE, token, httponly=True, samesite="lax", path="/")
    return {"ok": True, "token": token, "user_id": uid,
            "account": account, "channel": "account",
            "registered": registered,
            "message": "注册成功，请使用刚才的账号登录" if registered else "登录成功"}


@router.post("/register-account")
def register_account(body: AccountRegisterIn):
    _validate_account(body.username, body.password)
    if body.password != body.confirm:
        raise HTTPException(400, "两次输入的密码不一致")
    # Web 版（saas）注册必须持邀请码；本地终身版保持原行为，不影响已有安装。
    need_invite = config.is_saas()
    if need_invite and not (body.invite or "").strip():
        raise HTTPException(400, "请输入邀请码")
    conn = _conn()
    uid = str(uuid.uuid4())
    salt = uuid.uuid4().hex[:16]
    password_hash = f"{salt}${_hash_password(body.password, salt)}"
    try:
        # 建号与占码放在同一事务：占码失败则账号不落库，不会出现无码账号或码被白占。
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute("SELECT 1 FROM users WHERE account=?", (body.username,)).fetchone():
            raise HTTPException(400, "该用户名已注册，请直接登录")
        if need_invite:
            invites.consume(conn, body.invite, uid)
        conn.execute(
            """INSERT INTO users(id, channel, account, nickname, password_hash,
                   created_at, last_login_at) VALUES (?,?,?,?,?,?,?)""",
            (uid, "account", body.username, body.username,
             password_hash, _now(), _now()))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    # 画布工具交互：注册成功不自动登录，回登录页
    return {"ok": True, "registered": True,
            "message": "注册成功，请使用刚才的账号登录"}


@router.post("/login-account")
def login_account(body: AccountLoginIn, response: Response):
    conn = _conn()
    row = conn.execute("SELECT * FROM users WHERE account=? AND channel='account'",
                       (body.username,)).fetchone()
    if row is None or not row["password_hash"]:
        raise HTTPException(400, "账号不存在，请先注册")
    salt, saved = row["password_hash"].split("$", 1)
    ok, upgrade = _verify_password(body.password, salt, saved)
    if not ok:
        raise HTTPException(400, "用户名或密码不正确")
    if upgrade:
        # 顺手上调为慢哈希，用户无感知
        conn.execute("UPDATE users SET password_hash=? WHERE id=?",
                     (f"{salt}${_hash_password(body.password, salt)}", row["id"]))
    conn.execute("UPDATE users SET last_login_at=? WHERE id=?", (_now(), row["id"]))
    conn.commit()
    return _issue_session(body.username, row["id"], False, response)
