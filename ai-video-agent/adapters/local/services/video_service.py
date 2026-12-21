"""独立视频服务（数字人唇形 · LipSyncPro 同类契约，ADR-0137 选项 A）。

4.0 面向的服务门面：持有视频原路径契约、provider 分发与降级登记。真正的出站
协议仍由连接器 ``self_lipsync`` 完成，本模块不重复实现云 API / 本地扩展点调用。

Provider 三层：
  1. 云 API 通道：客户自费配置 REST + Bearer Key，效果对齐、费用自担；
  2. 本地扩展点：自有开源权重服务挂载位（受闭源私有 checkpoint / 闭源 PYZ 阻塞，
     未跑通前不冒充可用）；
  3. 诚实降级：通道未启用 / 缺形象或配音 / 服务失败 → 如实 ``degraded`` 或 ``failed``，
     由编排层回落静态底片，绝不卡死、绝不伪造真唇形。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict

from .. import core_modules as _cm
from . import discovery


def health() -> Dict[str, Any]:
    """视频服务健康快照（只读，不触发任何推理）。"""
    return discovery.snapshot("video")


def progress() -> Dict[str, Any]:
    """4.0 GET /video/meta_human_video/progress/ 真值（复用既有进度服务）。"""
    from app.services import m40_contract  # noqa: PLC0415
    return m40_contract.progress("avatar", "video")


def submit(payload: Dict[str, Any], *, video_path: str, audio_path: str,
           out_mp4: str, ffmpeg: str = "") -> Dict[str, Any]:
    """按 4.0 数字人契约提交唇形合成，写 ``out_mp4``。

    返回统一结构：``{status, degraded, data, reason, error}``。

    - ``status``：``done`` / ``degraded`` / ``failed``；
    - ``degraded``：未走真唇形（通道未启用或缺形象 / 配音）时为 True；
    - ``data``：成功时为连接器返回的登记信息；
    - ``reason`` / ``error``：降级或失败原因，如实登记。
    """
    try:
        contract = _cm.validate_lipsync_payload(payload or {})
    except ValueError as e:
        return {"status": "failed", "degraded": True, "data": None,
                "reason": "", "error": f"唇形契约校验失败：{e}"}

    snap = discovery.snapshot("video")
    if not snap["enabled"]:
        return {"status": "degraded", "degraded": True, "data": None,
                "reason": "真唇形通道未配置（云 API 或本地扩展点）；当前由静态底片兜底",
                "error": snap["last_error"]}

    video = (video_path or "").strip()
    audio = (audio_path or str(contract.get("audio_file") or "")).strip()
    if not video or not Path(video).is_file():
        return {"status": "degraded", "degraded": True, "data": None,
                "reason": "缺少形象视频（meta_human_name 对应形象）；由静态底片兜底",
                "error": ""}
    if not audio or not Path(audio).is_file():
        return {"status": "degraded", "degraded": True, "data": None,
                "reason": "缺少配音音频（audio_file）；由静态底片兜底", "error": ""}

    from .. import self_lipsync  # noqa: PLC0415
    try:
        info = self_lipsync.run(
            video_path=video,
            audio_path=audio,
            out_mp4=out_mp4,
            ffmpeg=ffmpeg,
            job_tag=str(contract.get("meta_human_name") or ""),
            lip_type=str(contract.get("type") or "sync"),
            use_super_resolution=bool(contract.get("use_super_resolution", False)),
            use_action_generalization=bool(contract.get("use_action_generalization", False)),
            batch_size=contract.get("batch_size"),
            meta_human_name=str(contract.get("meta_human_name") or ""),
            template_info=contract.get("template_info"),
        )
    except RuntimeError as e:
        return {"status": "failed", "degraded": True, "data": None,
                "reason": "", "error": str(e)}

    return {"status": "done", "degraded": False, "data": info,
            "reason": "", "error": ""}
