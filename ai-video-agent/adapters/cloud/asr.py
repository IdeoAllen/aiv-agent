"""云 ASR · 阿里百炼 qwen-audio-3.0-asr-flash（ADR-0079 真实现）。

路径：``POST /api/v1/services/aigc/multimodal-generation/generation``
输入：本地音频 -> 包内 ffmpeg 转 16 kHz mono WAV -> ``data:audio/wav;base64,``
输出：句级文本 + 词级时间轴 -> SRT（files.srt）与 payload.source_text。

统一签名 ``run(ctx) -> Artifacts``，与 ``adapters/local/asr.py`` 同分层：
Key 由 scheduler 注入 ``ctx['credentials']``，本文件不读环境变量里的明文 Key。
云侧不可用时按 4.0 fallback 风格显式回落本地实现，并如实标注，绝不伪造云产物。
"""
from __future__ import annotations

import tempfile
from datetime import datetime, timezone
from pathlib import Path

from . import _dashscope as ds
from ..contracts.model import Artifacts, Error, Files, Metadata
from ..local import asr as local_asr


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _out_dir(ctx: dict) -> Path:
    d = ctx.get("artifacts_dir")
    if d:
        p = Path(d)
        p.mkdir(parents=True, exist_ok=True)
        return p
    return Path(tempfile.mkdtemp(prefix="aiv-cloud-asr-"))


def _fallback(ctx: dict, reason: str) -> Artifacts:
    """云不可用 -> 本地 faster-whisper，并把原因写进 payload（如实）。"""
    art = local_asr.run(ctx)
    art.profile_source = "local"       # 实际在客户机执行，不冒充云档
    art.provider = None
    art.payload = dict(art.payload or {})
    art.payload.update({"cloud_fallback": True, "cloud_fallback_reason": reason[:400],
                        "cloud_attempted": "dashscope/qwen-audio-3.0-asr-flash"})
    return art


def run(ctx: dict) -> Artifacts:
    job_id = ctx.get("job_id", "")
    stage = ctx.get("stage") or ctx.get("adapter") or "asr"
    params = ctx.get("params") or {}
    audio = local_asr._pick_audio(ctx)
    if not audio or not Path(audio).is_file():
        return Artifacts(
            job_id=job_id, profile_source="cloud", provider="dashscope",
            metadata=Metadata(stage=stage, created_at=_now()),
            error=Error(code="INPUT_MISSING", retryable=False,
                        message=f"云 ASR 需要真实音频输入：{audio}"))

    key = ds.api_key(ctx)
    if not key:
        return _fallback(ctx, "云端版未配置百炼 Key（内置代付与 BYOK 均为空）")

    try:
        r = ds.asr_transcribe(audio, key)
    except ds.CloudError as e:
        return _fallback(ctx, f"云 ASR 调用失败：{e}")

    out = _out_dir(ctx)
    srt, txt = out / "asr.srt", out / "asr.txt"
    srt_text = r.get("srt") or ""
    if srt_text:
        srt.write_text(srt_text, encoding="utf-8")
    txt.write_text(r["text"], encoding="utf-8")

    return Artifacts(
        job_id=job_id, profile_source="cloud", provider="dashscope",
        files=Files(srt=str(srt) if srt_text else None),
        metadata=Metadata(stage=stage, created_at=_now(), sample_rate=16000),
        payload={
            "source_text": r["text"], "raw_text": r["text"],
            "language": params.get("language", "zh"),
            "segments": r.get("words") or [],
            "engine": f"dashscope/{r['model']} (cloud asr)",
            "engine_source": "cloud", "network": True,
            "cloud_model": r["model"],
            "srt_status": "ok" if srt_text else "missing_from_cloud",
            "real": True, "text_file": str(txt),
        })
