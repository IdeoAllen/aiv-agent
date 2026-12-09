"""4.0 底层契约「真值」服务（ADR-0033 · 全量 1:1 复刻）。

唯一职责：把 4.0 运行态实测到的原路径契约（/config/prompt/、/algorithm/status/、
/audio/progress/、/video/.../progress/、模板/平台/账号）收敛到一处真源，
供 `app/routers/m40_contract.py` 暴露。

三条红线：
1. 提示词 / 人设 / 平台等真值来自我方自有资产（rewrite.md / static_media），
   不硬编码任何第三方安装路径，也不借用第三方资产名。
2. 状态与进度来自本机真实 job / 引擎探测，绝不写死「已启动」「100%」。
3. 响应结构逐字对齐 4.0 实测：{code:0, message:"success", data:...}。

必要差异（在 ADR-0033 如实登记）：4.0 的模板 dirs/路径字段指向其安装目录，
本产品是零配置独立包，返回自有 data/ 目录；不复制第三方绝对路径。
"""
from __future__ import annotations

import os
import shutil
import sqlite3
from pathlib import Path
from typing import Any, Dict, Optional

from .. import config

# 4.0 GET /video/publish/platforms/ 运行态实测真值（顺序/字段逐字一致）
PLATFORMS = [
    {"platform": "douyin", "name": "抖音"},
    {"platform": "kuaishou", "name": "快手"},
    {"platform": "shipinhao", "name": "视频号"},
    {"platform": "xiaohongshu", "name": "小红书"},
]

_STATUS_CACHE: Dict[str, Any] = {}


def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(str(config.DB_PATH), timeout=5)
    conn.row_factory = sqlite3.Row
    return conn


def _default_prompt_payload() -> Dict[str, str]:
    """4.0 出厂真值：prompt1 逐字复刻，prompt2 空串。

    4.0 实测 data.prompt1 首尾各带一个换行（raw 1775 字符，strip 后 1773）；
    本产品按同样形态返回，保证连首尾空白也 1:1，而不只是「strip 后相同」。
    prompt2 实测为空串（默认人设在前端硬编码，本产品同样放前端 PERSONA_DEFAULT）。
    """
    from adapters.local import rewrite
    sys_p, _ = rewrite._load_prompt("rewrite.md")
    return {"prompt1": "\n" + sys_p.strip() + "\n", "prompt2": ""}


def prompt_custom() -> Dict[str, str]:
    """4.0 getSetting 的「用户自定义值」：仅返回配置中心显式存过的键。

    出厂真值（未配置过）返回空 dict —— custom 改写不传 prompt1/prompt2 时
    行为与历史逐字一致，不因本次契约补齐而改变默认链路。
    """
    try:
        cfg = _state().get("config") or {}
    except Exception:
        return {}
    out: Dict[str, str] = {}
    for key in ("prompt1", "prompt2"):
        v = cfg.get("m40_" + key)
        if v is not None:
            out[key] = str(v)
    return out


def prompt_payload() -> Dict[str, str]:
    """4.0 GET /config/prompt/（getSetting）：读当前生效的 prompt1/prompt2。

    用户在「配置」弹窗通过 POST /config/prompt/（configPrompt / reSetOk）
    自定义后以配置中心为准；未配置时回落出厂真值（逐字 1:1）。
    """
    d = _default_prompt_payload()
    d.update(prompt_custom())
    return d


def prompt_set(payload: Dict[str, Any]) -> bool:
    """4.0 POST /config/prompt/（configPrompt）：真写入配置中心。

    4.0 改写页「配置」弹窗提交 {prompt1, prompt2} 落库，getSetting 读回，
    custom 改写消费同一份 —— 保证 skill 用法闭环，而非写空壳假成功。
    """
    try:
        st = _state()
        cfg = st.setdefault("config", {})
        for key in ("prompt1", "prompt2"):
            if key not in payload:
                continue
            val = payload[key]
            # 4.0 语义：用户清空配置 → 回落后端内置 prompt1 / 默认人设。
            # 空串视为「删除该键」，绝不能把出厂真值覆盖成空串。
            if val is None or str(val).strip() == "":
                cfg.pop("m40_" + key, None)
            else:
                cfg["m40_" + key] = val
        _save_state(st)
        return True
    except Exception:
        return False


def _probe_tts() -> bool:
    from adapters.local import engines
    for need in ("sapi", "edge"):
        try:
            engines.detect(need=need)
            return True
        except Exception:
            continue
    return False


def _probe_ffmpeg() -> bool:
    if shutil.which("ffmpeg"):
        return True
    # 零配置发行包：bin/ffmpeg.exe 随包，位于发行包根（server/ 的同级）
    for base in (config.ROOT / "bin", config.ROOT.parent / "bin"):
        if (base / "ffmpeg.exe").is_file() or (base / "ffmpeg").is_file():
            return True
    return False


def algorithm_status() -> Dict[str, str]:
    """4.0 GET /algorithm/status/ 同款 7 字段，值来自本机真实探测（带缓存）。

    我方只有一条内置自足链路：TTS（SAPI/edge）与 ffmpeg 合成。
    v1_voice / v3_voice / video_pro 是我方不存在的服务，如实返回 close；
    不为了「看起来全绿」硬编码 open。
    """
    if "data" in _STATUS_CACHE:
        return dict(_STATUS_CACHE["data"])
    tts = _probe_tts()
    ff = _probe_ffmpeg()
    data = {
        "v1_voice_status": "close",
        "v2_voice_status": "open" if tts else "close",
        "v3_voice_status": "close",
        "video_status": "open" if ff else "close",
        "video_sync_status": "open" if ff else "close",
        "video_pro_status": "close",
        "current_video_type": "sync",
    }
    _STATUS_CACHE["data"] = dict(data)
    return data


def progress(stage: str, kind: str) -> Dict[str, Any]:
    """4.0 /audio/progress/ 与 /video/meta_human_video/progress/ 真值。

    status / percent 来自 jobs 表真实状态；url / srt 来自 projects 真实产物列。
    绝不写死 done/100 —— 没有任务就如实返回 idle/0。
    """
    try:
        conn = _conn()
    except Exception:
        return _empty_progress(kind)
    try:
        job = conn.execute(
            "SELECT * FROM jobs WHERE stage=? ORDER BY created_at DESC LIMIT 1",
            (stage,)).fetchone()
        state = (job["state"] if job else "") or ""
        pct = int(job["percent"] or 0) if job else 0
        status = {"succeeded": "done", "generating": "generating",
                  "queued": "generating", "failed": "failed"}.get(state, "idle")
        url, srt = "", None
        if job:
            proj = conn.execute("SELECT * FROM projects WHERE id=?",
                                (job["project_id"],)).fetchone()
            if proj:
                d = dict(proj)
                if kind == "audio":
                    url = str(d.get("audio_url") or "")
                    srt = d.get("srt_url") or None
                else:
                    url = str(d.get("video_url") or "")
        if status == "done" and pct < 100:
            pct = 100
        url = _abs_url(url)
        if srt:
            srt = _abs_url(str(srt))
        if kind == "audio":
            return {"status": status, "data": pct, "url": url or None,
                    "srt": srt}
        return {"status": status, "urlData": url or None, "data": pct}
    except Exception:
        return _empty_progress(kind)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def _empty_progress(kind: str) -> Dict[str, Any]:
    if kind == "audio":
        return {"status": "idle", "data": 0, "url": None, "srt": None}
    return {"status": "idle", "urlData": None, "data": 0}


def _abs_url(u: str) -> str:
    """4.0 返回完整 http URL；我方把同源相对路径补成真实可访问绝对地址。"""
    if not u:
        return ""
    if u.startswith("http://") or u.startswith("https://"):
        return u
    if not u.startswith("/"):
        u = "/" + u
    return f"http://127.0.0.1:{config.PORT}{u}"


def _state():
    from ..routers import media as media_router
    return media_router._load_state()


def _save_state(st) -> None:
    from ..routers import media as media_router
    media_router._save_state(st)


def config_get(key: str) -> Any:
    """4.0 GET /config/?key=... 真值：未配置返回 null（4.0 实测 data:null）。"""
    try:
        cfg = _state().get("config") or {}
        return cfg.get(key)
    except Exception:
        return None


def config_set(payload: Dict[str, Any]) -> bool:
    """4.0 POST /config/：真写入我方配置中心（不是空返回假成功）。"""
    try:
        st = _state()
        cfg = st.setdefault("config", {})
        if isinstance(payload, dict) and "key" in payload:
            cfg[str(payload["key"])] = payload.get("value")
        elif isinstance(payload, dict):
            cfg.update({k: v for k, v in payload.items()
                        if k not in ("key", "value")})
        _save_state(st)
        return True
    except Exception:
        return False


def storage_path() -> Dict[str, Any]:
    """4.0 GET /config/storage_path/ 同款结构，路径指向本产品自有 data/。

    不复制 4.0 的安装目录绝对路径（零配置独立包红线 / release_check HARD）。
    """
    base = config.DATA_DIR
    names = {
        "background_music_dir": "背景音乐", "ref_audio_dir": "参考音频",
        "assets_dir": "画中画素材库", "metahuman_video_dir": "数字人视频",
        "clip_video_dir": "剪辑视频", "cover_image_dir": "封面图片",
        "temp_dir": "临时文件",
    }
    return {"path_config_file": str(base / "path.json"),
            "storage_dir": str(base),
            "raw": {"storage_dir": str(base)},
            "dirs": {k: str(base / v) for k, v in names.items()}}


def _template_item(tid: str, name: str, typ: str,
                    preview_url: str = "") -> Dict[str, Any]:
    rel = "\\template\\" + tid
    ext = "mp4" if typ == "video" else "png"
    return {
        "template_id": tid, "template_info": rel, "name": name, "type": typ,
        "preview_path": "", "preview_mime": f"{typ}/{ext}",
        "template_preview_url": preview_url, "templatePath": rel,
        "templateName": name,
    }


def _pack(items: list) -> Dict[str, Any]:
    """ADR-0093：分页按真实条数计算（历史写死 pages=1，模板 >10 套会漏）。"""
    n = len(items)
    page_size = 10
    pages = max(1, (n + page_size - 1) // page_size)
    return {"items": items, "total": n, "page": 1,
            "page_size": page_size, "pages": pages, "has_prev": False,
            "has_next": pages > 1, "template_mode": "pack", "market": "cn",
            "template_dir": "", "info_path": ""}


def clip_templates() -> Dict[str, Any]:
    """4.0 /video/clip_template/info/ 同款结构，items 来自我方自有模板真源。"""
    try:
        templates = _state().get("templates") or []
    except Exception:
        templates = []
    items = [_template_item("aiv.video." + str(t.get("id")),
                            str(t.get("name") or ""), "video",
                            str(t.get("previewUrl") or ""))
             for t in templates]
    return _pack(items)


def cover_templates() -> Dict[str, Any]:
    """4.0 /cover/template/info/ 同款结构，items 来自模板插件契约（ADR-0093）。

    历史按目录扫描 cover_templates/ 会把「旧外部人像样张 + 自有设计稿」
    一并暴露；改为只认插件目录里已注册且启用的封面排版预设。
    """
    from . import template_plugins
    items = [_template_item("aiv.image." + str(c.get("id", "")),
                            str(c.get("name") or ""), "image",
                            str(c.get("cardUrl") or c.get("url") or ""))
             for c in template_plugins.contract()["cover"]]
    return _pack(items)


def platforms() -> Dict[str, Any]:
    return {"market": "cn", "platforms": [dict(x) for x in PLATFORMS]}


def accounts() -> list:
    """4.0 实测 data: []（账号在发布时由浏览器登录态管理，不预置）。"""
    return []
