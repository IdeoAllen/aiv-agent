"""配音 · local 真实实现（ADR-0006 / ADR-0015 修订）。

两级引擎：
1. 4.0 在线 → 代理 IndexTTS2 声音克隆（可透传情感/停顿/整段或逐句生成）；
2. 4.0 离线 → 本机 SAPI 中文语音（零网络、零下载；ADR-0015 默认）。
   仅当显式 AIV_TTS_ENGINE=online|auto 时才可能走 edge-tts 且标注 network。
主后端不装重依赖，经 engines.py 子进程调用本机已有 venv 的 worker。

统一签名 run(ctx) -> Artifacts：provider 恒为 None；usage_units 恒为 0。
输入文本优先级：params.text / rewritten_text / source_text → 上游 ASR 的 SRT 兜底。
输出：wav（files.wav）+ 音频元数据（payload，含实际生效的情感配置）。
"""
from __future__ import annotations

import re
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from . import engines
from ..contracts.model import Artifacts, Error, Files, Metadata


def _wav_duration(wav: str) -> float:
    try:
        r = subprocess.run(
            [engines.DEFAULT_FFMPEG, "-i", wav, "-f", "null", "-"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=60)
        m = re.search(r"time=(\d+):(\d+):(\d+\.?\d*)", r.stderr or "")
        if m:
            return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    except Exception:
        pass
    return 0.0


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _out_dir(ctx: dict) -> Path:
    d = ctx.get("artifacts_dir")
    if d:
        p = Path(d)
        p.mkdir(parents=True, exist_ok=True)
        return p
    return Path(tempfile.mkdtemp(prefix="aiv-tts-"))


def _from_srt(ctx: dict) -> str:
    """上游只给了 files 字典时，从 SRT 抽取纯文本（scheduler 的 inputs 形态）。"""
    for files in (ctx.get("inputs") or {}).values():
        if not isinstance(files, dict) or not files.get("srt"):
            continue
        p = Path(files["srt"])
        if not p.is_file():
            continue
        lines = [l.strip() for l in p.read_text(
            encoding="utf-8", errors="replace").splitlines()]
        text = "".join(l for l in lines
                       if l and not l.isdigit() and "-->" not in l)
        if text.strip():
            return text.strip()
    return ""


def _pick_text(ctx: dict) -> str:
    params = ctx.get("params") or {}
    for key in ("text", "rewritten_text", "source_text"):
        v = params.get(key)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return _from_srt(ctx)


def _pick_voice(ctx: dict) -> Optional[str]:
    """只接受 edge-tts 格式的音色名；项目里的中文音色名不误传给引擎。"""
    params = ctx.get("params") or {}
    for key in ("tts_voice", "edge_voice"):
        v = params.get(key)
        if isinstance(v, str) and "-" in v:
            return v
    return None


def _failed(job_id: str, stage: str, code: str, message: str) -> Artifacts:
    return Artifacts(
        job_id=job_id, profile_source="local", provider=None,
        metadata=Metadata(stage=stage, created_at=_now()),
        error=Error(code=code, retryable=False, message=message[:800]))


def _voice_file(ctx: dict) -> Optional[str]:
    """项目选择的音色 → static_media/voices 文件名（用于 4.0 声音克隆）。"""
    params = ctx.get("params") or {}
    vid = params.get("voice_id") or ""
    # voice_id 形如 voice:voices:专业播音男1.mp3 / 本地音色名
    name = vid.split(":")[-1]
    import os
    media = engines.STATIC_MEDIA_DIR / "voices" / name
    if media.is_file():
        return name
    return None


def run(ctx: dict) -> Artifacts:
    """ctx: {job_id, stage, params, inputs, artifacts_dir, ...}"""
    job_id = ctx.get("job_id", "")
    stage = ctx.get("stage") or ctx.get("adapter") or "tts"
    params = ctx.get("params") or {}
    text = _pick_text(ctx)
    if not text:
        return _failed(job_id, stage, "INPUT_MISSING",
                       "TTS 需要配音文本（params.text / rewritten_text / 上游 ASR 的 SRT）")

    out = _out_dir(ctx)
    wav = out / "tts.wav"

    # ① 兼容引擎增强（ADR-0009 首选）：IndexTTS2 声音克隆（参考音色复刻）；
    #    参考实现后端不在 → 自动拉起（能照搬就不自己开发）
    from . import m40
    if m40.ensure_running() and m40.tts_ready():
        voice_file = _voice_file(ctx)
        prompt_url = m40.voice_url(voice_file) if voice_file else ""
        # ADR-0015 补充：4.0 音频侧有情感(feelOptions 6 种 / miniMaxEmotion
        # 10 种)、句中/句间停顿、整段/逐句生成。此前 emotion 形参恒空、pause
        # 恒 0、tts_type 写死 direct —— 声音表现力被静默关掉。现从 params
        # 透传并把生效配置写入 payload；未配置时保持原默认，行为不变。
        emo = str(params.get("tts_emotion") or "")
        p1 = float(params.get("pause_in_sentence") or 0)
        p2 = float(params.get("pause_between_sentences") or 0)
        tts_type = str(params.get("tts_generate_type") or "direct")
        speed = float(params.get("tts_speed") or 1.0)
        vocal = {"emotion": emo, "pause1": p1, "pause2": p2,
                 "tts_type": tts_type, "speed": speed}
        t0 = time.time()
        url = m40.tts(text=text, prompt_audio_url=prompt_url,
                      emotion=emo, pause1=p1, pause2=p2,
                      tts_type=tts_type, speed=speed)
        if url and m40.download(url, str(wav)):
            dur = _wav_duration(str(wav))
            return Artifacts(
                job_id=job_id, profile_source="local", provider=None,
                files=Files(wav=str(wav)),
                metadata=Metadata(stage=stage, voice_id=voice_file or "克隆",
                                  duration=dur, created_at=_now()),
                payload={
                    "voice_id": voice_file,
                    "engine": "compat/IndexTTS2 声音克隆（兼容引擎增强）",
                    "engine_source": "compat",
                    "vocal_expressivity": vocal,
                    "elapsed_sec": round(time.time() - t0, 1),
                    "duration": dur, "real": True,
                })

    # ② 兜底：本机 SAPI 中文语音（ADR-0015 默认，零网络 / 零下载 / 零授权风险）
    #    仅当显式 AIV_TTS_ENGINE=online|auto 时才可能走 edge-tts，且明确标注 network。
    fallback_reason = ("4.0 IndexTTS2 未就绪（后端未在线/引擎未开/克隆或下载失败）；"
                       f"4.0 最近错误：{m40.last_error() or '无'}")
    try:
        r = engines.tts(text=text, out_wav=str(wav), voice=_pick_voice(ctx))
    except engines.EngineError as e:
        return _failed(job_id, stage, "ENGINE_UNAVAILABLE",
                       f"{fallback_reason}；兜底引擎亦失败：{e}")

    is_online = bool(r.get("network"))
    return Artifacts(
        job_id=job_id, profile_source="local", provider=None,
        files=Files(wav=str(wav)),
        metadata=Metadata(stage=stage, voice_id=r.get("voice", "default"),
                          duration=r.get("duration", 0.0),
                          sample_rate=r.get("sample_rate", 24000),
                          created_at=_now()),
        payload={
            "voice_id": r.get("voice"),
            # ADR-0036：4.0 audio「大模型 / 语言」控件如实标注。本机
            # SAPI 不按 MiniMax 维度分派，这里只记录选择、不伪装已生效。
            "tts_model": str(params.get("tts_model") or ""),
            "tts_lang": str(params.get("tts_lang") or "普通话"),
            "engine": r.get("engine") or "sapi-local + ffmpeg pcm_s16le",
            "engine_source": "online" if is_online else "local",
            "network": is_online,
            "degraded": True, "degraded_reason": fallback_reason,
            "fallback_note": ("使用在线 edge-tts（需联网，非本地模型）" if is_online
                              else "使用本机 SAPI 预置中文音色，零网络零下载"),
            "elapsed_sec": r.get("elapsed_sec"),
            "text_chars": r.get("text_chars"),
            "duration": r.get("duration"),
        },
    )
