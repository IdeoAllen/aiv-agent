"""激活门 API 模型。E1–E5 错误码见 license/verify.py。"""
from typing import Optional
from pydantic import BaseModel


class MachineIdOut(BaseModel):
    machine_fp: str
    source: str = "cim"
    note: str = "请把此机器码发给管理员换取激活码"


class ActivateIn(BaseModel):
    code: str


class ActivateOut(BaseModel):
    ok: bool
    error_code: Optional[str] = None    # E1..E5
    message: str
    tier: Optional[str] = None
    expire_at: Optional[str] = None


class LicenseStatusOut(BaseModel):
    activated: bool
    role: Optional[str] = None
    tier: Optional[str] = None
    expire_at: Optional[str] = None
    machine_fp: Optional[str] = None
