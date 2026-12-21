"""云配音 · 阿里百炼 Qwen-Audio-TTS（ADR-0079 真实现 / ADR-0082 声音复刻）。

ADR-0082：4.0 ``generateAudio()`` 把 ``prompt_audio``（所选音色样本）提交给
声音克隆服务，生成的就是那个人；复刻音色按 ``voice_id`` 映射选用。此前云端版
只按音色名挑预置发音人，试听是真人样本、生成是另一个人 —— 即「选 A 听 B」。
现按 4.0 语义接入百炼 ``voice-enrollment``：把所选样本复刻成音色再合成。

链路：``voice-enrollment(create_voice)`` → ``query_voice(OK)`` →
``SpeechSynthesizer(voice=voice_id)``；样本 <10 秒按 4.0 下限循环拼接。
无 Key → 显式回落 ``adapters/local/tts.py`` 并如实标注，不伪造；有 Key 但云端
报错（欠费、超时、内容审核等）→ 明确失败，**不**静默降级到本地引擎。

云侧只吃 text + voice；语速/音量/停顿/情感不生效，如实标 supported=False。
字幕随合成一起产出（files.srt）：文字与这份配音文案逐字一致，时间轴优先用
云端返回的词级时间戳，拿不到才按字数估算 —— 不再让下游的 ASR 文本顶替。
"""
from __future__ import annotations

import tempfile
from datetime import datetime, timezone
from pathlib import Path

from . import _dashscope as ds
from . import minimax_tts
from ..contracts.model import Artifacts, Error, Files, Metadata
from ..local import tts as local_tts


def _is_minimax(ctx: dict, params: dict) -> bool:
    """provider 显式 minimax，或所选大模型归一化为 MiniMax / 海螺。

    但声音库音色已按渠道标注（params.tts_voice_provider）：选的是百炼系统
    音色就必须走百炼，不能被前端历史默认的 audio.model=MiniMax 拉回
    MiniMax（账户欠费时 1008，且百炼音色名在 MiniMax 上是无效音色）。
    """
    if str(params.get("tts_voice_provider") or "").strip().lower() == "dashscope":
        return False
    prov = str((ctx.get("credentials") or {}).get("provider") or "").lower()
    model = str(params.get("tts_model") or "").lower()
    return prov == "minimax" or model in ("minimax", "海螺", "minimax speech")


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
    """仅用于「压根没配任何云 Key」这一种情况：允许用本地引擎，并如实标注。

    云端错误一律不再走这里（见 _cloud_failure）：静默降级会把用户选的女声换成
    系统男声，且 payload 仍写着 provider=dashscope，问题被彻底掩盖。
    """
    art = local_tts.run(ctx)
    art.profile_source = "local"
    art.provider = None
    art.payload = dict(art.payload or {})
    art.payload.update({"cloud_fallback": True, "cloud_fallback_reason": reason[:400],
                        "cloud_attempted": "dashscope/voice-enrollment 声音复刻"})
    return art


def _cloud_failure(ctx: dict, reason: str, err: Exception) -> Artifacts:
    """云端 TTS 失败 → 明确失败，绝不静默降级到本地 edge-tts。

    以前这里回落 adapters.local.tts：用户选的女声被换成系统男声
    （zh-CN-YunxiNeural），既不报错也不提示，payload 里还写着 provider=dashscope。
    现在只把原因与下一步说清楚，交给调度器按错误码处理（欠费还会先提示、
    再切另一家云渠道重试一次）。
    """
    job_id = ctx.get("job_id", "")
    stage = ctx.get("stage") or ctx.get("adapter") or "tts"
    return Artifacts(
        job_id=job_id, profile_source="cloud", provider="dashscope",
        metadata=Metadata(stage=stage, created_at=_now()),
        error=Error(
            code="CLOUD_UNAVAILABLE", retryable=True,
            message=(f"{reason}：{str(err or '')[:300]}。请检查该渠道的 Key 与余额，"
                     "或到第 3 步改用另一家渠道的音色后重试（未做任何本机降级）")))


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

    # MiniMax 渠道直连（原生协议 /v1/voice_clone + /v1/t2a_v2）
    if _is_minimax(ctx, params):
        return minimax_tts.run(ctx)

    key = ds.api_key(ctx)
    # 本地算力版内置凭证：**只用于声音复刻**（随包样本 / 用户上传音色）。
    # 语音库系统音色的合成（下面的 sys_voice 分支）仍然要求配置自己的 Key，
    # 内置凭证不会被借去跑别的云能力。
    clone_key = ""
    try:
        from license import builtin_voice
        clone_key = builtin_voice.key("dashscope")
    except Exception:
        clone_key = ""
    if not key and not clone_key:
        return _fallback(ctx, "云端版未配置百炼 Key（内置代付与 BYOK 均为空）")

    voice_selected = str(params.get("voice_id") or "")
    # 声音库里的百炼系统音色（scheduler 标注 tts_voice_provider=dashscope）：
    # 音色名直传合成，既不当复刻样本、也不去 create_voice —— 否则会把
    # 「longanyang」这种发音人名当成音色样本提交，直接判定失败。
    sys_voice = ""
    if str(params.get("tts_voice_provider") or "").strip().lower() == "dashscope":
        sys_voice = str(params.get("tts_voice_id") or "").strip()
    out = _out_dir(ctx)
    wav = out / "tts.wav"

    # 4.0 prompt_audio：有随包样本就复刻；没有样本（如自定义/上传音色）时
    # 退回预置发音人映射，如实标注，不冒充克隆。
    has_sample = ds.voice_sample_path(voice_selected) is not None
    if sys_voice:
        if not key:
            # 内置凭证只解锁声音复刻，语音库系统音色仍需自己的 Key，绝不借用。
            return _fallback(ctx, "内置凭证仅用于声音复刻；「声音库」音色合成请在"
                                  "「模型配置」填写自己的百炼 Key")
        try:
            r = ds.tts_synthesize(text, voice_selected, str(wav), key,
                                  voice_override=sys_voice,
                                  model_override=str(params.get("tts_voice_model") or ""))
        except ds.CloudError as e:
            return _cloud_failure(ctx, "云 TTS 调用失败", e)
    elif has_sample:
        try:
            r = ds.tts_clone(text, voice_selected, str(wav), key or clone_key)
        except ds.CloudError as e:
            return _cloud_failure(ctx, "云声音复刻失败", e)
    else:
        if not key:
            return _fallback(ctx, "内置凭证仅用于声音复刻；该音色没有可用样本，"
                                  "语音库合成请在「模型配置」填写自己的百炼 Key")
        try:
            r = ds.tts_synthesize(text, voice_selected, str(wav), key)
        except ds.CloudError as e:
            return _cloud_failure(ctx, "云 TTS 调用失败", e)

    cloned = bool(r.get("voice_clone"))
    # 字幕与语音同源：TTS 用的就是这份文案，顺手在这里产出 SRT。
    # 云端给了词级时间轴就用它（tts-align），没有才按字数估算（tts-estimate）。
    # 此前 tts 从不产出字幕，剪辑只能去拿原始素材的 ASR 文本 —— 文字与
    # 重写后的配音不是同一份，还常常没有时间轴，成片后半段直接没字幕。
    from ..local.editor import audio_duration, write_tts_srt
    # 时长优先量真实音频文件：云端回报值可能是错量级（实测 44739 vs 实际
    # 23.5 秒），字幕时间轴按它排就会「一半时长没有字幕」。
    dur = float(r.get("duration") or 0)
    try:
        _real = audio_duration(str(wav))
    except Exception:
        _real = 0.0
    if _real > 0:
        dur = _real
    srt_path, srt_source = write_tts_srt(text, dur, out, words=r.get("words"))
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
        "text_chars": len(text), "duration": dur,
        # 字幕来源如实标注：tts-align=云端词级时间轴，tts-estimate=按字数估算
        "subtitle_source": srt_source or "none",
        "word_timestamps": bool(r.get("words")),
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
    elif sys_voice:
        payload.update({
            "system_voice": True,
            "fallback_note": "使用百炼系统音色直传合成（非声音复刻）",
        })
    elif not has_sample:
        payload.update({
            "fallback_note": "所选音色无随包参考音频，按音色名映射预置发音人（非克隆）",
        })
    return Artifacts(
        job_id=job_id, profile_source="cloud", provider="dashscope",
        files=Files(wav=str(wav), srt=srt_path or None),
        metadata=Metadata(stage=stage, voice_id=voice_selected or r["voice"],
                          duration=dur, sample_rate=24000,
                          created_at=_now()),
        payload=payload)
