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

    # ①' 自研真唇形（ADR-0122 · 2026-12-06 成哥拍板「做我们自己的独立产品」）
    #     核心数字人能力改用本机自有开源权重（MuseTalk / ComfyUI），彻底不调用
    #     复刻对象 4.0 程序。仅当显式配置 AIV_SELF_LIPSYNC_URL 才生效：
    #     客户发行包零配置 → 静默跳过 → 继续走 ② photo 兜底，行为逐字不变。
    #     复用既有 payload 字段，零新增字段 / 表 / 面板；失败一律回落，绝不卡死。
    from . import self_lipsync
    self_note = ""
    if self_lipsync.enabled():
        sel_video = _default_avatar_video(params)
        if sel_video:
            self_out = str(out / "avatar.mp4")
            try:
                info = self_lipsync.run(
                    video_path=sel_video, audio_path=wav,
                    out_mp4=self_out, ffmpeg=engines.DEFAULT_FFMPEG,
                    job_tag=str(job_id),
                    lip_type=str(params.get("video_type") or "sync"),
                    use_super_resolution=bool(params.get("use_super_resolution", False)),
                    use_action_generalization=bool(params.get("use_action_generalization", False)),
                    batch_size=params.get("batch_size"),
                    meta_human_name=str(params.get("meta_human_name") or ""))
                return Artifacts(
                    job_id=job_id, profile_source="local", provider=None,
                    files=Files(mp4=self_out),
                    metadata=Metadata(stage=stage, created_at=_now(),
                                      duration=info.get("duration", 0.0)),
                    payload={"engine": info["engine"],
                             "engine_source": "local",
                             # ADR-0129：透传逐帧数（run() 既有返回，成功分支此前漏写）。
                             "frames": info.get("frames", 0),
                             # ADR-0124：如实登记是否走客户自费云 API（费用自担）；
                             # 本地自部署开源权重服务仍为 False。字段既有，零新增。
                             "network": bool(info.get("network", False)),
                             "real": True, "degraded": False,
                             "duration": info.get("duration", 0.0),
                             "elapsed_sec": info["elapsed_sec"],
                             "out": self_out})
            except Exception as e:
                self_note = f"；自研真唇形未成功（{str(e)[:200]}），已回落本地兜底"
        else:
            self_note = "；自研真唇形未找到形象视频，已回落本地兜底"

    # ① 兼容引擎增强（ADR-0009 首选）：免训练数字人口播视频引擎（真机已验证）；
    #    参考实现后端不在 → 自动拉起（能照搬就不自己开发）
    #    ADR-0122：工程版启动脚本已设 AIV_M40_DISABLE=1，本分支恒不进入；
    #    保留原文仅为兼容历史发行态，禁止再挂 4.0 EXE。
    from . import m40
    reg_note = ""
    if m40.ensure_running() and m40.avatar_ready():
        audio_url = m40.uploads_or_artifacts_url(wav)
        # ADR-0087：引擎的 meta_human_name 必须是其形象库里的模型目录名，
        # 产品侧显示名（形象 02_28_22_036855）会被拼成无效 info.json 路径
        # 而静默失败。按「所选形象视频文件名」解析到引擎真实模型目录，
        # 让所选形象真正驱动唇形，而不是永远拿默认形象或降级循环底片。
        # ADR-0098：解析不到引擎真实模型时**绝不回落** m40.DEFAULT_AVATAR
        # （站立测试数字人.mp4，带「仅供测试 不可商用」水印＝成哥反馈的
        # 「选成哥生成出别人」）。name 为空则下方不调用在线引擎，
        # 直接落入 ② 本地兜底，用 params.avatar_video 所选的成哥形象合成。
        #
        # ADR-0114：动态上传的形象（id 形如 avatar-u-*，或视频在
        # media-uploads/ 下）一律**跳过**模糊前缀解析 —— 否则名字里含
        # 「成哥坐姿」会误命中成哥模型，出现「嘴会动、出的是别人的脸」。
        uploaded = ("avatar-u-" in str(params.get("avatar_id") or "")
                    or "media-uploads" in str(params.get("avatar_video") or ""))
        name = "" if uploaded else m40.resolve_avatar_name(
            params.get("avatar_video") or "",
            params.get("metahuman_avatar") or "",
            params.get("metahuman_name") or "")
        # ADR-0114：模型库里没有该形象时，按 4.0 importLocalMetaHuman 规范
        # 把所选形象视频**注册**成免训练模型（不训练、不重启引擎、只在引擎
        # 自报资源根下新增一个目录），让动态上传的形象也能真正驱动唇形。
        # 注册失败返回空串，下面不发在线请求，落 ② photo 兜底。
        if not name:
            name = m40.register_avatar_model(
                params.get("avatar_video") or "",
                params.get("avatar_id") or "",
                params.get("metahuman_name") or "")
            if not name:
                reg_note = ("；所选形象暂时无法注册为唇形驱动模型"
                            "（驱动服务不在线、视频读不到或模型目录不可写），"
                            "已用该形象视频做成静态口播画面")
        # ADR-0015 补充：4.0 除唇形外还有动作泛化/超分/服务类型等表现力开关。
        # 从 params 透传（未配置时回落环境变量/默认值），并把实际生效配置
        # 写进 payload，避免「嘴型对了但表情/动作被静默锁死」。
        ex = m40.avatar_expressivity(**{
            k: params.get(k) for k in (
                "use_super_resolution", "use_action_generalization",
                "video_type", "batch_size") if params.get(k) is not None})
        t0 = time.time()
        # ADR-0098：没有解析/注册到真实模型就不发在线请求（旧路径会把空 name
        # 交给 avatar_video 内部的 `name or DEFAULT_AVATAR`，又变回测试形象）。
        url = m40.avatar_video(audio_url=audio_url, name=name, expressivity=ex) \
            if name else None
        out_mp4 = str(out / "avatar.mp4")
        if url and m40.download(url, out_mp4) and Path(out_mp4).stat().st_size > 10_000:
            return Artifacts(
                job_id=job_id, profile_source="local", provider=None,
                files=Files(mp4=out_mp4),
                metadata=Metadata(stage=stage, created_at=_now()),
                payload={"engine": "compat/免训练数字人（唇形同步，兼容引擎增强）",
                         "engine_source": "compat",
                         "real": True, "avatar": name,
                         "avatar_model": name,
                         "expressivity": ex,
                         "elapsed_sec": round(time.time() - t0, 1),
                         "out": out_mp4})

    # ② 兜底：形象视频 + 配音 ffmpeg 合成（4.0 不可用时；稳定真实）
    fallback_reason = ("4.0 免训练数字人未就绪（后端未在线/引擎未开/生成或下载失败）；"
                       f"4.0 最近错误：{m40.last_error() or '无'}") + reg_note + self_note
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
