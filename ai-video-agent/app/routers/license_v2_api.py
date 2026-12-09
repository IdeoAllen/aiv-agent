"""YCZH-LICENSE-V1 并存授权路由（ADR-0119）。

成哥拍板「并存·界面零改」：
  · 与旧 /api/license/* 并存，旧链路逐字节不动（零回归）；
  · 复用现有「激活本机授权」输入框：旧接口 activate() 识别 YCZH1. 前缀后分流到此模块；
  · 注册码只做「授权登记 + 有效期展示」，不锁任何功能 ——
    不写 licenses 表、不改 db.py::_seed_local_license()、不改前端 licensed 判定，
    桌面零配置版照常免激活免费使用（免费引流工具定位不变）。

ADR-0124 第 5 条「云端版一用户一码」（分版收窄，本地/工程版零回归）：
  · 单机零配置态（未设 AIV_MULTI_USER）：一切逐字不变，仍是并存登记、免费免激活；
  · 云端版（AIV_MULTI_USER=1）：登记按 uid 分片到 data/users/<uid>/license_v2.json，
    sn↔uid 写 data/license_bindings.json 全局唯一绑定 —— 一码只能绑一个账号、
    一个账号只能绑一码；授权每次实时复验，未激活账号由 require_user 拦在业务接口外。
  · 前端登录页既有授权输入框零改动：POST /api/license/activate 前缀分流到本模块，
    多用户态下请求已带 token，identity.uid() 自动取到当前账号。

安全边界：
  · 只调 yczh_verify.check()（纯标准库离线验签、只验不签）；
  · 私钥 / core / 注册机 / 台账绝不进产品包；
  · 停用名单从产品侧 data/license_v2_revoked.json 读（可选，不存在即空集）。
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Set

from fastapi import APIRouter
from pydantic import BaseModel

from .. import config, identity
from license import yczh_verify

# 本产品 ID —— 必须与注册机 data/products.json 的 pid 严格一致
PID = "yinian.koubo"
SPEC = "YCZH-LICENSE-V1"

_STORE = config.DATA_DIR / "license_v2.json"          # 授权登记（不写 DB 表）
_REVOKED = config.DATA_DIR / "license_v2_revoked.json"  # 可选停用名单
_BINDINGS = config.DATA_DIR / "license_bindings.json"   # 云端版 sn -> uid 唯一绑定

router = APIRouter(prefix="/api/license-v2", tags=["license-v2"])


class V2ActivateIn(BaseModel):
    code: str


class V2ActivateOut(BaseModel):
    ok: bool
    error_code: Optional[str] = None
    message: str
    sn: Optional[str] = None
    tier: Optional[str] = None
    expire_at: Optional[str] = None
    spec: str = SPEC


class V2StatusOut(BaseModel):
    activated: bool
    sn: Optional[str] = None
    pid: Optional[str] = None
    tier: Optional[str] = None
    expire_at: Optional[str] = None
    message: str = ""
    spec: str = SPEC


def _revoked_sns() -> Set[str]:
    if not _REVOKED.exists():
        return set()
    try:
        d = json.loads(_REVOKED.read_text(encoding="utf-8"))
        return set(d.get("sns", [])) if isinstance(d, dict) else set()
    except Exception:
        return set()


def verify_code(code: str):
    """统一验签入口：旧接口分流与 v2 路由共用，保证只有一套判定。"""
    return yczh_verify.check(code, pid=PID, revoked_sns=_revoked_sns())


# ---------------- ADR-0124 云端版一用户一码 ----------------

def _store_for(uid: Optional[str] = None) -> Path:
    """单机零配置：全局 _STORE（逐字零回归）；云端版：按 uid 分片。"""
    if not identity.is_multi():
        return _STORE
    u = (uid or identity.uid() or "").strip()
    if not u or u == identity.LOCAL_UID:
        return _STORE
    return config.DATA_DIR / "users" / u / "license_v2.json"


def _read_store(f: Path) -> dict:
    try:
        return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    except Exception:
        return {}


def _bindings() -> dict:
    d = _read_store(_BINDINGS)
    return d.get("bindings", {}) if isinstance(d, dict) else {}


def _put_binding(sn: str, uid: str) -> None:
    b = _bindings()
    b[sn] = uid
    _BINDINGS.parent.mkdir(parents=True, exist_ok=True)
    _BINDINGS.write_text(json.dumps({"spec": SPEC, "bindings": b},
                                    ensure_ascii=False, indent=2), encoding="utf-8")


def is_entitled(uid: Optional[str] = None) -> bool:
    """云端版正版门禁：该账号是否有有效授权登记（每次实时复验，防改时间 / 防过期）。
    单机零配置态恒 True —— 免费引流工具定位不变。
    """
    if not identity.is_multi():
        return True
    rec = _read_store(_store_for(uid))
    if not rec.get("code"):
        return False
    ok, _, _, _ = verify_code(rec.get("code", ""))
    return ok


def _save(code: str, p: dict, store: Optional[Path] = None) -> None:
    """登记授权（独立 JSON，不写 licenses 表、不触碰免激活种子）。"""
    f = store or _STORE
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({
        "code": code, "sn": p.get("sn"), "pid": p.get("pid"),
        "tier": p.get("tier"), "exp": p.get("exp"),
        "activated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "spec": SPEC,
    }, ensure_ascii=False, indent=2), encoding="utf-8")


def activate_v2(code: str) -> V2ActivateOut:
    ok, ec, p, msg = verify_code(code)
    if not ok:
        return V2ActivateOut(ok=False, error_code=ec, message=msg)
    sn = str(p.get("sn") or "")
    store: Optional[Path] = None
    if identity.is_multi():
        u = (identity.uid() or "").strip()
        if not u or u == identity.LOCAL_UID:
            return V2ActivateOut(
                ok=False, error_code="E_NO_ACCOUNT",
                message="请先登录账号后再激活（云端版一用户一码）")
        # 先查「本账号是否已绑别的码」：站在当前账号视角判定一用户一码，
        # 双重违反（码已绑他人 + 本账号已绑别的码）时优先报本账号状态，
        # 同时不向请求方泄露「该码与哪个账号绑定」的信息。
        cur_sn = str(_read_store(_store_for(u)).get("sn") or "")
        if cur_sn and cur_sn != sn:
            return V2ActivateOut(
                ok=False, error_code="E_UID_BOUND",
                message="该账号已绑定其他注册码")
        b = _bindings()
        if sn and sn in b and b[sn] != u:
            return V2ActivateOut(
                ok=False, error_code="E_SN_BOUND",
                message="该注册码已绑定其他账号，请使用本账号专属注册码")
        _put_binding(sn, u)
        store = _store_for(u)
    _save(code, p, store)
    return V2ActivateOut(ok=True, message=msg, sn=p.get("sn"),
                         tier=p.get("tier"), expire_at=p.get("exp"))


@router.post("/activate", response_model=V2ActivateOut)
def api_activate(body: V2ActivateIn):
    return activate_v2(body.code)


@router.get("/status", response_model=V2StatusOut)
def api_status():
    f = _store_for()
    if not f.exists():
        return V2StatusOut(activated=False, pid=PID,
                           message="未登记 YCZH-LICENSE-V1 商业授权（本机零配置版照常免费可用）")
    try:
        rec = json.loads(f.read_text(encoding="utf-8"))
    except Exception:
        return V2StatusOut(activated=False, pid=PID, message="授权登记文件损坏，请重新输入注册码")
    # 每次启动/查询都复验（防改系统时间、防过期继续用）
    ok, ec, p, msg = verify_code(rec.get("code", ""))
    if not ok:
        return V2StatusOut(activated=False, pid=PID, message=msg)
    return V2StatusOut(activated=True, sn=rec.get("sn"), pid=PID,
                       tier=rec.get("tier"), expire_at=rec.get("exp"), message=msg)
