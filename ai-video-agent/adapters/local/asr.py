"""口播文案提取 · local 真实实现（ADR-0006）。

引擎：faster-whisper `small` / CPU int8 / 强制离线（模型已在本机 HF 缓存）。
主后端不装重依赖，经 engines.py 子进程调用本机已有 venv 的 worker。

统一签名 run(ctx) -> Artifacts：provider 恒为 None；usage_units 恒为 0（本地不计量）。
输入音频优先级：params.audio_path / source_audio / audio → 上游 stage 的 wav/mp4。
输出：SRT（files.srt）+ 纯文本（payload.source_text，供项目字段回填）。
"""
from __future__ import annotations

import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from . import engines
from ..contracts.model import Artifacts, Error, Files, Metadata


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _out_dir(ctx: dict) -> Path:
    d = ctx.get("artifacts_dir")
    if d:
        p = Path(d)
        p.mkdir(parents=True, exist_ok=True)
        return p
    return Path(tempfile.mkdtemp(prefix="aiv-asr-"))


def _pick_audio(ctx: dict) -> Optional[str]:
    params = ctx.get("params") or {}
    for key in ("audio_path", "source_audio", "audio", "media_path"):
        if params.get(key):
            return str(params[key])
    for files in (ctx.get("inputs") or {}).values():
        if isinstance(files, dict):
            for key in ("wav", "mp4", "audio"):
                if files.get(key):
                    return str(files[key])
    return None


def _self_audio_url(ctx: dict, audio: str) -> str:
    """本地音频 → 我们自己的静态 URL（4.0 由此拉取）。

    data/uploads 下的文件 → /media-uploads/...；artifacts → /artifacts/...
    """
    from . import m40
    return m40.uploads_or_artifacts_url(audio)


def _failed(job_id: str, stage: str, code: str, message: str) -> Artifacts:
    return Artifacts(
        job_id=job_id, profile_source="local", provider=None,
        metadata=Metadata(stage=stage, created_at=_now()),
        error=Error(code=code, retryable=False, message=message[:800]))


def run(ctx: dict) -> Artifacts:
    """ctx: {job_id, stage, params, inputs, artifacts_dir, ...}"""
    job_id = ctx.get("job_id", "")
    stage = ctx.get("stage") or ctx.get("adapter") or "asr"
    audio = _pick_audio(ctx)
    if not audio or not Path(audio).is_file():
        return _failed(job_id, stage, "INPUT_MISSING",
                       f"ASR 需要真实音频输入，未找到或文件不存在：{audio}")

    out = _out_dir(ctx)
    srt, txt = out / "asr.srt", out / "asr.txt"
    params = ctx.get("params") or {}

    # ⓪ ADR-0090：Step4「生成字幕」= 4.0 getSrt(audio_file)，用的是本项目
    # 配音 wav。零配置客户包不随 4.0 兼容引擎 / faster-whisper 权重，
    # 用「TTS 同一份配音文本 + 音频真实时长」规则对齐产出 SRT。
    # 如实标注 degraded，不冒充语音识别结果；不回写 source_text，
    # 避免把配音文本当成 Step1 提取的原文案。
    if params.get("subtitle_mode") == "generate":
        from .editor import align_srt, audio_duration
        spoken = str(params.get("spoken_text") or "").strip()
        dur = audio_duration(audio)
        if spoken and dur > 0 and align_srt(spoken, dur, str(srt)):
            txt.write_text(spoken, encoding="utf-8")
            return Artifacts(
                job_id=job_id, profile_source="local", provider=None,
                files=Files(srt=str(srt)),
                metadata=Metadata(stage=stage, duration=dur,
                                  sample_rate=16000, created_at=_now()),
                payload={
                    "language": params.get("language", "zh"),
                    "engine": "local/rule-aligned（配音文本+音频时长对齐）",
                    "engine_source": "local", "network": False,
                    "degraded": True,
                    "degraded_reason": "零配置客户包无 ASR 引擎，按配音文本规则对齐生成字幕",
                    "srt_status": "ok", "real": True,
                    "text_file": str(txt), "duration": dur})

    # ① 兼容引擎增强（ADR-0009 首选）：兼容引擎 本地服务的 ASR + 带时间轴字幕。
    #    与 tts/avatar 一致：参考实现后端不在时自动拉起（need_engines=False，
    #    ASR 不需要等 TTS/数字人引擎加载）。
    from . import m40
    degraded_reason = ""
    if m40.ensure_running(need_engines=False):
        audio_url = _self_audio_url(ctx, audio)
        if audio_url:
            text = m40.asr(audio_url)
            if text:
                items = m40.srt_items(audio_url) or []
                srt_text = m40.items_to_srt(items) if items else ""
                if srt_text:
                    srt.write_text(srt_text, encoding="utf-8")
                txt.write_text(text, encoding="utf-8")
                return Artifacts(
                    job_id=job_id, profile_source="local", provider=None,
                    files=Files(srt=str(srt) if srt_text else None),
                    metadata=Metadata(stage=stage, created_at=_now()),
                    payload={
                        "source_text": text, "raw_text": text,
                        "language": params.get("language", "zh"),
                        "segments": items,
                        "engine": "compat/asr+subs（兼容引擎增强）",
                        "engine_source": "compat",
                        # 明确标注，不再让下游「缺字幕但显示成功」
                        "srt_status": "ok" if srt_text else "missing_from_4.0",
                        "real": True,
                        "text_file": str(txt),
                    })
            degraded_reason = "4.0 ASR 未返回文本（音频回拉或识别失败）"
    else:
        degraded_reason = "4.0 未在线且未找到安装包，独立启动失败"
    degraded_reason += f"；4.0 最近错误：{m40.last_error() or '无'}"

    # ② 兜底：本机 faster-whisper（仅 4.0 不可用时；CPU int8、离线）
    try:
        r = engines.asr(audio=audio, out_srt=str(srt), out_txt=str(txt),
                        language=params.get("language", "zh"))
    except engines.EngineError as e:
        return _failed(job_id, stage, "ENGINE_UNAVAILABLE",
                       f"{degraded_reason}；兜底引擎亦失败：{e}")

    return Artifacts(
        job_id=job_id, profile_source="local", provider=None,
        files=Files(srt=str(srt)),
        metadata=Metadata(stage=stage, duration=r.get("duration", 0.0),
                          sample_rate=16000, created_at=_now()),
        payload={
            "source_text": r.get("text", ""),
            "raw_text": r.get("raw_text", ""),
            "language": r.get("language"),
            "segments": r.get("segments"),
            "engine": f"faster-whisper/{r.get('model')} (cpu int8, offline)",
            "engine_source": "local", "network": False,
            "degraded": True, "degraded_reason": degraded_reason,
            "elapsed_sec": r.get("elapsed_sec"),
            "text_file": str(txt),
        },
    )
