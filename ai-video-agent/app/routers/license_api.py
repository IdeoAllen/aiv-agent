"""激活门 API：机器码 / 激活 / 状态。全程离线、不发请求。

注意文件名 license_api.py（避免与 license 包名冲突）。
"""
from __future__ import annotations

import json
import time
import uuid
from datetime import date, datetime, timezone

from fastapi import APIRouter
from pydantic import BaseModel

from .. import config, db
from ..schemas.license_api import (MachineIdOut, ActivateIn, ActivateOut,
                                   LicenseStatusOut)
from license import machine_id, verify, keyring

router = APIRouter(prefix="/api/license", tags=["license"])


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _expired(expire_at: str) -> bool:
    """授权是否已过期：支持 `2027-12-31`（当天有效）与带时间的 ISO 串。"""
    text = (expire_at or "").strip()
    if not text:
        return False
    try:
        if len(text) == 10:
            return date.fromisoformat(text) < date.today()
        moment = datetime.fromisoformat(text)
        if moment.tzinfo is None:
            return moment < datetime.now()
        return moment < datetime.now(timezone.utc)
    except (ValueError, TypeError):
        return False


def _active_license(conn):
    return conn.execute(
        "SELECT * FROM licenses WHERE status='active' "
        "ORDER BY activated_at DESC LIMIT 1").fetchone()


def is_activated(conn) -> bool:
    """本机是否已激活且未过期（授权门禁的唯一判定）。"""
    row = _active_license(conn)
    return bool(row) and not _expired(row["expire_at"])


_cache = {"at": 0.0, "ok": False}


def activated() -> bool:
    """带 5 秒缓存的门禁查询：每个请求都开库太浪费，授权状态也不会秒变。"""
    if config.is_saas():
        return True
    now = time.time()
    if now - _cache["at"] < 5:
        return _cache["ok"]
    try:
        conn = db.init()
        ok = is_activated(conn)
        conn.close()
    except Exception:
        ok = False
    _cache.update(at=now, ok=ok)
    return ok


@router.get("/machine-id", response_model=MachineIdOut)
def get_machine_id():
    detail = machine_id.machine_fp_detail()
    return MachineIdOut(machine_fp=detail["fp"], source=detail["source"])


@router.get("/product")
def get_license_product():
    """买断授权商品行情（价格/显存/有效期），供激活页展示；未上架时前端不展示。"""
    from ..services import sale_tiers
    return sale_tiers.get_license_product(db.init())


@router.post("/activate", response_model=ActivateOut)
def activate(body: ActivateIn):
    # ADR-0119 并存分流（成哥拍板「界面零改」）：YCZH1. 前缀 = 通用注册机
    # YCZH-LICENSE-V1 注册码，转产品端只读验签；旧码走原链路，逐字节不变。
    # 只做授权登记 + 有效期展示，不锁功能、不写 licenses 表、不改免激活。
    if body.code.strip().startswith("YCZH1."):
        from . import license_v2_api as _v2
        r = _v2.activate_v2(body.code.strip())
        return ActivateOut(ok=r.ok, error_code=r.error_code, message=r.message,
                           tier=r.tier, expire_at=r.expire_at)
    ok, msg, payload = verify.verify(body.code)
    if not ok:
        return ActivateOut(ok=False, error_code=payload.get("error_code"),
                           message=msg)
    # 写 licenses 表 + 本机加密存储
    conn = db.init()
    lid = payload.get("license_id", uuid.uuid4().hex[:12])
    conn.execute(
        """INSERT INTO licenses(id, license_id, machine_fp, role, tier,
                    features_json, payload_b64, sig_b64, issued_at, expire_at,
                    activated_at, status)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
        (uuid.uuid4().hex[:12], lid, payload.get("machine_fp"),
         payload.get("role", "admin"), payload.get("tier"),
         json.dumps(payload.get("features", {}), ensure_ascii=False),
         body.code.split(".", 1)[0], body.code.split(".", 1)[1],
         payload.get("issued_at"), payload.get("expire_at"), _now(), "active"))
    conn.commit()
    keyring.save_license(body.code)
    return ActivateOut(ok=True, message=msg, tier=payload.get("tier"),
                       expire_at=payload.get("expire_at"))


@router.get("/status", response_model=LicenseStatusOut)
def status():
    # Web 版（saas）走账号 + 积分，不做本机机器码激活，直接放行。
    if config.is_saas():
        return LicenseStatusOut(activated=True, role="user", tier="saas",
                                expire_at=None, machine_fp="cloud")
    conn = db.init()
    row = _active_license(conn)
    if not row:
        return LicenseStatusOut(activated=False,
                                machine_fp=machine_id.machine_fingerprint())
    if _expired(row["expire_at"]):
        return LicenseStatusOut(activated=False, role=row["role"], tier=row["tier"],
                                expire_at=row["expire_at"],
                                machine_fp=row["machine_fp"])
    return LicenseStatusOut(activated=True, role=row["role"], tier=row["tier"],
                            expire_at=row["expire_at"],
                            machine_fp=row["machine_fp"])
