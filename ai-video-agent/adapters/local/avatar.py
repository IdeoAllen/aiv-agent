"""数字人口播视频 · local 真实实现（ADR-0008）。

两级引擎，能照搬就不自己开发：
1. compat 代理（首选）：兼容引擎服务 兼容引擎 本地服务在线时
   （AIV_METAHUMAN_URL，默认 127.0.0.1:35005），直接代理其数字人生成接口，
   复用其引擎与形象库；接口不可用时自动降级，绝不卡死。
2. photo 合成（保底）：形象视频（static_media/avatars）+ TTS 配音
   → ffmpeg 合成 1080x1920 口播视频（循环/裁切对齐音频时长）。

统一签名 run(ctx) -> Artifacts。provider None；usage_units 0。
"""
from __future__ import annotations

import json
import re
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from . import engines
from ..contracts.model import Artifacts, Error, Files, Metadata

STATIC_MEDIA = engines.STATIC_MEDIA_DIR


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _out_dir(ctx: dict) -> Path:
    d = ctx.get("artifacts_dir")
    if d:
        p = Path(d)
        p.mkdir(parents=True, exist_ok=True)
        return p
    return Path(tempfile.mkdtemp(prefix="aiv-ava-"))


def _failed(job_id: str, stage: str, code: str, message: str) -> Artifacts:
    return Artifacts(
        job_id=job_id, profile_source="local", provider=None,
        metadata=Metadata(stage=stage, created_at=_now()),
        error=Error(code=code, retryable=False, message=message[:800]))


def _pick_wav(ctx: dict) -> Optional[str]:
    """上游 TTS 的 wav：params 或 inputs 里最近的产物。"""
    params = ctx.get("params") or {}
    for key in ("wav", "audio_path", "audio"):
        v = params.get(key)
        if v and Path(v).is_file():
            return str(v)
    inputs = ctx.get("inputs") or {}
    for stage in ("tts", "asr"):
        files = inputs.get(stage) or {}
        v = files.get("wav")
        if v and Path(v).is_file():
            return str(v)
    return None


def _default_avatar_video(params: dict) -> Optional[str]:
    """默认形象视频：优先 params.avatar_video，否则素材库第一个数字人视频。"""
    v = params.get("avatar_video")
    if v and Path(v).is_file():
        return str(v)
    manifest = STATIC_MEDIA / "manifest.json"
    if not manifest.is_file():
        return None
    try:
        items = json.loads(manifest.read_text(encoding="utf-8")).get("items", [])
    except Exception:
        return None
    for it in items:
        if it.get("group") == "avatars" and it.get("ext") == "mp4":
            p = STATIC_MEDIA / "avatars" / it.get("file", "")
            if p.is_file():
                return str(p)
    return None


def _audio_seconds(wav: str, ffmpeg: str) -> float:
    r = subprocess.run(
        [ffmpeg, "-i", wav, "-f", "null", "-"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=60)
    m = re.search(r"time=(\d+):(\d+):(\d+\.?\d*)", r.stderr or "")
    if not m:
        return 0.0
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


def _photo_composite(wav: str, video: str, out_mp4: str) -> dict:
    """形象视频 + 配音 → 1080x1920 口播视频（照搬 4.0 合成口径）。"""
    ffmpeg = engines.DEFAULT_FFMPEG
    dur = _audio_seconds(wav, ffmpeg)
    if dur <= 0:
        raise RuntimeError("无法读取配音时长")
    vf = ("scale=1080:1920:force_original_aspect_ratio=increase,"
          "crop=1080:1920,fps=30")
    cmd = [ffmpeg, "-y",
           "-stream_loop", "-1", "-i", video,
           "-i", wav,
           "-t", f"{dur:.3f}",
           "-vf", vf,
           "-map", "0:v:0", "-map", "1:a:0",
           *engines.ffmpeg_video_opts(21),
           "-c:a", "aac", "-b:a", "160k", "-shortest",
           out_mp4]
    t0 = time.time()
    r = subprocess.run(cmd, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=600)
    if r.returncode != 0 or not Path(out_mp4).is_file():
        raise RuntimeError(f"ffmpeg 合成失败: {(r.stderr or '')[-500:]}")
    return {"engine": "photo+ffmpeg", "duration": round(dur, 1),
            "elapsed_sec": round(time.time() - t0, 1)}


def run(ctx: dict) -> Artifacts:
    job_id = ctx.get("job_id", "")
    stage = ctx.get("stage") or ctx.get("adapter") or "avatar"
    params = ctx.get("params") or {}
    out = _out_dir(ctx)

    wav = _pick_wav(ctx)
    if not wav:
        return _failed(job_id, stage, "INPUT_MISSING",
                       "数字人合成需要配音音频：请先在第③步生成配音")

    # ① 兼容引擎增强（ADR-0009 首选）：免训练数字人口播视频引擎（真机已验证）；
    #    参考实现后端不在 → 自动拉起（能照搬就不自己开发）
    from . import m40
    if m40.ensure_running() and m40.avatar_ready():
        audio_url = m40.uploads_or_artifacts_url(wav)
        name = str(params.get("metahuman_avatar") or m40.DEFAULT_AVATAR)
        # ADR-0015 补充：4.0 除唇形外还有动作泛化/超分/服务类型等表现力开关。
        # 从 params 透传（未配置时回落环境变量/默认值），并把实际生效配置
        # 写进 payload，避免「嘴型对了但表情/动作被静默锁死」。
        ex = m40.avatar_expressivity(**{
            k: params.get(k) for k in (
                "use_super_resolution", "use_action_generalization",
                "video_type", "batch_size") if params.get(k) is not None})
        t0 = time.time()
        url = m40.avatar_video(audio_url=audio_url, name=name, expressivity=ex)
        out_mp4 = str(out / "avatar.mp4")
        if url and m40.download(url, out_mp4) and Path(out_mp4).stat().st_size > 10_000:
            return Artifacts(
                job_id=job_id, profile_source="local", provider=None,
                files=Files(mp4=out_mp4),
                metadata=Metadata(stage=stage, created_at=_now()),
                payload={"engine": "compat/免训练数字人（兼容引擎增强）",
                         "engine_source": "compat",
                         "real": True, "avatar": name,
                         "expressivity": ex,
                         "elapsed_sec": round(time.time() - t0, 1),
                         "out": out_mp4})

    # ② 兜底：形象视频 + 配音 ffmpeg 合成（4.0 不可用时；稳定真实）
    fallback_reason = ("4.0 免训练数字人未就绪（后端未在线/引擎未开/生成或下载失败）；"
                       f"4.0 最近错误：{m40.last_error() or '无'}")
    avatar_video = _default_avatar_video(params)
    if not avatar_video:
        return _failed(job_id, stage, "INPUT_MISSING",
                       f"{fallback_reason}；且未找到数字人形象视频素材（app/static_media/avatars）")
    out_mp4 = str(out / "avatar.mp4")
    try:
        info = _photo_composite(wav, avatar_video, out_mp4)
    except Exception as e:
        return _failed(job_id, stage, "ENGINE_UNAVAILABLE",
                       f"{fallback_reason}；兜底合成亦失败：{e}")

    return Artifacts(
        job_id=job_id, profile_source="local", provider=None,
        files=Files(mp4=out_mp4),
        metadata=Metadata(stage=stage, duration=info.get("duration", 0.0),
                          created_at=_now()),
        payload={**info, "real": True,
                 "engine_source": "local", "network": False,
                 "degraded": True, "degraded_reason": fallback_reason,
                 "avatar_video": Path(avatar_video).name,
                 "metahuman_proxy": "offline（兼容引擎服务在线时自动走其数字人引擎）"})
