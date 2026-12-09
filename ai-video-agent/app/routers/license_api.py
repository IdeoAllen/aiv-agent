"""激活门 API：机器码 / 激活 / 状态。全程离线、不发请求。

注意文件名 license_api.py（避免与 license 包名冲突）。
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter
from pydantic import BaseModel

from .. import db
from ..schemas.license_api import (MachineIdOut, ActivateIn, ActivateOut,
                                   LicenseStatusOut)
from license import machine_id, verify, keyring

router = APIRouter(prefix="/api/license", tags=["license"])


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@router.get("/machine-id", response_model=MachineIdOut)
def get_machine_id():
    detail = machine_id.machine_fp_detail()
    return MachineIdOut(machine_fp=detail["fp"], source=detail["source"])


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
    conn = db.init()
    row = conn.execute(
        """SELECT * FROM licenses WHERE status='active'
           ORDER BY activated_at DESC LIMIT 1""").fetchone()
    if not row:
        return LicenseStatusOut(activated=False,
                                machine_fp=machine_id.machine_fingerprint())
    return LicenseStatusOut(activated=True, role=row["role"], tier=row["tier"],
                            expire_at=row["expire_at"],
                            machine_fp=row["machine_fp"])
