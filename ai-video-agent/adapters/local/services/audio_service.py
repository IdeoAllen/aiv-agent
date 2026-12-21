"""独立音频服务（音色合成 · IndexTTS-2.0 同类契约，ADR-0137 选项 A）。

4.0 面向的服务门面：持有音频原路径契约、provider 分发与降级登记。真正的出站
协议仍由连接器 ``tts_clone`` 完成，本模块不重复实现云 API / 本地扩展点调用。

Provider 三层：
  1. 云 API 通道：客户自费配置 REST + Bearer Key，效果对齐、费用自担；
  2. 本地扩展点：自有开源权重服务挂载位（受 U1 / 引擎未跑通阻塞，未跑通前不冒充可用）；
  3. 诚实降级：通道未启用 / 缺参考音频 / 服务失败 → 如实 ``degraded`` 或 ``failed``，
     由编排层回落本地兜底，绝不卡死、绝不伪造成功。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Optional

from .. import core_modules as _cm
from . import discovery

_DEGRADED_REF_MISSING = "声音克隆需要参考音频（prompt_audio）；未提供时由本地兜底合成"


def health() -> Dict[str, Any]:
    """音频服务健康快照（只读，不触发任何推理）。"""
    return discovery.snapshot("audio")


def progress() -> Dict[str, Any]:
    """4.0 GET /audio/progress/ 真值（复用既有进度服务）。"""
    from app.services import m40_contract  # noqa: PLC0415
    return m40_contract.progress("tts", "audio")


def submit(payload: Dict[str, Any], *, out_wav: str,
           ref_audio: str = "", ffmpeg: str = "") -> Dict[str, Any]:
    """按 4.0 音频契约提交合成，写 ``out_wav``。

    返回统一结构：``{status, degraded, data, reason, error}``。

    - ``status``：``done`` / ``degraded`` / ``failed``；
    - ``degraded``：未走真克隆（通道未启用或缺参考音频）时为 True；
    - ``data``：成功时为连接器返回的登记信息；
    - ``reason`` / ``error``：降级或失败原因，如实登记。
    """
    try:
        contract = _cm.validate_tts_payload(payload or {})
    except ValueError as e:
        return {"status": "failed", "degraded": True, "data": None,
                "reason": "", "error": f"音频契约校验失败：{e}"}

    snap = discovery.snapshot("audio")
    if not snap["enabled"]:
        return {"status": "degraded", "degraded": True, "data": None,
                "reason": "声音克隆通道未配置（云 API 或本地扩展点）；当前由本地兜底合成",
                "error": snap["last_error"]}

    ref = (ref_audio or str(contract.get("prompt_audio") or "")).strip()
    if not ref or not Path(ref).is_file():
        return {"status": "degraded", "degraded": True, "data": None,
                "reason": _DEGRADED_REF_MISSING, "error": ""}

    from .. import tts_clone  # noqa: PLC0415
    try:
        info = tts_clone.run(
            text=str(contract["text"]),
            ref_audio=ref,
            out_wav=out_wav,
            ffmpeg=ffmpeg,
            ref_text=str(contract.get("ref_text") or ""),
            emo=str(contract.get("emo") or ""),
            tts_type=str(contract.get("tts_type") or "direct"),
            speed=float(contract.get("speed") or 1.0),
            pause1=float((contract.get("pause") or {}).get("pause1", 0.0)),
            pause2=float((contract.get("pause") or {}).get("pause2", 0.0)),
        )
    except RuntimeError as e:
        return {"status": "failed", "degraded": True, "data": None,
                "reason": "", "error": str(e)}

    return {"status": "done", "degraded": False, "data": info,
            "reason": "", "error": ""}
