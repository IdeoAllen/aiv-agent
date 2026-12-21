"""独立音频 / 视频服务 · 4.0 原路径门面路由（ADR-0137 选项 A）。

挂载 4.0 同款两个服务的提交入口与健康探测：

    GET  /audio/health                         音频服务健康快照
    POST /audio/generate/                       音色合成提交（4.0 契约）
    GET  /video/meta_human_video/health         视频服务健康快照
    POST /video/meta_human_video/              数字人唇形提交（4.0 契约）

进度轮询 ``/audio/progress/``、``/video/meta_human_video/progress/`` 由既有
``m40_contract`` 路由承载，本文件不重复注册。

口径：
- 出站协议由 ``tts_clone`` / ``self_lipsync`` 连接器完成，路由只做 4.0 面向门面；
- 通道未启用 / 缺素材 / 服务失败 → 如实 ``degraded`` 或 ``failed``，不伪造成功；
- 响应结构逐字对齐 4.0：``{code:0, message:"success", data:...}``。
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict

from fastapi import APIRouter, Body

from .. import config
from adapters.local import engines
from adapters.local.services import audio_service, video_service

router = APIRouter(tags=["audio-video-service"])


def _ok(data: Dict[str, Any]) -> Dict[str, Any]:
    return {"code": 0, "message": "success", "data": data}


def _resolve_path(path: str) -> str:
    """把相对路径解析到上传 / 产物 / 素材目录；绝对路径且存在则原样返回。"""
    if not path:
        return ""
    p = Path(path)
    if p.is_absolute():
        return str(p) if p.is_file() else path
    for base in (config.UPLOADS_DIR, config.ARTIFACTS_DIR, engines.STATIC_MEDIA_DIR):
        cand = base / path
        if cand.is_file():
            return str(cand)
    return path


def _resolve_avatar(name: str, explicit_video: str) -> str:
    """按形象解析本机视频；显式 video_file 优先。

    口径与 ``scheduler._avatar_asset`` 对齐：先反查用户上传形象
    （media_state state.avatars），再回落内置 manifest 固定素材。上传任意
    视频都能进口播合成，形象不写死。
    """
    if explicit_video:
        return _resolve_path(explicit_video)
    key = (name or "").strip()
    if not key:
        return ""
    # ① 用户上传形象：按 avatar_id 或名称反查 state.avatars
    try:
        from .. import identity
        from adapters.local import video_fx
        sf = identity.state_file()
        if sf.is_file():
            data = json.loads(sf.read_text(encoding="utf-8"))
            item = next((a for a in (data.get("avatars") or [])
                         if str(a.get("id") or "") == key
                         or str(a.get("name") or "") == key), None)
            if item:
                p = video_fx.resolve_media(item.get("video") or "",
                                           data_dir=identity.data_dir())
                if p and Path(p).is_file():
                    return p
    except Exception:
        pass
    # ② 内置 manifest 固定素材兜底
    manifest = engines.STATIC_MEDIA_DIR / "manifest.json"
    if not manifest.is_file():
        return ""
    try:
        items = json.loads(manifest.read_text(encoding="utf-8")).get("items", [])
    except (OSError, json.JSONDecodeError):
        return ""
    for it in items:
        if it.get("group") != "avatars" or it.get("ext") != "mp4":
            continue
        nm = it.get("name") or Path(str(it.get("file", ""))).stem
        if nm == key:
            cand = engines.STATIC_MEDIA_DIR / "avatars" / str(it.get("file", ""))
            if cand.is_file():
                return str(cand)
    return ""


def _resolve_voice_ref(voice_id: str, explicit_prompt: str) -> str:
    """按音色解析参考音频本机路径；显式 prompt_audio 优先。

    口径与 ``tts._resolve_ref_path`` 对齐：显式路径优先，其次按 voice_id
    反查 state.voices 上传音色，保证任意参考音频都能做声音克隆。
    """
    ref = _resolve_path(explicit_prompt)
    if ref:
        return ref
    vid = (voice_id or "").strip()
    if not vid:
        return ""
    try:
        from .. import identity
        from adapters.local import video_fx
        sf = identity.state_file()
        if sf.is_file():
            data = json.loads(sf.read_text(encoding="utf-8"))
            item = next((v for v in (data.get("voices") or [])
                         if str(v.get("id") or "") == vid
                         or str(v.get("voice_id") or "") == vid), None)
            if item:
                p = video_fx.resolve_media(item.get("url") or item.get("sample") or "",
                                           data_dir=identity.data_dir())
                if p and Path(p).is_file():
                    return p
    except Exception:
        pass
    return ""


def _out_dir(job_tag: str) -> Path:
    tag = "".join(ch for ch in (job_tag or "") if ch.isalnum() or ch in "-_")[:24]
    d = config.ARTIFACTS_DIR / ("svc-" + (tag or str(int(time.time()))))
    d.mkdir(parents=True, exist_ok=True)
    return d


# ---------------------------------------------------------------- 音频服务

@router.get("/audio/health")
def audio_health():
    return _ok(audio_service.health())


@router.post("/audio/generate/")
def audio_generate(body: Dict[str, Any] = Body(default={})):
    """4.0 POST /audio/generate/：按音色契约提交合成。

    4.0 payload：``{version, emo, tts_type, text, speed, prompt_audio, pause}``。
    参考音频 ``prompt_audio`` 可为本地路径；未配置克隆通道时如实降级。
    """
    ref = _resolve_voice_ref(str(body.get("voice_id") or ""),
                             str(body.get("prompt_audio") or ""))
    out_dir = _out_dir(str(body.get("job_tag") or ""))
    out_wav = str(out_dir / "tts.wav")
    result = audio_service.submit(
        body, out_wav=out_wav, ref_audio=ref, ffmpeg=engines.DEFAULT_FFMPEG)
    return _ok(result)


# ---------------------------------------------------------------- 视频服务

@router.get("/video/meta_human_video/health")
def video_health():
    return _ok(video_service.health())


@router.post("/video/meta_human_video/")
def video_generate(body: Dict[str, Any] = Body(default={})):
    """4.0 POST /video/meta_human_video/：按数字人契约提交唇形合成。

    4.0 payload：``{type, audio_file, meta_human_name, use_super_resolution,
    use_action_generalization, batch_size, template_info}``。
    形象视频按 ``meta_human_name`` 从素材库解析；未配置真唇形通道时如实降级。
    """
    video = _resolve_avatar(
        str(body.get("meta_human_name") or ""),
        str(body.get("video_file") or ""))
    audio = _resolve_path(str(body.get("audio_file") or ""))
    out_dir = _out_dir(str(body.get("job_tag") or ""))
    out_mp4 = str(out_dir / "avatar.mp4")
    result = video_service.submit(
        body, video_path=video, audio_path=audio,
        out_mp4=out_mp4, ffmpeg=engines.DEFAULT_FFMPEG)
    return _ok(result)
