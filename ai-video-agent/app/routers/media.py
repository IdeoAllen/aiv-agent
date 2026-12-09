"""素材与配置中心（ADR-0005 · 全功能复刻参考软件 4.0）。

只读素材来自 app/static_media（由 scripts/import_reference_assets.py 从
\\上游参考实现 导入）；可写状态放 data/media_state/state.json，支持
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

from .. import config, identity
from ..services import template_plugins

router = APIRouter(prefix="/api/media", tags=["media"])

MEDIA_DIR = config.APP_DIR / "static_media"
# ADR-0117：单机零配置态下列函数 == 原全局常量（零回归）；
# 服务器多用户态一律按当前请求 uid 指向 data/users/<uid>/ 分片目录。
def _state_dir():
    return identity.state_file().parent


def _state_file():
    return identity.state_file()


def _uploads_root():
    return identity.uploads_dir()


def _upload_dir():
    return identity.uploads_dir() / "assets"
SAFE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
# 页面冷启动会并发发两次 GET /api/media/state；状态文件读写必须串行，
# 且临时文件名必须唯一，否则两个线程互相覆盖 .tmp 导致 replace 抛 FileNotFoundError → 500。
_STATE_LOCK = threading.RLock()

# ADR-0115 统一登记层：4.0 scripts/import_reference_assets.py::PLAN 的
# 「扩展名 → 分组」规范在运行期的投影版。
#
# 4.0 是按**上传目标目录**（/files/upload/?key=assets|bgm|covers|subtitles|voices）
# 分组的，PLAN 只是各目录允许的文件类型（同一扩展名可跨多个目录）。本产品
# /api/media/import 有 group 形参却被忽略，所有上传文件一律落 UPLOADS_DIR/assets/、
# 一律登记 group="uploads"，导致音色/字体/字幕「看得见、用不上」。
#
# 这里按「该扩展名在本产品里真正被消费的组」做确定性归位：**只在
# catalog() 构造 groups 时投影同一 item 引用**，不改 items[].group、不复制文件、
# 不新增字段、不新增表。catalog.items 与 groups["uploads"] 原样保留，
# 因为 AssetsPage.all / own / bgmList、Step4Clip.pips / bgms 都硬依赖
# group==='uploads'（见 02_统一登记层只读取证报告.md §2.4）。
#
# 两条必须如实说明的取舍：
#  - bgm 刻意不投影：Step4Clip.bgms = [...m.of('bgm'), ...own(uploads 音频)]，
#    上传音频本就经 own 进 BGM 下拉，再投影会重复出现（回归）。
#  - pip 投影安全：Step4Clip.pips 用 url seen 去重。
# 新增类型只在此加一行映射，消费代码零改动。
UPLOAD_GROUP_RULES: Dict[str, tuple] = {
    "ttf": ("fonts",), "otf": ("fonts",), "ttc": ("fonts",),
    "srt": ("subtitles",), "ass": ("subtitles",),
    "mp3": ("voices", "voice_samples"),
    "wav": ("voices", "voice_samples"),
    "m4a": ("voices", "voice_samples"),
    "aac": ("voices", "voice_samples"),
    "flac": ("voices", "voice_samples"),
    "ogg": ("voices", "voice_samples"),
    "png": ("pip", "covers", "avatars", "icons"),
    "jpg": ("pip", "covers", "avatars", "icons"),
    "jpeg": ("pip", "covers", "avatars", "icons"),
    "webp": ("pip", "covers", "icons"),
    "gif": ("pip",), "bmp": ("pip",),
    "ico": ("icons",), "svg": ("icons",),
    "mp4": ("pip",), "mov": ("pip",), "mkv": ("pip",), "avi": ("pip",),
    "webm": ("pip",), "flv": ("pip",), "wmv": ("pip",), "m4v": ("pip",),
}


def _clean(name: str) -> str:
    return SAFE.sub("_", (name or "").strip()) or "asset"


def _project_upload_groups(groups: Dict[str, List[Dict[str, Any]]],
                           items: List[Dict[str, Any]]) -> None:
    """把上传项按扩展名规范投影到目标 groups（同一 dict 引用，按 url 去重）。

    内置项始终排在上传项之前（投影只 append），因此 flow.ts 取
    m.of('fonts')[0] 作默认字体、_seed_entities 取 items 作默认值都不变。
    """
    seen: Dict[str, set] = {
        g: {it.get("url") for it in lst} for g, lst in groups.items()}
    for it in items:
        if it.get("group") != "uploads":
            continue
        for g in UPLOAD_GROUP_RULES.get(str(it.get("ext") or "").lower(), ()):
            bucket_seen = seen.setdefault(g, set())
            u = it.get("url")
            if u in bucket_seen:
                continue
            groups.setdefault(g, []).append(it)
            bucket_seen.add(u)


def _merged(groups: Dict[str, List[Dict[str, Any]]], *names: str):
    """按组名合并便利数组并按 url 去重（音频同时挂 voices/voice_samples）。"""
    out, seen = [], set()
    for n in names:
        for it in groups.get(n, []):
            u = it.get("url")
            if u in seen:
                continue
            seen.add(u)
            out.append(it)
    return out


def _read_manifest() -> Dict[str, Any]:
    p = MEDIA_DIR / "manifest.json"
    if not p.exists():
        return {"items": [], "groups": []}
    return json.loads(p.read_text(encoding="utf-8"))


def _scan_uploads() -> List[Dict[str, Any]]:
    _upload_dir().mkdir(parents=True, exist_ok=True)
    out = []
    for p in sorted(_upload_dir().rglob("*")):
        if not p.is_file() or p.name == ".keep":
            continue
        rel = p.relative_to(_uploads_root()).as_posix()
        out.append({
            "id": "upload:" + rel,
            "group": "uploads", "name": p.stem, "file": p.name,
            "ext": p.suffix.lower().lstrip("."), "size": p.stat().st_size,
            "url": "/media-uploads/" + rel,
            "orientation": "portrait" if any(k in p.stem for k in ("竖", "portrait")) else "landscape",
            "editable": True, "rel": rel,
        })
    return out


def _sys_templates() -> List[Dict[str, Any]]:
    """ADR-0093：剪辑模板改由「插件目录」提供，代码不再写死 range(1,8)。

    插件真源：app/static_media/templates/clip/<id>/plugin.json
    增删一个目录即增减一套模板；发现层在目录缺失时回落到历史 7 套，
    保证零配置包 / 三包缺文件不白屏。此处只做「取用」，不做定义。
    """
    return template_plugins.clip_state_templates()


# 模块级常量保留（DEFAULT_STATE / _load_state 引用），来源改为插件。
SYSTEM_TEMPLATES = _sys_templates()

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
        _state_dir().mkdir(parents=True, exist_ok=True)
        if not _state_file().exists():
            st = json.loads(json.dumps(DEFAULT_STATE, ensure_ascii=False))
            _save_state(st)
            return st
        try:
            st = json.loads(_state_file().read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            st = json.loads(json.dumps(DEFAULT_STATE, ensure_ascii=False))
        # 补齐新增键
        for k, v in DEFAULT_STATE.items():
            st.setdefault(k, json.loads(json.dumps(v, ensure_ascii=False)))
        if isinstance(st.get("config"), dict):
            for k, v in DEFAULT_STATE["config"].items():
                st["config"].setdefault(k, v)
        # ADR-0093: 内置模板由插件目录持有，每次读取都重新发现 —— 增删插件
        # 目录后前端刷新页面即生效，不必重启服务。用户通过「保存模板」
        # 新建的自定义模板（preset=False）原样保留，不被插件覆盖。
        builtins = _sys_templates()
        customs = [t for t in (st.get("templates") or [])
                   if isinstance(t, dict) and not t.get("preset")]
        st["templates"] = json.loads(json.dumps(builtins, ensure_ascii=False)) + customs
        return st


def _save_state(st: Dict[str, Any]) -> None:
    with _STATE_LOCK:
        _state_dir().mkdir(parents=True, exist_ok=True)
        tmp = _state_dir() / f"state-{uuid.uuid4().hex}.tmp"
        tmp.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(_state_file())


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
    """ADR-0093：封面模板不再是 manifest 里的固定 4 条，改由插件目录生成。

    manifest 中旧的 cover_templates 条目在此统一剔除，避免「两套真源」
    （历史 4 张外部导入人像样张）继续出现在 catalog / groups 里。
    """
    raw = _read_manifest().get("items", []) + _scan_uploads()
    items = [it for it in raw if it.get("group") != "cover_templates"]
    items = items + template_plugins.cover_assets()
    return items


@router.get("/catalog")
def catalog():
    items = _catalog()
    groups: Dict[str, List[Dict[str, Any]]] = {}
    for it in items:
        groups.setdefault(it["group"], []).append(it)
    # ADR-0115 统一登记层：上传项按 4.0 PLAN 扩展名规范归位到目标 groups。
    # items 与 groups["uploads"] 原样保留，所有既有 filter 零回归。
    _project_upload_groups(groups, items)
    covers = groups.get("cover_templates", [])
    return {"count": len(items), "groups": groups, "items": items,
            "fonts": groups.get("fonts", []),
            "cover_templates": covers,
            "voices": _merged(groups, "voices", "voice_samples"),
            "bgm": groups.get("bgm", []),
            "pip": groups.get("pip", []),
            "subtitles": groups.get("subtitles", []),
            "icons": groups.get("icons", []),
            # 契约随 catalog 一次下发，前端零新增请求、天然回落
            "templates": template_plugins.contract()}


@router.get("/templates")
def template_contract():
    """ADR-0093：模板插件契约（供运维自检 / 外部集成）。"""
    return template_plugins.contract()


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
    ex = body.extra or {}
    # ADR-0115：source/kind 此前被硬编码成「MiniMax 复刻/复刻音色」，
    # 前端 VoicesPage 上传本地声音时明明传了 source='本地声音'，却被覆盖，
    # 结果新音色被错误分到「云端复刻音色」tab（localVoices filter 失效）。
    # 改为按前端传入落库；extra 缺省时保留原默认值，老调用零回归。
    st["voices"].append({"id": f"voice-u-{len(st['voices'])}", "name": body.name,
                         "source": ex.get("source") or "MiniMax 复刻",
                         "kind": ex.get("kind") or "复刻音色",
                         "url": ex.get("url", ""),
                         "voice_id": ex.get("voice_id", ""),
                         "sample": ex.get("sample", "")})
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
    # ADR-0064：导入弹层的「形象类型」此前被丢弃，一律落库为「训练数字人」。
    #   按用户选择落库；未传时保持 4.0 原默认值，行为不变。
    st["avatars"].append({"id": f"avatar-u-{len(st['avatars'])}", "name": body.name,
                          "kind": (body.extra or {}).get("kind") or "训练数字人",
                          "cover": (body.extra or {}).get("cover", ""),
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
    _upload_dir().mkdir(parents=True, exist_ok=True)
    name = _clean(body.name)
    target = _upload_dir() / name
    i = 1
    while target.exists():
        target = _upload_dir() / f"{Path(name).stem}_{i}{Path(name).suffix}"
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
    src = (_uploads_root() / body.rel).resolve()
    if _uploads_root().resolve() not in src.parents or not src.exists():
        raise HTTPException(400, "只能重命名用户导入的素材")
    new_name = _clean(body.name) + src.suffix
    dst = src.parent / new_name
    if dst.exists():
        raise HTTPException(400, "同名素材已存在")
    src.rename(dst)
    return {"ok": True, "file": new_name}


@router.delete("/asset")
def delete_asset(rel: str = Query(...)):
    src = (_uploads_root() / rel).resolve()
    if _uploads_root().resolve() not in src.parents or not src.exists():
        raise HTTPException(400, "只能删除用户导入的素材")
    src.unlink()
    return {"ok": True}


@router.get("/subtitle")
def read_subtitle(file: str = Query(...)):
    # ADR-0115：字幕文件也纳入统一登记层——此前只读内置 subtitles/，
    # 用户上传的 .srt 登记进 catalog 后却读不到。按 _clean 后的纯文件名
    # 在内置目录与 uploads/assets/ 中查找，限定字幕后缀，杜绝路径穿越。
    name = _clean(Path(str(file or "").replace("\\", "/")).name)
    if Path(name).suffix.lower() not in (".srt", ".ass"):
        raise HTTPException(400, "仅支持 srt / ass 字幕文件")
    p = MEDIA_DIR / "subtitles" / name
    if not p.is_file():
        p = _upload_dir() / name
    if not p.is_file():
        raise HTTPException(404, "字幕文件不存在")
    return {"file": p.name, "text": p.read_text(encoding="utf-8", errors="ignore")}
