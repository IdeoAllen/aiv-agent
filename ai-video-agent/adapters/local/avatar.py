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
import os
import re
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from app.services import cloud_budget, mouth_roi_quality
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
    """配音时长（秒）：优先 ffprobe，回退 ffmpeg 进度里的**最大值**。

    管道缓冲会让 stderr 里第一条 `time=` 停在半途（读短了会把成片裁短），
    所以回退路径必须取 max 而不是首个匹配（P2，2026-12-21 验收发现）。
    """
    probe = str(Path(ffmpeg).with_name("ffprobe.exe")) if ffmpeg else "ffprobe"
    if Path(probe).is_file():
        r = subprocess.run(
            [probe, "-v", "error", "-show_entries", "format=duration",
             "-of", "csv=p=0", wav],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=60)
        try:
            v = float((r.stdout or "").strip())
            if v > 0:
                return v
        except (TypeError, ValueError):
            pass
    r = subprocess.run(
        [ffmpeg, "-i", wav, "-f", "null", "-"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=60)
    hits = re.findall(r"time=(\d+):(\d+):(\d+\.?\d*)", r.stderr or "")
    if not hits:
        return 0.0
    return max(int(a) * 3600 + int(b) * 60 + float(c) for a, b, c in hits)


_IMAGE_EXT = (".png", ".jpg", ".jpeg", ".webp", ".bmp")


def _is_image(path: str) -> bool:
    return Path(str(path)).suffix.lower() in _IMAGE_EXT


def _still_video(img: str, wav: str, out_mp4: str) -> str:
    """图片形象 → 静止视频（每帧一致），供逐帧唇形引擎驱动。

    兜底路径：`_motion_video()` 不可用时才走这里（只有嘴部会动）。
    """
    ffmpeg = engines.DEFAULT_FFMPEG
    dur = _audio_seconds(wav, ffmpeg) or 10.0
    vf = ("scale=1080:1920:force_original_aspect_ratio=increase:flags=lanczos,"
          "crop=1080:1920,fps=30,format=yuv420p")
    cmd = [ffmpeg, "-y", "-loop", "1", "-framerate", "30", "-i", img,
           "-t", f"{dur:.3f}", "-vf", vf,
           "-c:v", "libx264", "-crf", "16", "-preset", "medium",
           "-pix_fmt", "yuv420p", out_mp4]
    r = subprocess.run(cmd, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=600)
    if r.returncode != 0 or not Path(out_mp4).is_file():
        raise RuntimeError(f"图片转静止视频失败: {(r.stderr or '')[-400:]}")
    return out_mp4


_PHOTO_LOCKED = {
    # 已定版的档位写死在这里，保证不因外部环境变量漂移而变味。
    # 逐个档位调好后往下追加，一次只加一个（增量开发）。
    #   ordinary（图片-标准档）/ enhanced（图片-增强档）：
    #   2026-12-21 成哥拍板 —— 回到「眨眼/微动之前」的版本：
    #   照片逐像素保真（不抠人物、不做仿射、不做合成眨眼），只由唇形引擎改嘴。
    #   任何合成微动都会让人脸被重采样一遍，观感反而比原图差。
    "ordinary": {"motion": "0", "blink": "0"},
    "enhanced": {"motion": "0", "blink": "0"},
}


def _photo_opt(params: dict, env_key: str, default: str) -> str:
    """照片档调参：档位专属值优先于全局值，逐档调参互不牵连。

    查找顺序：``AIV_<ENV>_<TIER>``（如 AIV_PHOTO_MOTION_ENHANCED）→ ``AIV_<ENV>``
    → 该档位已定版值（``_PHOTO_LOCKED``）→ 默认值。
    视频底片链路不读这里，照片档怎么调都不会影响真人底片成片。
    """
    tier = str((params or {}).get("tier_code") or "").strip().lower()
    key = {"AIV_PHOTO_MOTION": "motion", "AIV_PHOTO_BLINK": "blink"}.get(env_key, "")
    if tier:
        v = (os.environ.get(f"{env_key}_{tier.upper()}") or "").strip()
        if v:
            return v
    v = (os.environ.get(env_key) or "").strip()
    if v:
        return v
    if tier and key:
        v = str((_PHOTO_LOCKED.get(tier) or {}).get(key) or "").strip()
        if v:
            return v
    return default


def _motion_video(img: str, wav: str, out_mp4: str,
                  motion: str = "", blink: str = "") -> str:
    """图片形象 → 带微动作的源片（零成本，先「演活」再驱唇形）。

    逐帧唇形引擎只替换嘴部区域，源片逐帧一致就会像「会说话的证件照」
    （owner 原话：不能只动嘴）。这里先用引擎自带 venv 的 photo_motion.py
    给照片叠加极小幅度头部俯仰/轻摆（≤0.8°、≤3.5px），肩部以下锚定；
    幅度低于人脸检测抖动阈值，不会让贴回区跳动。

    引擎或脚本不可用时静默回落 `_still_video()`，行为与改动前一致。
    """
    from . import self_lipsync
    amp = (motion or "1.0").strip()
    # 动作与眨眼都关 ⇒ 直接走静止底片：照片逐像素保真，不做任何仿射/抠图/眨眼合成。
    # 合成微动会把整张脸重采样一遍（head warp + 人物羽化边缘），观感比原图更差，
    # 成哥已否掉；只有显式给了动作倍数才走 photo_motion。
    try:
        if float(amp) <= 0 and float((blink or "0").strip() or 0) <= 0:
            return _still_video(img, wav, out_mp4)
    except ValueError:
        pass
    try:
        py = self_lipsync._local_python()
        script = str(Path(self_lipsync._engine_root()) / "src" / "photo_motion.py")
        if Path(py).is_file() and Path(script).is_file():
            extra = ["--blink", blink] if (blink or "").strip() else []
            r = subprocess.run(
                [py, script, "--image", img, "--audio", wav,
                 "--out", out_mp4, "--motion", amp, *extra,
                 # 人物解析权重目录：抠人物靠它，背景才能逐像素钉死不动
                 "--models_dir", self_lipsync._models_local()],
                capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=900)
            if r.returncode == 0 and Path(out_mp4).is_file():
                return out_mp4
            print(f"photo_motion 失败（rc={r.returncode}）：{(r.stdout or r.stderr or '')[-300:]}")
    except Exception as e:
        print(f"photo_motion 异常，回落静止视频：{type(e).__name__}: {e}")
    return _still_video(img, wav, out_mp4)


def _fit_video(video: str, wav: str, out_mp4: str) -> str:
    """真人视频底片对齐配音时长：底片长了裁掉，短了循环续（只续画面，不带原声）。

    唇形引擎按配音逐帧驱动，源片与配音时长不一致时成片会被截断（短底片）
    或尾部多出一段没人声的画面（长底片）。这里只做时长对齐，不裁剪构图、
    不改帧率 —— 缩放与 25fps 归一由各引擎自己按需处理。
    """
    ffmpeg = engines.DEFAULT_FFMPEG
    dur_a = _audio_seconds(wav, ffmpeg)
    dur_v = _audio_seconds(video, ffmpeg)
    if dur_a <= 0 or dur_v <= 0:
        return video
    if dur_v >= dur_a - 0.05:
        if dur_v - dur_a < 0.2:      # 基本相等，不做重编码，避免多一次转码损失
            return video
        cmd = [ffmpeg, "-y", "-i", video, "-t", f"{dur_a:.3f}",
               "-an", "-c:v", "libx264", "-crf", "16", "-preset", "veryfast",
               "-pix_fmt", "yuv420p", out_mp4]
    else:
        cmd = [ffmpeg, "-y", "-stream_loop", "-1", "-i", video,
               "-t", f"{dur_a:.3f}",
               "-an", "-c:v", "libx264", "-crf", "16", "-preset", "veryfast",
               "-pix_fmt", "yuv420p", out_mp4]
    r = subprocess.run(cmd, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=900)
    if r.returncode != 0 or not Path(out_mp4).is_file():
        raise RuntimeError(f"底片时长对齐失败: {(r.stderr or '')[-300:]}")
    return out_mp4


def _photo_composite(wav: str, video: str, out_mp4: str) -> dict:
    """形象视频 + 配音 → 1080x1920 口播视频（照搬 4.0 合成口径）。"""
    ffmpeg = engines.DEFAULT_FFMPEG
    dur = _audio_seconds(wav, ffmpeg)
    if dur <= 0:
        raise RuntimeError("无法读取配音时长")
    vf = ("scale=1080:1920:force_original_aspect_ratio=increase:flags=lanczos,"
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
    #     核心数字人能力改用本机自有开源权重（MuseTalk / ComfyUI）或客户端自费云
    #     API（百炼 VideoRetalk），彻底不调用复刻对象 4.0 程序。
    #     云端发行包（AIV_MODEL_EDITION=cloud）默认走百炼 VideoRetalk 真口型；
    #     零配置且无 Key 的本地包 → 静默跳过 → 继续走 ② photo 兜底，行为逐字不变。
    #     复用既有 payload 字段，零新增字段 / 表 / 面板；失败一律回落，绝不卡死。
    from . import self_lipsync
    # 调度器在 cloud 档注入 ctx['credentials'].api_key；透传给唇形通道，
    # 避免「配了 Key 却因适配器未读 ctx 而回落静态底片、嘴部像马赛克」。
    cred_key = str((ctx.get("credentials") or {}).get("api_key") or "").strip()
    # 售卖档位由调度器注入目标引擎（ordinary 无、enhanced=dashscope、
    # high_quality=omnihuman），这里显式透传，避免被环境变量默认值覆盖。
    cred_provider = str((ctx.get("credentials") or {}).get("provider") or "").strip()
    self_note = ""
    if self_lipsync.provider(cred_key, provider_override=cred_provider):
        sel_video = _default_avatar_video(params)
        if sel_video and _is_image(sel_video):
            # 传图 + mp3：先铺成带微动作的源片再驱唇形（零成本档）
            try:
                sel_video = _motion_video(
                    sel_video, wav, str(out / "avatar_motion.mp4"),
                    motion=_photo_opt(params, "AIV_PHOTO_MOTION", "1.0"),
                    blink=_photo_opt(params, "AIV_PHOTO_BLINK", ""))
            except Exception as e:
                self_note = f"；图片形象转视频失败（{str(e)[:150]}），已回落本地兜底"
                sel_video = None
        elif sel_video:
            # 真人视频底片：这条链路不做任何合成动作（不抠人物、不贴眨眼），
            # 眨眼/头动全部是视频里真实存在的，唇形引擎只改嘴。
            # 唯一要处理的是时长对齐 —— 配音比底片长就循环续，短就裁。
            try:
                sel_video = _fit_video(video=sel_video, wav=wav,
                                       out_mp4=str(out / "avatar_fit.mp4"))
            except Exception as e:
                self_note = f"；底片时长对齐失败（{str(e)[:150]}）"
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
                    meta_human_name=str(params.get("meta_human_name") or ""),
                    api_key=cred_key, provider_override=cred_provider)
                return Artifacts(
                    job_id=job_id, profile_source="local", provider=None,
                    files=Files(mp4=self_out),
                    metadata=Metadata(stage=stage, created_at=_now(),
                                      duration=info.get("duration", 0.0)),
                    payload={"engine": info["engine"],
                             "provider": info.get("provider"),
                             "engine_source": "local",
                             # ADR-0129：透传逐帧数（run() 既有返回，成功分支此前漏写）。
                             "frames": info.get("frames", 0),
                             # ADR-0124：如实登记是否走客户自费云 API（费用自担）；
                             # 本地自部署开源权重服务仍为 False。字段既有，零新增。
                             "network": bool(info.get("network", False)),
                             "real": True, "degraded": False,
                             "duration": info.get("duration", 0.0),
                             "elapsed_sec": info["elapsed_sec"],
                             "mouth_roi_quality": mouth_roi_quality.inspect_video(
                                 self_out, roi=params.get("mouth_roi")),
                             "out": self_out})
            except cloud_budget.CloudBudgetError:
                raise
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
        if _is_image(avatar_video):
            avatar_video = _motion_video(avatar_video, wav, str(out / "avatar_motion.mp4"))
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
