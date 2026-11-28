"""素材与配置中心（ADR-0005 · 全功能复刻参考软件 4.0）。

只读素材来自 app/static_media（由 scripts/import_reference_assets.py 从
C:\\上游参考实现 导入）；可写状态放 data/media_state/state.json，支持
AIV_DATA_DIR 隔离。8-stage 契约 / 调度器不受影响。
"""
from __future__ import annotations

import base64
import json
import re
import threading
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from .. import config

router = APIRouter(prefix="/api/media", tags=["media"])

MEDIA_DIR = config.APP_DIR / "static_media"
STATE_DIR = config.DATA_DIR / "media_state"
STATE_FILE = STATE_DIR / "state.json"
UPLOAD_DIR = config.UPLOADS_DIR / "assets"
SAFE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
# 页面冷启动会并发发两次 GET /api/media/state；状态文件读写必须串行，
# 且临时文件名必须唯一，否则两个线程互相覆盖 .tmp 导致 replace 抛 FileNotFoundError → 500。
_STATE_LOCK = threading.RLock()


def _clean(name: str) -> str:
    return SAFE.sub("_", (name or "").strip()) or "asset"


def _read_manifest() -> Dict[str, Any]:
    p = MEDIA_DIR / "manifest.json"
    if not p.exists():
        return {"items": [], "groups": []}
    return json.loads(p.read_text(encoding="utf-8"))


def _scan_uploads() -> List[Dict[str, Any]]:
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    out = []
    for p in sorted(UPLOAD_DIR.rglob("*")):
        if not p.is_file() or p.name == ".keep":
            continue
        rel = p.relative_to(config.UPLOADS_DIR).as_posix()
        out.append({
            "id": "upload:" + rel,
            "group": "uploads", "name": p.stem, "file": p.name,
            "ext": p.suffix.lower().lstrip("."), "size": p.stat().st_size,
            "url": "/media-uploads/" + rel,
            "orientation": "portrait" if any(k in p.stem for k in ("竖", "portrait")) else "landscape",
            "editable": True, "rel": rel,
        })
    return out


SYSTEM_TEMPLATES = [
    {"id": f"sys-{i}", "name": f"剪辑模板{i}", "preset": True,
     "anim": "渐入弹出" if i % 2 else "强烈弹跳", "quality": "中档",
     "subtitle": True, "title": True, "pip": i >= 3, "bgm": i >= 2}
    for i in range(1, 8)
]

DEFAULT_STATE: Dict[str, Any] = {
    "guide_done": False,
    "config": {
        "copy_service": "系统自带", "aliyun_app_id": "", "aliyun_app_key": "",
        "aliyun_workspace": "", "aliyun_host": "", "elevenlabs_key": "",
        "title_service": "系统自带",
        "audio_model": "MiniMax", "minimax_key": "", "local_algo": "本地声音算法 V2",
        "tts_started": True, "emotion": "中性", "speed": 1.0, "volume": 1.0,
        "language": "普通话", "gen_mode": "自动", "pause_in": 0.2, "pause_between": 0.5,
        "video_service": "免训练数字人视频服务", "video_started": True,
        "video_trained_started": False, "gpu_batch": 2, "quality_repair": False,
        "clip_mode": "普通剪辑", "clip_quality": "中档",
        "watermark_enabled": False,
    },
    "watermark": {"enabled": False, "timestamp": True, "text": "",
                  "font_size": 24, "color": "#ffffff", "opacity": 0.6},
    "templates": SYSTEM_TEMPLATES,
    "voices": [], "avatars": [],
}


def _load_state() -> Dict[str, Any]:
    with _STATE_LOCK:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        if not STATE_FILE.exists():
            st = json.loads(json.dumps(DEFAULT_STATE, ensure_ascii=False))
            _save_state(st)
            return st
        try:
            st = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            st = json.loads(json.dumps(DEFAULT_STATE, ensure_ascii=False))
        # 补齐新增键
        for k, v in DEFAULT_STATE.items():
            st.setdefault(k, json.loads(json.dumps(v, ensure_ascii=False)))
        if isinstance(st.get("config"), dict):
            for k, v in DEFAULT_STATE["config"].items():
                st["config"].setdefault(k, v)
        return st


def _save_state(st: Dict[str, Any]) -> None:
    with _STATE_LOCK:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = STATE_DIR / f"state-{uuid.uuid4().hex}.tmp"
        tmp.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(STATE_FILE)


def _seed_entities(st: Dict[str, Any], catalog: List[Dict[str, Any]]) -> Dict[str, Any]:
    """首次用真实素材填充音色/数字人，之后保留用户编辑。"""
    if not st["voices"]:
        st["voices"] = [
            {"id": "voice:" + it["id"], "name": it["name"], "source": "本地声音",
             "kind": "默认音色", "url": it["url"], "file": it["file"]}
            for it in catalog if it["group"] in ("voices", "voice_samples")
        ]
    if not st["avatars"]:
        covers = [it for it in catalog if it["group"] == "avatars" and it["ext"] in ("png", "jpg")]
        videos = [it for it in catalog if it["group"] == "avatars" and it["ext"] == "mp4"]
        st["avatars"] = [
            {"id": "avatar:" + it["id"], "name": it["name"].replace("2026_05_07_", "形象 "),
             "kind": "免训练数字人", "cover": covers[i % len(covers)]["url"] if covers else "",
             "video": videos[i % len(videos)]["url"] if videos else "", "file": it["file"]}
            for i, it in enumerate(covers)
        ][:4]
    return st


def _catalog() -> List[Dict[str, Any]]:
    return _read_manifest().get("items", []) + _scan_uploads()


@router.get("/catalog")
def catalog():
    items = _catalog()
    groups: Dict[str, List[Dict[str, Any]]] = {}
    for it in items:
        groups.setdefault(it["group"], []).append(it)
    return {"count": len(items), "groups": groups, "items": items,
            "fonts": [it for it in items if it["group"] == "fonts"],
            "cover_templates": [it for it in items if it["group"] == "cover_templates"],
            "voices": [it for it in items if it["group"] in ("voices", "voice_samples")],
            "bgm": [it for it in items if it["group"] == "bgm"],
            "pip": [it for it in items if it["group"] == "pip"],
            "subtitles": [it for it in items if it["group"] == "subtitles"],
            "icons": [it for it in items if it["group"] == "icons"]}


@router.get("/state")
def get_state():
    st = _seed_entities(_load_state(), _catalog())
    _save_state(st)
    return st


class StateIn(BaseModel):
    state: Dict[str, Any]


def _sync_llm_key(cfg: Dict[str, Any]) -> None:
    """ADR-0034：把配置页填写的云 Key 接通到改写链路。

    4.0 配置页的 aliyun_app_key 对应百炼 OpenAI 兼容 API Key（sk- 开头）。
    后端 resolve_llm() 只认本机加密 keystore，故此处做一次幂等同步：
    界面零改动、不新增任何控件，仅让已存在的输入框真正生效。
    """
    key = str(cfg.get("aliyun_app_key") or "").strip()
    if not key:
        return
    try:
        from license import keyring
        if keyring.get_api_key("dashscope") != key:
            keyring.save_api_key("dashscope", key)
    except Exception as e:
        # Do not block config save, but never fail silently again.
        print("[BYOK] keystore sync failed: %s: %s" % (type(e).__name__, e),
              file=__import__("sys").stderr)


@router.post("/state")
def post_state(body: StateIn):
    st = body.state
    if not isinstance(st.get("config"), dict):
        raise HTTPException(400, "config 缺失")
    _save_state(st)
    _sync_llm_key(st.get("config") or {})
    return {"ok": True, "saved": True}


class NamedIn(BaseModel):
    name: str
    extra: Optional[Dict[str, Any]] = None


@router.post("/templates")
def add_template(body: NamedIn):
    st = _load_state()
    st["templates"].append({"id": f"custom-{len(st['templates'])}-{abs(hash(body.name)) % 9999}",
                            "name": body.name, "preset": False,
                            **(body.extra or {})})
    _save_state(st)
    return {"ok": True, "templates": st["templates"]}


@router.delete("/templates/{tid}")
def del_template(tid: str):
    st = _load_state()
    t = next((x for x in st["templates"] if x["id"] == tid), None)
    if t and t.get("preset"):
        raise HTTPException(400, "系统模板不能删除")
    st["templates"] = [x for x in st["templates"] if x["id"] != tid]
    _save_state(st)
    return {"ok": True, "templates": st["templates"]}


@router.post("/voices")
def add_voice(body: NamedIn):
    st = _load_state()
    st["voices"].append({"id": f"voice-u-{len(st['voices'])}", "name": body.name,
                         "source": "MiniMax 复刻", "kind": "复刻音色",
                         "url": (body.extra or {}).get("url", ""),
                         "voice_id": (body.extra or {}).get("voice_id", ""),
                         "sample": (body.extra or {}).get("sample", "")})
    _save_state(st)
    return {"ok": True, "voices": st["voices"]}


@router.delete("/voices/{vid}")
def del_voice(vid: str):
    st = _load_state()
    st["voices"] = [x for x in st["voices"] if x["id"] != vid]
    _save_state(st)
    return {"ok": True, "voices": st["voices"]}


@router.post("/avatars")
def add_avatar(body: NamedIn):
    st = _load_state()
    st["avatars"].append({"id": f"avatar-u-{len(st['avatars'])}", "name": body.name,
                          "kind": "训练数字人", "cover": (body.extra or {}).get("cover", ""),
                          "video": (body.extra or {}).get("video", "")})
    _save_state(st)
    return {"ok": True, "avatars": st["avatars"]}


@router.delete("/avatars/{aid}")
def del_avatar(aid: str):
    st = _load_state()
    st["avatars"] = [x for x in st["avatars"] if x["id"] != aid]
    _save_state(st)
    return {"ok": True, "avatars": st["avatars"]}


class ImportIn(BaseModel):
    name: str
    data_b64: str
    group: str = "uploads"


@router.post("/import")
def import_asset(body: ImportIn):
    try:
        raw = base64.b64decode(body.data_b64)
    except Exception:
        raise HTTPException(400, "文件解码失败")
    if len(raw) > 60 * 1024 * 1024:
        raise HTTPException(400, "单个文件不能超过 60MB")
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    name = _clean(body.name)
    target = UPLOAD_DIR / name
    i = 1
    while target.exists():
        target = UPLOAD_DIR / f"{Path(name).stem}_{i}{Path(name).suffix}"
        i += 1
    target.write_bytes(raw)
    return {"ok": True, "item": {
        "id": "upload:assets/" + target.name, "group": "uploads",
        "name": target.stem, "file": target.name,
        "ext": target.suffix.lower().lstrip("."), "size": len(raw),
        "url": "/media-uploads/assets/" + target.name, "editable": True,
        "rel": "assets/" + target.name}}


class RenameIn(BaseModel):
    rel: str
    name: str


@router.post("/rename")
def rename_asset(body: RenameIn):
    src = (config.UPLOADS_DIR / body.rel).resolve()
    if config.UPLOADS_DIR.resolve() not in src.parents or not src.exists():
        raise HTTPException(400, "只能重命名用户导入的素材")
    new_name = _clean(body.name) + src.suffix
    dst = src.parent / new_name
    if dst.exists():
        raise HTTPException(400, "同名素材已存在")
    src.rename(dst)
    return {"ok": True, "file": new_name}


@router.delete("/asset")
def delete_asset(rel: str = Query(...)):
    src = (config.UPLOADS_DIR / rel).resolve()
    if config.UPLOADS_DIR.resolve() not in src.parents or not src.exists():
        raise HTTPException(400, "只能删除用户导入的素材")
    src.unlink()
    return {"ok": True}


@router.get("/subtitle")
def read_subtitle(file: str = Query(...)):
    p = MEDIA_DIR / "subtitles" / _clean(file)
    if not p.exists():
        raise HTTPException(404, "字幕文件不存在")
    return {"file": p.name, "text": p.read_text(encoding="utf-8", errors="ignore")}
