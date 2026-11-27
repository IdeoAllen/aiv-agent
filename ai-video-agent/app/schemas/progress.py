"""ProgressEvent 模型（线性 stage 语义，ADR-0002）。"""
from typing import Optional
from pydantic import BaseModel


class ProgressEvent(BaseModel):
    type: str = "ProgressEvent"
    job_id: str
    stage: str = ""
    state: str
    percent: Optional[float] = None
    elapsed_ms: int = 0
    message: str = ""
    cancelable: bool = True
    cache_hit: bool = False
    provider: Optional[str] = None
    profile: Optional[str] = None
    ts: str = ""
