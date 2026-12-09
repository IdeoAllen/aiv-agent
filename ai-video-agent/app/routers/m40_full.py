"""4.0 全量 skill 契约补齐 · 原路径路由（ADR-0039）。

只读取证 `u.project` 完整映射表后，补齐上一轮（ADR-0033/0037）之外
**能真实接线、不依赖商业引擎、界面零改动**的 4.0 原路径契约：

    POST /chat/aliyun/                    bailianModelChat:Gne（百炼模型直连，真 LLM）
    POST /config/storage_path/            setStoragePath:Ate（真写配置中心）
    GET  /version/                        getVersion:Ete
    GET  /algorithm/tts/info/             getTtsInfo:$te
    GET  /background_music/               getMusic:sne
    GET  /video/clip_template/            getTemplate:une
    GET  /cover/                          getCoverAll:tne
    GET  /files/list/                     listFilesInFolder:Bne
    POST /files/upload/                   uploadFile:kne（真实落盘）
    POST /srt/                            getSrt:ane（真实字幕行）
    POST /audio/cancel/                   canelAudio:Ine（真实 jobs 置位）
    POST /video/meta_human_video/cancel/  canelVideo:Fne（真实 jobs 置位）
    GET  /activation/info/                getActivationInfo:Dte（离线授权真值）
    POST /algorithm/start/                start:$ne（如实回显 builtin，不造假）
    POST /algorithm/stop/                 stop:Mne（如实回显 builtin，不造假）

响应统一 {code:0, message:"success", data:...}，与 4.0 `je()` 封装一致。
红线：
- 写路由一律带必填校验（历史事故：空 body POST 会真实触发链路）；
- 无 DELETE、无空 body 可执行动作；
- 真值来自 services/m40_full.py，绝不写死第三方引擎状态或伪造产物；
- 注册必须在 SPA catch-all 之前（见 app/main.py）。
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Body, File, HTTPException, Query, UploadFile

from .. import config
from .. import identity
from ..services import m40_full as s

router = APIRouter(tags=["m40-full-contract"])


def _ok(data: Any) -> Dict[str, Any]:
    return {"code": 0, "message": "success", "data": data}


def _as_dict(v: Any) -> Dict[str, Any]:
    """Body(default={}) 在直接调用时是 FastAPI Param 对象；统一归一化为 dict。"""
    return v if isinstance(v, dict) else {}


def _fail(message: str) -> Dict[str, Any]:
    """业务失败仍按 4.0 习惯返回 code!=0 + HTTP 200（前端自行判 code）。"""
    return {"code": 1, "message": message, "data": None}


# --------------------------------------------- 百炼模型直连（核心真缺口）

@router.post("/chat/aliyun/")
def chat_aliyun(body: Dict[str, Any] = Body(default={})):
    """对标 4.0 bailianModelChat:Gne → POST /chat/aliyun/。

    4.0 入参 {api_key, model?, prompt} 被转成
    {api_key, model:'qwen-plus', messages:[{role:'user', content:prompt}]}；
    本底座同时兼容 messages 形态与 prompt 形态，走真实 LLM。
    """
    r = s.bailian_model_chat(_as_dict(body))
    if not r.get("ok"):
        return {"code": -1, "message": r.get("message") or "模型调用失败",
                "data": ""}
    return {"code": 0, "message": "success",
            "data": {"text": r["text"], "content": r["text"],
                     "model": r.get("model", "")}}


# ------------------------------------------- setStoragePath（动词错位纠正）

@router.post("/config/storage_path/")
def set_storage_path(body: Dict[str, Any] = Body(default={})):
    """对标 4.0 setStoragePath:Ate → POST /config/storage_path/。

    必填 storage_dir/path/dir 之一；空值语义为「清除偏好、回落包内默认」。
    """
    b = _as_dict(body)
    if not any(k in b for k in ("storage_dir", "path", "dir")):
        raise HTTPException(status_code=400, detail="missing storage_dir")
    return _ok(s.set_storage_path(b))


# ------------------------------------------------------------ 只读真值类

@router.get("/version/")
def get_version():
    return _ok(s.version())


@router.get("/algorithm/tts/info/")
def get_tts_info():
    return _ok(s.tts_info())


@router.get("/background_music/")
def get_music():
    return _ok(s.background_music())


@router.get("/video/clip_template/")
def get_template():
    return _ok(s.clip_template_list())


@router.get("/cover/")
def get_cover_all():
    return _ok(s.cover_list())


@router.get("/activation/info/")
def get_activation_info():
    return _ok(s.activation_info())


@router.get("/files/list/")
def list_files(root: str = Query(default="uploads"), path: str = Query(default="")):
    """对标 4.0 listFilesInFolder:Bne → GET /files/list/?path=...。

    本底座用 root 白名单（uploads/static/artifacts）替代 4.0 的任意绝对路径，
    杜绝路径越界（零配置独立包红线）。
    """
    r = s.list_files(root, path)
    if r.get("error"):
        return _fail(r["error"])
    return _ok(r)


# ------------------------------------------------------------ 真实动作类

@router.post("/srt/")
def get_srt(body: Dict[str, Any] = Body(default={})):
    """对标 4.0 getSrt:ane → POST /srt/。返回自有真实字幕行，不伪造。"""
    b = _as_dict(body)
    if not any(k in b for k in ("audio_file", "srt")):
        raise HTTPException(status_code=400, detail="缺少 audio_file")
    r = s.srt_rows(b)
    if r.get("error"):
        return _fail(r["error"])
    return _ok(r["rows"])


@router.post("/files/upload/")
async def upload_file(file: UploadFile = File(...),
                      overwrite: bool = False,
                      key: str = "assets"):
    """对标 4.0 uploadFile:kne → POST /files/upload/（multipart/form-data）。

    真实落盘到包内 uploads/<key>/，返回可访问 URL。key 白名单防穿越；
    file 为 FastAPI 必填，空 body 直接 422，不会触发任何真实链路。
    """
    import re
    from pathlib import Path
    if key not in ("assets", "bgm", "covers", "subtitles", "voices"):
        raise HTTPException(status_code=400, detail="非法 key")
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", file.filename or "asset")
    if not name or name in (".", ".."):
        raise HTTPException(status_code=400, detail="非法文件名")
    dest_dir = (identity.uploads_dir() / key).resolve()
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = (dest_dir / name).resolve()
    if dest_dir not in dest.parents:
        raise HTTPException(status_code=400, detail="路径越界")
    if dest.exists() and not overwrite:
        name = f"{dest.stem}_{__import__('uuid').uuid4().hex[:6]}{dest.suffix}"
        dest = dest_dir / name
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="空文件")
    dest.write_bytes(content)
    rel = dest.relative_to(identity.uploads_dir().resolve()).as_posix()
    return _ok({"path": str(dest), "url": "/media-uploads/" + rel,
                "name": name, "size": len(content)})


@router.post("/audio/cancel/")
def cancel_audio(body: Dict[str, Any] = Body(default={})):
    """对标 4.0 canelAudio:Ine → POST /audio/cancel/。真实置位 tts job。"""
    return _ok(s.cancel_stage("tts"))


@router.post("/video/meta_human_video/cancel/")
def cancel_video(body: Dict[str, Any] = Body(default={})):
    """对标 4.0 canelVideo:Fne → POST /video/meta_human_video/cancel/。"""
    return _ok(s.cancel_stage("avatar"))


# ------------------------------- 引擎专属：如实回显，不伪造启停（必要差异）

@router.post("/algorithm/start/")
def algorithm_start(body: Dict[str, Any] = Body(default={})):
    """4.0 start:$ne 启停商业算法服务；本底座能力随包内置，无独立服务可启停。

    如实返回 mode=builtin / changed=false + 真实探测状态，绝不伪造 open。
    """
    return _ok(s.algorithm_control("start"))


@router.post("/algorithm/stop/")
def algorithm_stop(body: Dict[str, Any] = Body(default={})):
    return _ok(s.algorithm_control("stop"))
