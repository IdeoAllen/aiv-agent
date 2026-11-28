"""4.0 原路径契约路由（ADR-0033 · 底层技术全量 1:1 复刻）。

路径逐字对齐 4.0 `app.asar` 解包 与运行态只读实测：

    GET  /config/prompt/                     提示词 prompt1 / prompt2（逐字 1:1）
    POST /config/prompt/                     配置提示词（真写入、真影响 custom 改写）
    GET  /config/?key=...                    配置读取（未配置返回 data:null）
    POST /config/                            配置写入（真落库）
    GET  /config/storage_path/               存储目录
    GET  /algorithm/status/                  音频/视频服务 7 字段状态
    GET  /audio/progress/                    音频生成进度 {status,data,url,srt}
    GET  /video/meta_human_video/progress/   视频生成进度 {status,urlData,data}
    GET  /video/clip_template/info/          剪辑模板列表
    GET  /cover/template/info/               封面模板列表
    GET  /video/publish/platforms/           发布平台（抖音/快手/视频号/小红书）
    GET  /video/publish/accounts/            发布账号（实测 []）

响应结构统一 {code:0, message:"success", data:...}，与 4.0 实测一致。

红线：
- 全部为 GET 只读或显式 key/value 的 POST；不做空 body 探测（4.0 历史事故）。
- 真值来自 services/m40_contract.py，绝不硬编码第三方路径或写死状态。
- 注册必须在 SPA catch-all 之前（见 app/main.py）。
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Body, Query

from ..services import m40_contract as c

router = APIRouter(tags=["m40-contract"])


def _ok(data: Any) -> Dict[str, Any]:
    return {"code": 0, "message": "success", "data": data}


@router.get("/config/prompt/")
def get_prompt():
    return _ok(c.prompt_payload())


@router.post("/config/prompt/")
def set_prompt(body: Dict[str, Any] = Body(default={})):
    """4.0 POST /config/prompt/（configPrompt → reSetOk）：真写入配置中心。

    4.0 改写页「配置」弹窗提交 {prompt1, prompt2}，保存成功后 getSetting()
    读回并用于 custom 改写；本底座写入 state.config，GET /config/prompt/ 生效。
    返回写入后的当前真值，code=0 与 4.0 isSuccessResponse 一致。
    """
    c.prompt_set(body or {})
    return _ok(c.prompt_payload())


@router.get("/config/")
def get_config(key: str = Query(default="")):
    return _ok(c.config_get(key) if key else None)


@router.post("/config/")
def set_config(body: Dict[str, Any] = Body(default={})):
    c.config_set(body or {})
    return _ok(None)


@router.get("/config/storage_path/")
def get_storage_path():
    # ADR-0039：POST /config/storage_path/（setStoragePath）写入的偏好在此读回生效，
    # 与 4.0 configPrompt → getSetting 同款「写入→读回」skill 用法闭环。
    from ..services import m40_full as f
    return _ok(f.storage_path_with_pref())


@router.get("/algorithm/status/")
def get_algorithm_status():
    return _ok(c.algorithm_status())


@router.get("/audio/progress/")
def get_audio_progress():
    return _ok(c.progress("tts", "audio"))


@router.get("/video/meta_human_video/progress/")
def get_video_progress():
    return _ok(c.progress("avatar", "video"))


@router.get("/video/clip_template/info/")
def get_clip_templates():
    return _ok(c.clip_templates())


@router.get("/cover/template/info/")
def get_cover_templates():
    return _ok(c.cover_templates())


@router.get("/video/publish/platforms/")
def get_platforms():
    return _ok(c.platforms())


@router.get("/video/publish/accounts/")
def get_accounts():
    return _ok(c.accounts())
