"""云配音 · 阿里百炼 Qwen-Audio-TTS（ADR-0079 真实现 / ADR-0082 声音复刻）。

ADR-0082：4.0 ``generateAudio()`` 把 ``prompt_audio``（所选音色样本）提交给
声音克隆服务，生成的就是那个人；复刻音色按 ``voice_id`` 映射选用。此前云端版
只按音色名挑预置发音人，试听是真人样本、生成是另一个人 —— 即「选 A 听 B」。
现按 4.0 语义接入百炼 ``voice-enrollment``：把所选样本复刻成音色再合成。

链路：``voice-enrollment(create_voice)`` → ``query_voice(OK)`` →
``SpeechSynthesizer(voice=voice_id)``；样本 <10 秒按 4.0 下限循环拼接。
无 Key / 复刻失败 → 显式回落 ``adapters/local/tts.py`` 并如实标注，不伪造。

云侧只吃 text + voice；语速/音量/停顿/情感不生效，如实标 supported=False。
"""
from __future__ import annotations

import tempfile
from datetime import datetime, timezone
from pathlib import Path

from . import _dashscope as ds
from ..contracts.model import Artifacts, Error, Files, Metadata
from ..local import tts as local_tts


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _out_dir(ctx: dict) -> Path:
    d = ctx.get("artifacts_dir")
    if d:
        p = Path(d)
        p.mkdir(parents=True, exist_ok=True)
        return p
    return Path(tempfile.mkdtemp(prefix="aiv-cloud-tts-"))


def _fallback(ctx: dict, reason: str) -> Artifacts:
    art = local_tts.run(ctx)
    art.profile_source = "local"
    art.provider = None
    art.payload = dict(art.payload or {})
    art.payload.update({"cloud_fallback": True, "cloud_fallback_reason": reason[:400],
                        "cloud_attempted": "dashscope/voice-enrollment 声音复刻"})
    return art


def run(ctx: dict) -> Artifacts:
    job_id = ctx.get("job_id", "")
    stage = ctx.get("stage") or ctx.get("adapter") or "tts"
    params = ctx.get("params") or {}
    text = local_tts._pick_text(ctx)
    if not text:
        return Artifacts(
            job_id=job_id, profile_source="cloud", provider="dashscope",
            metadata=Metadata(stage=stage, created_at=_now()),
            error=Error(code="INPUT_MISSING", retryable=False,
                        message="云 TTS 需要配音文本（params.text / rewritten_text / 上游 SRT）"))

    key = ds.api_key(ctx)
    if not key:
        return _fallback(ctx, "云端版未配置百炼 Key（内置代付与 BYOK 均为空）")

    voice_selected = str(params.get("voice_id") or "")
    out = _out_dir(ctx)
    wav = out / "tts.wav"

    # 4.0 prompt_audio：有随包样本就复刻；没有样本（如自定义/上传音色）时
    # 退回预置发音人映射，如实标注，不冒充克隆。
    has_sample = ds.voice_sample_path(voice_selected) is not None
    if has_sample:
        try:
            r = ds.tts_clone(text, voice_selected, str(wav), key)
        except ds.CloudError as e:
            return _fallback(ctx, f"云声音复刻失败：{e}")
    else:
        try:
            r = ds.tts_synthesize(text, voice_selected, str(wav), key)
        except ds.CloudError as e:
            return _fallback(ctx, f"云 TTS 调用失败：{e}")

    cloned = bool(r.get("voice_clone"))
    # 4.0 audio 参数链如实标注：云 TTS 当前只吃 text + voice，
    # 语速/音量/停顿/情感不生效，不伪造「已应用」。
    applied = {"speed": float(params.get("tts_speed") or 1.0),
               "volume": float(params.get("tts_volume") or 1.0),
               "pause_in_sentence": params.get("pause_in_sentence", 0),
               "pause_between_sentences": params.get("pause_between_sentences", 0),
               "tts_type": params.get("tts_generate_type") or "direct",
               "emotion": str(params.get("tts_emotion") or ""),
               "emotion_supported": False,
               "voice_clone_supported": cloned,
               "cloud_params_supported": False}
    clone_info = r.get("clone_info") or {}
    payload = {
        "voice_id": voice_selected,
        "voice_selected": voice_selected,
        "voice_applied": r["voice"],
        "voice_clone_supported": cloned,
        "params_applied": applied,
        "vocal_expressivity": applied,
        "tts_model": str(params.get("tts_model") or ""),
        "tts_lang": str(params.get("tts_lang") or "普通话"),
        "engine": (f"dashscope/{r['model']} (voice-enrollment 复刻, voice_id={r['voice']})"
                   if cloned else
                   f"dashscope/{r['model']} (cloud tts, voice={r['voice']})"),
        "engine_source": "cloud", "network": True,
        "cloud_model": r["model"], "cloud_voice": r["voice"],
        "audio_bytes": r["bytes"],
        "text_chars": len(text), "duration": r["duration"],
    }
    if cloned:
        payload.update({
            "clone_voice_id": r["voice"],
            "clone_cached": bool(r.get("cached")),
            "clone_source": clone_info.get("source"),
            "clone_source_duration": clone_info.get("source_duration"),
            "clone_extended": bool(clone_info.get("extended")),
            "clone_ref_duration": clone_info.get("ref_duration"),
            "fallback_note": ("已按所选音色样本复刻，音色与试听同源"
                              + ("（短样本按 4.0 下限循环拼接）"
                                 if clone_info.get("extended") else "")),
        })
    elif not has_sample:
        payload.update({
            "fallback_note": "所选音色无随包参考音频，按音色名映射预置发音人（非克隆）",
        })
    return Artifacts(
        job_id=job_id, profile_source="cloud", provider="dashscope",
        files=Files(wav=str(wav)),
        metadata=Metadata(stage=stage, voice_id=voice_selected or r["voice"],
                          duration=r["duration"], sample_rate=24000,
                          created_at=_now()),
        payload=payload)
