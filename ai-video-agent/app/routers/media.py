"""素材与配置中心（ADR-0005 · 全功能复刻参考软件 4.0）。

只读素材来自 app/static_media（由 scripts/import_reference_assets.py 从
\\上游参考实现 导入）；可写状态放 data/media_state/state.json，支持
AIV_DATA_DIR 隔离。8-stage 契约 / 调度器不受影响。
"""
from __future__ import annotations

import base64
import json
import os
import re
import threading
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel

from .. import config, db, identity
from ..services import avatar_quality, template_plugins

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
        "tts_clone_url": "", "tts_clone_key": "", "tts_clone_provider": "",
        "tts_started": True, "emotion": "中性", "speed": 1.0, "volume": 1.0,
        "language": "普通话", "gen_mode": "自动", "pause_in": 0.2, "pause_between": 0.5,
        "video_service": "免训练数字人视频服务", "video_started": True,
        "lipsync_url": "", "lipsync_key": "", "lipsync_provider": "",
        "video_trained_started": False, "gpu_batch": 2, "quality_repair": False,
        "clip_mode": "普通剪辑", "clip_quality": "中档",
        "watermark_enabled": False,
    },
    "watermark": {"enabled": False, "timestamp": True, "text": "",
                  "font_size": 24, "color": "#ffffff", "opacity": 0.6},
    "templates": SYSTEM_TEMPLATES,
    # 用户删掉的随包参考声音 id（补齐时跳过，避免「删了刷新又回来」）
    "voices": [], "voices_removed": [], "avatars": [],
}


def _load_state() -> Dict[str, Any]:
    with _STATE_LOCK:
        _state_dir().mkdir(parents=True, exist_ok=True)
        if not _state_file().exists():
            st = json.loads(json.dumps(DEFAULT_STATE, ensure_ascii=False))
            _ensure_system_voices(st)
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
        # 内置声音库始终可用（男女声各四档），老客户机升级后刷新即出现
        _ensure_system_voices(st)
        return st


def _save_state(st: Dict[str, Any]) -> None:
    with _STATE_LOCK:
        _state_dir().mkdir(parents=True, exist_ok=True)
        tmp = _state_dir() / f"state-{uuid.uuid4().hex}.tmp"
        tmp.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(_state_file())


# 效果优先：默认形象/音色优先命中的关键词。成片统一产出 1080×1920，
# 源素材分辨率直接决定成片清晰度（320×568 的低清源放大后明显发虚），
# 所以高清形象必须排到列表最前，成为界面默认选中项。
_MEDIA_PREF: Dict[str, tuple] = {
    "avatars": ("HD", "1080"),
}

# 内置声音库：不用复刻、不消耗样本，男女各四档。
# 客户拿自己的形象出片时，至少能选到性别与风格匹配的声音，而不是被迫用
# 别人的复刻音色。kind 里带「男声/女声」，前端下拉与表格直接可见。
#
# ``provider`` 标明这条音色属于哪家云渠道：scheduler 按它决定 tts 走谁、把
# 哪家的音色名传下去（MiniMax 账户欠费时，百炼音色是唯一能出声的通道）。
# 历史 state 里没有该字段的老条目一律按 minimax 处理（即下面 8 条内置
# MiniMax 音色），升级后不删不改，零回归。
SYSTEM_VOICES: List[Dict[str, Any]] = [
    {"id": "sys:male-qn-jingying", "name": "精英青年", "kind": "男声 · 声音库",
     "gender": "male", "desc": "沉稳有说服力，适合知识口播与商业讲解",
     "provider": "minimax", "provider_voice_id": "male-qn-jingying"},
    {"id": "sys:male-qn-qingse", "name": "清朗青年", "kind": "男声 · 声音库",
     "gender": "male", "desc": "清亮自然，适合日常分享与带货",
     "provider": "minimax", "provider_voice_id": "male-qn-qingse"},
    {"id": "sys:male-qn-badao", "name": "低音浑厚", "kind": "男声 · 声音库",
     "gender": "male", "desc": "气场强，适合观点表达与剧情旁白",
     "provider": "minimax", "provider_voice_id": "male-qn-badao"},
    {"id": "sys:presenter_male", "name": "男主持", "kind": "男声 · 声音库",
     "gender": "male", "desc": "播报感稳重，适合新闻、课程、企业宣传",
     "provider": "minimax", "provider_voice_id": "presenter_male"},
    {"id": "sys:female-shaonv", "name": "清甜少女", "kind": "女声 · 声音库",
     "gender": "female", "desc": "轻快亲和，适合种草、生活、美妆",
     "provider": "minimax", "provider_voice_id": "female-shaonv"},
    {"id": "sys:female-yujie", "name": "知性御姐", "kind": "女声 · 声音库",
     "gender": "female", "desc": "成熟有质感，适合知识讲解与品牌片",
     "provider": "minimax", "provider_voice_id": "female-yujie"},
    {"id": "sys:female-chengshu", "name": "温柔成熟", "kind": "女声 · 声音库",
     "gender": "female", "desc": "温暖稳重，适合情感、育儿、健康类",
     "provider": "minimax", "provider_voice_id": "female-chengshu"},
    {"id": "sys:presenter_female", "name": "女主持", "kind": "女声 · 声音库",
     "gender": "female", "desc": "清晰端正，适合课程、资讯与讲解",
     "provider": "minimax", "provider_voice_id": "presenter_female"},
    # 百炼 CosyVoice 系统音色：id 走同样的 sys: 约定但带渠道段，避免与上面
    # 8 条 MiniMax id 撞车；provider_model 是该音色真正所属的模型
    # （CosyVoice 音色不能拿去问 qwen-tts，反之亦然）。
    # 名称/描述用产品化称呼，不暴露渠道内部代号。
    {"id": "sys:dashscope:longanyang", "name": "清朗男声", "kind": "男声 · 百炼",
     "gender": "male", "desc": "明亮干净，适合知识口播与日常分享",
     "provider": "dashscope", "provider_voice_id": "longanyang",
     "provider_model": "cosyvoice-v3-flash"},
    {"id": "sys:dashscope:longanhuan_v3", "name": "元气女声", "kind": "女声 · 百炼",
     "gender": "female", "desc": "轻快有活力，适合种草、生活与日常分享",
     "provider": "dashscope", "provider_voice_id": "longanhuan_v3",
     "provider_model": "cosyvoice-v3-flash"},
]


# 试听样本：随包内置（app/static_media/voice_lib/<provider_voice_id>.mp3），
# 由 /media 静态托管，选中前就能听，避免盲选。没有随包样本的音色（新增的
# 百炼音色）留空 url，前端不显示试听，避免点开就是一个 404。
for _v in SYSTEM_VOICES:
    _lib = MEDIA_DIR / "voice_lib" / f"{_v['provider_voice_id']}.mp3"
    # 体积极小的「样本」是坏文件（曾经放过占位随机字节，浏览器放不出声），
    # 一律当作没有样本，交给下面的现场合成兜底。
    _ok = _lib.is_file() and _lib.stat().st_size > 8 * 1024
    _v["url"] = f"/media/voice_lib/{_lib.name}" if _ok else ""

VOICE_PREVIEW_TEXT = "你好，我是{name}。这段试听来自声音库，选我就能用这个声音念你的口播稿。"
_VOICE_PREVIEW_DIR = config.DATA_DIR / "voice_preview"


def _sys_voice(vid: str) -> Dict[str, Any]:
    for v in SYSTEM_VOICES:
        if v["id"] == vid:
            return v
    raise HTTPException(404, "音色不存在")


def _friendly_error(exc: Exception) -> str:
    msg = str(exc) or exc.__class__.__name__
    low = msg.lower()
    if "insufficient balance" in low or "余额" in msg:
        return "该音色所属渠道余额不足，请充值后重试"
    if "api key" in low or "未配置" in msg:
        return "未配置该音色所属渠道的密钥"
    return msg[:120]


def _synth_preview(v: Dict[str, Any], out: Path) -> None:
    """按音色所属渠道现场合成一句试听；MiniMax / 百炼各走自己的适配器。"""
    text = VOICE_PREVIEW_TEXT.format(name=v["name"])
    if v.get("provider") == "minimax":
        from adapters.cloud import minimax_tts
        minimax_tts.synthesize(text, {"params": {"tts_voice_id": v["provider_voice_id"]}},
                               str(out))
        return
    from adapters.cloud import _dashscope
    _dashscope.tts_synthesize(text, "", str(out), _dashscope.api_key(),
                              voice_override=v["provider_voice_id"],
                              model_override=v.get("provider_model") or "")


_AUDIO_MIME = {".mp3": "audio/mpeg", ".wav": "audio/wav", ".wave": "audio/wav",
               ".m4a": "audio/mp4", ".aac": "audio/aac", ".flac": "audio/flac",
               ".ogg": "audio/ogg"}


def _state_voice(vid: str) -> Optional[Dict[str, Any]]:
    """按 id 取 state 里的音色条目（随包参考声音/上传音色都在这里）。"""
    try:
        st = _load_state()
    except Exception:
        return None
    for v in (st.get("voices") or []):
        if isinstance(v, dict) and str(v.get("id") or "") == vid:
            return v
    return None


def _voice_file(url: str) -> Optional[Path]:
    """把音色条目的 url 还原成本机文件（静态直链 / 上传直链 / 绝对路径）。"""
    u = (url or "").strip()
    if not u:
        return None
    if u.startswith("/media-uploads/"):
        return identity.uploads_dir() / u[len("/media-uploads/"):]
    if u.startswith("/media/"):
        return MEDIA_DIR / u[len("/media/"):]
    if u.startswith(("http://", "https://")):
        return None
    p = Path(u).expanduser()
    return p if p.is_absolute() else None


@router.get("/voice-preview/{vid}")
def voice_preview(vid: str):
    """音色试听：随包样本 → 现场合成（缓存复用）→ 本机语音兜底。

    自建/上传音色（voice:xxx）没有系统音色定义，直接回它的样本地址，
    不让「上传了自己的声音却试听不了」发生。
    """
    try:
        v = _sys_voice(vid)
    except HTTPException:
        # 自建 / 上传 / 复刻音色：先看 state 里的 url（随包参考声音就在
        # static_media/voices，上传音色在 uploads/）；sample_path 存的是本机
        # 绝对路径（不是 URL），必须读出文件直接回给浏览器。
        sv = _state_voice(vid) or {}
        name = str(sv.get("name") or "")
        f = _voice_file(str(sv.get("url") or ""))
        if f and f.is_file() and f.stat().st_size > 512:
            return FileResponse(str(f), media_type=_AUDIO_MIME.get(
                f.suffix.lower(), "audio/mpeg"))
        conn = db.init()
        row = conn.execute("SELECT name, sample_path FROM voices WHERE id=?",
                           (vid,)).fetchone()
        name = name or ((row["name"] if row else "") or "该音色")
        sample = Path(str(row["sample_path"] or "")).expanduser() if row else None
        if sample and sample.is_file() and sample.stat().st_size > 512:
            return FileResponse(str(sample), media_type=_AUDIO_MIME.get(
                sample.suffix.lower(), "audio/mpeg"))
        # 样本被清理 / 从没上传过：用本机语音合成一句，保证「点试听有声音」
        _VOICE_PREVIEW_DIR.mkdir(parents=True, exist_ok=True)
        out = _VOICE_PREVIEW_DIR / f"{re.sub(r'[^A-Za-z0-9_-]', '_', vid)}.wav"
        if not out.is_file() or out.stat().st_size < 1024:
            try:
                from adapters.local import engines as _engines
                _engines.tts(text=VOICE_PREVIEW_TEXT.format(name=name), out_wav=str(out))
            except Exception:
                raise HTTPException(409, f"「{name}」暂不可试听，请重新上传一次声音样本")
        return FileResponse(str(out), media_type="audio/wav")
    lib = MEDIA_DIR / "voice_lib" / f"{v['provider_voice_id']}.mp3"
    if lib.is_file() and lib.stat().st_size > 8 * 1024:
        return FileResponse(str(lib), media_type="audio/mpeg")
    _VOICE_PREVIEW_DIR.mkdir(parents=True, exist_ok=True)
    out = _VOICE_PREVIEW_DIR / f"{re.sub(r'[^A-Za-z0-9_-]', '_', vid)}.wav"
    if not out.is_file() or out.stat().st_size < 1024:
        try:
            _synth_preview(v, out)
        except Exception as exc:
            # 云渠道不可用（未配 Key / 欠费 / 渠道报错）时用本机语音兜底：
            # 「点试听一定有声音」，代价只是听到的不是该音色本身，绝不弹英文报错。
            try:
                from adapters.local import engines as _engines
                _engines.tts(text=VOICE_PREVIEW_TEXT.format(name=v["name"]),
                             out_wav=str(out))
            except Exception:
                raise HTTPException(
                    409, f"「{v['name']}」试听暂不可用：{_friendly_error(exc)}") from exc
    return FileResponse(str(out), media_type="audio/wav")


def cloud_key_ready(provider: str) -> bool:
    """该云渠道是否已配好 Key（只查本地凭证，绝不发请求探余额）。

    音色排序只用「有没有 Key」判断渠道可用性：余额欠费在本地无从得知，
    宁可把判定口径说清楚，也不假装探测到了额度。
    """
    prov = str(provider or "").strip().lower()
    env_names = {"dashscope": ("AIV_LIPSYNC_KEY", "AIV_DASHSCOPE_KEY"),
                 "minimax": ("AIV_MINIMAX_KEY",)}.get(prov, ())
    for n in env_names:
        if os.environ.get(n, "").strip():
            return True
    try:
        from license import keyring
        return bool(str(keyring.get_api_key(prov) or "").strip())
    except Exception:
        return False


# 形象性别关键词：女声线索优先判定，避免「女主播的男助理」这类名字被
# 男关键词抢先命中；都命中不了就归 unknown（不拦生成，也不做默认假设）。
_AVATAR_FEMALE_KEYS = ("女", "姐", "妹", "女士", "女性", "小姐姐", "girl", "female")
_AVATAR_MALE_KEYS = ("成哥", "男", "先生", "小哥", "大叔", "商务男士", "帅哥", "boy", "male")


def _infer_avatar_gender(name: Any) -> str:
    """按形象名称推断性别；推不出返回 unknown。

    素材库原本没有性别字段，命名是唯一可靠线索；推断只用于补默认值，
    用户显式设置过的性别一律以用户为准（见 ``_ensure_avatar_gender``）。
    """
    text = str(name or "").lower()
    if any(k in text for k in _AVATAR_FEMALE_KEYS):
        return "female"
    if any(k in text for k in _AVATAR_MALE_KEYS):
        return "male"
    return "unknown"


def _ensure_avatar_gender(st: Dict[str, Any]) -> Dict[str, Any]:
    """给形象补 ``gender``（幂等），用户显式设置过的永不覆盖。

    老 state 里 5 个形象性别全是 None，导致「男脸配女声」在生成前无从拦截；
    这里按名称推断补齐。用户手改过的条目带 ``gender_source='user'``，名称再改
    也不动它——与 ``_ensure_system_voices`` 保留用户改名的做法一致。
    """
    rows = st.get("avatars")
    if not isinstance(rows, list):
        return st
    for a in rows:
        if not isinstance(a, dict):
            continue
        if str(a.get("gender_source") or "") == "user":
            continue
        a["gender"] = _infer_avatar_gender(a.get("name"))
        a["gender_source"] = "inferred"
    return st


def avatar_gender_map() -> List[Dict[str, str]]:
    """形象 id/名称/性别的只读快照（不播种、不落盘，供生成前性别校验）。

    生成前的校验要轻：这里直接读 state 文件、缺字段就按名称推断，避免
    为了拦一个性别冲突去触发整套素材播种。
    """
    try:
        st = _load_state()
    except Exception:
        return []
    out: List[Dict[str, str]] = []
    for a in (st.get("avatars") or []):
        if not isinstance(a, dict):
            continue
        gender = str(a.get("gender") or "")
        if str(a.get("gender_source") or "") != "user" or gender not in (
                "male", "female", "unknown"):
            gender = _infer_avatar_gender(a.get("name"))
        out.append({"id": str(a.get("id") or ""), "name": str(a.get("name") or ""),
                    "gender": gender})
    return out


def _avatar_gender(avatars: List[Dict[str, Any]]) -> str:
    """默认形象的性别：优先用形象自身的 gender，老数据按名称推断。"""
    if not avatars:
        return "unknown"
    first = avatars[0] if isinstance(avatars[0], dict) else {}
    gender = str(first.get("gender") or "")
    if gender in ("male", "female"):
        return gender
    return _infer_avatar_gender(first.get("name"))


def _ensure_system_voices(st: Dict[str, Any]) -> Dict[str, Any]:
    """把内置声音库补进 voices 并刷新其内置字段（幂等，系统音色不可删）。"""
    rows = [x for x in (st.get("voices") or []) if isinstance(x, dict)]
    by_id = {str(x.get("id") or ""): x for x in rows}
    add: List[Dict[str, Any]] = []
    for v in SYSTEM_VOICES:
        cur = by_id.get(v["id"])
        if cur is None:
            add.append(dict(v))
        else:
            # 名称/性别/试听地址/渠道以代码为准，用户改过的昵称不覆盖；
            # provider 必须刷新，老客户机的 8 条历史条目升级后才知道自己是
            # MiniMax 渠道（否则排序会把它们当成「无渠道」）。
            for k in ("kind", "gender", "desc", "url", "provider"):
                cur[k] = v[k]
    if add or not isinstance(st.get("voices"), list):
        st["voices"] = add + rows
    return st


def preferred_state(st: Dict[str, Any]) -> Dict[str, Any]:
    """把高清形象 / 与形象性别匹配、且渠道可用的声音库音色稳定重排到最前。

    前端默认取 avatars[0] / voices[0]；素材库顺序原本随 manifest 变动，
    默认值会落到低清源或别人的复刻音上（女形象配男声）。这里只排序：
    形象按 HD 优先，声音按「渠道已配 Key 优先 + 声音库优先 + 性别与形象一致
    优先」，用户显式选择的 id 不受影响。
    """
    for bucket, keys in _MEDIA_PREF.items():
        rows = [x for x in (st.get(bucket) or []) if isinstance(x, dict)]
        hit = [x for x in rows if any(k in str(x.get("name") or "") for k in keys)]
        rest = [x for x in rows if not any(k in str(x.get("name") or "") for k in keys)]
        if isinstance(st.get(bucket), list):
            st[bucket] = hit + rest

    avatars = [x for x in (st.get("avatars") or []) if isinstance(x, dict)]
    # 声音排序要用形象性别，先补齐（老 state 只有名称可用）。
    _ensure_avatar_gender(st)
    gender = _avatar_gender(avatars)
    rows = [x for x in (st.get("voices") or []) if isinstance(x, dict)]

    # 渠道可用性：只按「该渠道是否已配 Key」判断（不探余额）。
    # 百炼是云配音主渠道，Key 就绪时把它排到最前 —— MiniMax 账户欠费时
    # 默认音色也还能真的出声；百炼没配 Key 时保持历史上的 MiniMax 默认，
    # 本地终身版（没有任何云 Key）的音色顺序完全不变。
    ready = {p: cloud_key_ready(p) for p in ("minimax", "dashscope")}

    def rank(v: Dict[str, Any]) -> tuple:
        # 历史条目没有 provider 字段 → 按 MiniMax 处理（内置 8 条老音色）
        raw_prov = str(v.get("provider") or "").strip()
        prov = raw_prov or "minimax"
        in_lib = bool(raw_prov) or "声音库" in str(v.get("kind") or "")
        same = str(v.get("gender") or "") == gender
        return (0 if ready.get(prov, False) else 1,
                0 if (prov == "dashscope" and ready["dashscope"]) else 1,
                0 if in_lib else 1, 0 if same else 1)

    if isinstance(st.get("voices"), list):
        st["voices"] = sorted(rows, key=rank)
    return st


def _seed_entities(st: Dict[str, Any], catalog: List[Dict[str, Any]]) -> Dict[str, Any]:
    """用真实素材补齐音色/数字人，之后保留用户编辑（改名/删除不复活）。"""
    rows = [x for x in (st.get("voices") or []) if isinstance(x, dict)]
    have = {str(x.get("id") or "") for x in rows}
    # 随包参考声音（static_media/voices、voice_samples）必须**始终补齐**：
    # _ensure_system_voices 会先写入内置声音库（sys:*），若这里仍按「列表为空
    # 才播种」判定，新装客户机就永远看不到这批本地参考声音 —— 12-18 的
    # 「参考的声音都没了」正是这个回归。用户点删除的条目记在 voices_removed，
    # 不再补回（否则删了刷新就复活）。
    gone = {str(x) for x in (st.get("voices_removed") or []) if x}
    add = [
        {"id": "voice:" + it["id"], "name": it["name"], "source": "本地声音",
         "kind": "默认音色", "url": it["url"], "file": it["file"]}
        for it in catalog
        if it["group"] in ("voices", "voice_samples")
        and ("voice:" + it["id"]) not in have
        and ("voice:" + it["id"]) not in gone
    ]
    if add or not isinstance(st.get("voices"), list):
        st["voices"] = rows + add
    if not st["avatars"]:
        covers = [it for it in catalog if it["group"] == "avatars" and it["ext"] in ("png", "jpg")]
        videos = [it for it in catalog if it["group"] == "avatars" and it["ext"] == "mp4"]
        # 封面与影像按同名目录配对（此前按下标配对，manifest 顺序一变就错位，
        # 出现「选了 A 出的是 B 的脸」）；高清形象排第一并保留全部条目。
        by_name = {str(v.get("name") or ""): v for v in videos}
        covers.sort(key=lambda it: 0 if ("HD" in str(it.get("name") or "")) else 1)
        st["avatars"] = [
            {"id": "avatar:" + it["id"], "name": it["name"].replace("2026_05_07_", "形象 "),
             "kind": "免训练数字人", "cover": it["url"],
             "video": (by_name.get(str(it.get("name") or "")) or {}).get("url", ""),
             "file": it["file"]}
            for it in covers
        ][:8]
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
    return current_state()


def current_state() -> Dict[str, Any]:
    """当前用户素材库的权威读取口：首次访问即播种真实素材，并按效果优先排序。

    移动端「一键生成」不经过素材页，若这里不做播种，新用户拿到的形象/音色
    列表是空的 → 显式选中的形象被判为「不存在」，默认值也回落不到高清形象。
    """
    st = preferred_state(_seed_entities(_load_state(), _catalog()))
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


def _sync_minimax_key(cfg: Dict[str, Any]) -> None:
    """把配置页填写的 MiniMax Key 幂等同步进加密 keystore（api_key.minimax）。

    空值按「保留原凭证」处理，不清空已存配置；同步失败不阻断保存。
    """
    key = str(cfg.get("minimax_key") or "").strip()
    if not key:
        return
    try:
        from license import keyring
        if keyring.get_api_key("minimax") != key:
            keyring.save_api_key("minimax", key)
    except Exception as e:
        print("[BYOK] minimax keystore sync failed: %s: %s" % (type(e).__name__, e),
              file=__import__("sys").stderr)


def _sync_services(cfg: Dict[str, Any]) -> None:
    """把配置页填写的声音复刻 / 真唇形外部服务并入加密槽位。

    连接器（tts_clone / self_lipsync）回读顺序为环境变量优先、槽位兜底；
    这里只做幂等同步，空值按「保留原凭证」处理，不清空已存配置。
    """
    try:
        from license import keyring
        keyring.save_service(
            keyring.SVC_CLONE_TTS,
            base_url=cfg.get("tts_clone_url"),
            key=cfg.get("tts_clone_key"),
            provider=cfg.get("tts_clone_provider"))
        keyring.save_service(
            keyring.SVC_LIPSYNC,
            base_url=cfg.get("lipsync_url"),
            key=cfg.get("lipsync_key"),
            provider=cfg.get("lipsync_provider"))
    except Exception as e:
        print("[SVC] service keystore sync failed: %s: %s" % (type(e).__name__, e),
              file=__import__("sys").stderr)


@router.post("/state")
def post_state(body: StateIn):
    st = body.state
    if not isinstance(st.get("config"), dict):
        raise HTTPException(400, "config 缺失")
    _save_state(st)
    _sync_llm_key(st.get("config") or {})
    _sync_minimax_key(st.get("config") or {})
    _sync_services(st.get("config") or {})
    return {"ok": True, "saved": True}


class NamedIn(BaseModel):
    name: str
    extra: Optional[Dict[str, Any]] = None
    # 形象导入时可选显式指定性别（male/female/unknown）；其它实体忽略该字段。
    gender: Optional[str] = None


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
    # 随包参考声音每次读取都会补齐，删除必须留痕，否则刷新就复活。
    if vid.startswith("voice:"):
        gone = [x for x in (st.get("voices_removed") or []) if x]
        if vid not in gone:
            gone.append(vid)
        st["voices_removed"] = gone
    _save_state(st)
    return {"ok": True, "voices": st["voices"]}


@router.post("/avatars")
def add_avatar(body: NamedIn):
    st = _load_state()
    # ADR-0064：导入弹层的「形象类型」此前被丢弃，一律落库为「训练数字人」。
    #   按用户选择落库；未传时保持 4.0 原默认值，行为不变。
    from adapters.local import video_fx
    extra = body.extra or {}
    video = extra.get("video", "")
    source = video_fx.resolve_media(video, data_dir=identity.data_dir()) or ""
    quality = avatar_quality.inspect_video(source)
    # 性别：导入时允许显式指定（前端表单选择），未指定则按名称推断；
    # 显式指定的打 gender_source='user'，之后的名称推断不会覆盖它。
    explicit = str(body.gender or extra.get("gender") or "").strip().lower()
    if explicit in ("male", "female", "unknown"):
        gender, gender_source = explicit, "user"
    else:
        gender, gender_source = _infer_avatar_gender(body.name), "inferred"
    st["avatars"].append({"id": f"avatar-u-{len(st['avatars'])}", "name": body.name,
                          "kind": extra.get("kind") or "训练数字人",
                          "cover": extra.get("cover", ""),
                          "video": video, "quality": quality,
                          "gender": gender, "gender_source": gender_source})
    _save_state(st)
    return {"ok": True, "avatars": st["avatars"]}


class AvatarGenderIn(BaseModel):
    gender: str


@router.post("/avatars/{aid}/gender")
def set_avatar_gender(aid: str, body: AvatarGenderIn):
    """显式设置形象性别（形象库「编辑」里改）。

    与名称推断的优先级：用户显式设置 > 名称推断。形象性别决定「音色能不能
    配这张脸」，必须可改，否则「成哥坐姿」这类名字永远只能当男性。
    """
    gender = str(body.gender or "").strip().lower()
    if gender not in ("male", "female", "unknown"):
        raise HTTPException(400, "gender 只能是 male / female / unknown")
    st = _ensure_avatar_gender(_load_state())
    hit = next((a for a in (st.get("avatars") or [])
                if isinstance(a, dict) and str(a.get("id")) == aid), None)
    if hit is None:
        raise HTTPException(404, "形象不存在")
    hit["gender"] = gender
    hit["gender_source"] = "user"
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
    ext = Path(body.name).suffix.lower().lstrip(".")
    # 只放行成片动态组成素材（视频/音频/图片/字幕/字体）；可执行、脚本、
    # 未知二进制一律拦截，避免把死的模型/程序文件当成素材上传。
    if ext not in UPLOAD_GROUP_RULES:
        raise HTTPException(400, "不支持的文件类型：仅支持视频 / 音频 / 图片 / 字幕 / 字体素材")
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
