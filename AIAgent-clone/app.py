"""
AI 短视频获客智能体 —— 本地版
链路：对标链接 → 提取文案 → 改写原创 → 标题话题 → TTS配音+字幕 → 数字人底片 → 字幕剪辑 → 封面 → 发布
运行：python app.py   （需先启动 Ollama）
"""
import os, sys, json, time, re, shutil, subprocess, uuid, threading, hashlib
from pathlib import Path
from urllib.parse import quote

os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")

import httpx
import edge_tts
from fastapi import FastAPI, UploadFile, File, Form, HTTPException, Request
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse

BASE = Path(__file__).parent
USER_DATA = BASE / "user_data"
USER_DATA.mkdir(exist_ok=True)
STATIC = BASE / "static"
CONFIG = json.loads((BASE / "config.json").read_text("utf-8"))


def _resolve_bin(cfg_key: str, fallback: str) -> str:
    """零配置二进制定位：优先随包自带的 bin/<name>，缺失时回退 PATH 同名命令。

    绝不写死客户机器上的绝对路径；包内相对路径一律基于 BASE（本文件所在目录）解析。
    """
    v = (CONFIG.get(cfg_key) or "").strip() or fallback
    p = Path(v)
    if not p.is_absolute():
        p = BASE / p
    return str(p) if p.exists() else fallback


FFMPEG = _resolve_bin("ffmpeg", "ffmpeg")
FFPROBE = _resolve_bin("ffprobe", "ffprobe")
NODE_SCRIPT = CONFIG.get("douyin_download_script", "")
WHISPER_MODEL = CONFIG.get("whisper_model", "small")

# ---------------------------------------------------------------- 素材库目录（字体/形象/背景音乐/音色 全部读库）
ASSET_DIR = BASE / "assets"
FONT_DIR = ASSET_DIR / "fonts"
AVATAR_LIB = ASSET_DIR / "avatars"
BGM_LIB = ASSET_DIR / "bgm"
VOICE_DIR = ASSET_DIR / "voices"
LIB_TRASH = ASSET_DIR / "_trash"
VOICE_DB = ASSET_DIR / "voices.json"
FONT_META = FONT_DIR / ".meta.json"
LIB_DIRS = {"font": FONT_DIR, "avatar": AVATAR_LIB, "bgm": BGM_LIB, "voice": VOICE_DIR}
for _d in (ASSET_DIR, FONT_DIR, AVATAR_LIB, BGM_LIB, VOICE_DIR):
    _d.mkdir(parents=True, exist_ok=True)

WHISPER = None

app = FastAPI(title="AI短视频获客智能体")

DEFAULT_STATE = {
    "project_id": "", "created_at": "", "source_video": "", "source_meta": {}, "raw_text": "", "copy": "",
    "rewritten": "", "title": "", "short_title": "", "tags": [],
    "voice": "zh-CN-YunyangNeural",
    "audio": "", "srt": "", "words": "", "audio_duration": 0, "srt_max_chars": 14,
    "avatar_image": "", "avatar_video": "", "avatar_loop": "智能循环", "avatar_source": "",
    "lipsync_video": "", "lipsync_fps": 25, "lipsync_at": "",
    "bgm": "", "bgm_volume": 30,
    "final_video": "", "final_duration": 0,
    "cover": "", "cover_frame": "", "cover_params": {}, "edit_params": {},
    "publish": {}, "publish_records": [], "logs": [], "dirty": {}
}

# ---------------------------------------------------------------- 项目（多项目数据闭环）
CURRENT_FILE = USER_DATA / ".current"


def cur_pid() -> str:
    try:
        if CURRENT_FILE.exists():
            return CURRENT_FILE.read_text("utf-8").strip()
    except Exception:
        pass
    return ""


def set_pid(pid: str):
    CURRENT_FILE.write_text(pid, "utf-8")


def project_file(pid: str) -> Path:
    return USER_DATA / pid / "project.json"


def migrate():
    """旧版本状态文件在 user_data/project.json，迁移到 projects 目录 + 指针"""
    legacy = USER_DATA / "project.json"
    if not CURRENT_FILE.exists() and legacy.exists():
        try:
            d = json.loads(legacy.read_text("utf-8"))
            pid = d.get("project_id") or time.strftime("%Y%m%d_%H%M%S")
            pf = project_file(pid)
            pf.parent.mkdir(exist_ok=True)
            if not pf.exists():
                pf.write_text(json.dumps(d, ensure_ascii=False, indent=2), "utf-8")
            set_pid(pid)
            shutil.move(str(legacy), str(USER_DATA / "_legacy_project.json"))
        except Exception:
            pass


migrate()


def state() -> dict:
    pid = cur_pid()
    d = dict(DEFAULT_STATE)
    if pid:
        pf = project_file(pid)
        if pf.exists():
            try:
                d.update(json.loads(pf.read_text("utf-8")))
            except Exception:
                pass
    d["cwd"] = str(USER_DATA / d["project_id"]) if d.get("project_id") else ""
    return d


def save_state(s: dict):
    s.pop("cwd", None)
    pid = s.get("project_id")
    if not pid:
        pid = time.strftime("%Y%m%d_%H%M%S")
        s["project_id"] = pid
        s.setdefault("created_at", time.strftime("%Y-%m-%d %H:%M:%S"))
    d = USER_DATA / pid
    d.mkdir(exist_ok=True)
    project_file(pid).write_text(json.dumps(s, ensure_ascii=False, indent=2), "utf-8")
    if cur_pid() != pid:
        set_pid(pid)


def log(s: dict, msg: str):
    s["logs"].append(f"[{time.strftime('%H:%M:%S')}] {msg}")
    s["logs"] = s["logs"][-120:]


def workdir(s: dict) -> Path:
    if not s["project_id"]:
        s["project_id"] = time.strftime("%Y%m%d_%H%M%S")
        s.setdefault("created_at", time.strftime("%Y-%m-%d %H:%M:%S"))
    d = USER_DATA / s["project_id"]
    d.mkdir(exist_ok=True)
    return d


# ---------------------------------------------------------------- 探测缓存（性能）
_PROBE_CACHE = {}
_SIZE_CACHE = {}


def _cache_key(p) -> tuple:
    try:
        st = os.stat(p)
        return (str(p), st.st_mtime_ns, st.st_size)
    except Exception:
        return (str(p), 0, 0)


def _probe_duration(p) -> float:
    if not p:
        return 0.0
    k = _cache_key(p)
    if k in _PROBE_CACHE:
        return _PROBE_CACHE[k]
    try:
        r = subprocess.run([FFPROBE, "-v", "error", "-show_entries", "format=duration",
                            "-of", "default=nw=1:nk=1", str(p)],
                           capture_output=True, text=True, timeout=20)
        v = float(r.stdout.strip() or 0)
    except Exception:
        v = 0.0
    if k[1]:
        _PROBE_CACHE[k] = v
    return v


def _probe_size(p):
    k = _cache_key(p)
    if k in _SIZE_CACHE:
        return _SIZE_CACHE[k]
    try:
        r = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "v:0",
                            "-show_entries", "stream=width,height", "-of", "csv=p=0", str(p)],
                           capture_output=True, text=True, timeout=20)
        w, h = r.stdout.strip().split(",")[:2]
        v = (int(w), int(h))
    except Exception:
        v = (0, 0)
    if k[1]:
        _SIZE_CACHE[k] = v
    return v


# ---------------------------------------------------------------- 素材库（增删查）
FONT_EXT = (".ttf", ".otf", ".ttc")
AUDIO_EXT = (".mp3", ".wav", ".m4a", ".aac", ".flac")
VIDEO_EXT = (".mp4", ".mov", ".mkv", ".webm")
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".webp")
_kind_ext = {"font": FONT_EXT, "avatar": VIDEO_EXT, "bgm": AUDIO_EXT, "voice": AUDIO_EXT}

VOICE_CATALOG = [
    ("zh-CN-YunyangNeural", "云扬 · 男声 播报", "沉稳播报，适合专业口播"),
    ("zh-CN-YunxiNeural", "云希 · 男声 青年", "年轻有活力，适合干货分享"),
    ("zh-CN-YunjianNeural", "云健 · 男声 浑厚", "低沉稳重，适合老板人设"),
    ("zh-CN-YunxiaNeural", "云夏 · 男声 少年", "轻快清爽，适合轻内容"),
    ("zh-CN-XiaoxiaoNeural", "晓晓 · 女声 温柔", "亲和自然，适合讲解"),
    ("zh-CN-XiaoyiNeural", "晓伊 · 女声 甜", "甜美活泼，适合种草"),
    ("zh-CN-liaoning-XiaobeiNeural", "晓北 · 女声 东北", "东北口音，接地气"),
    ("zh-CN-shaanxi-XiaoniNeural", "晓妮 · 女声 陕西", "陕西口音，亲切"),
]


def _seed_voices():
    return [{"id": "v" + str(i + 1), "name": label, "engine": "edge", "voice": vid,
             "rate": "+0%", "pitch": "+0Hz", "desc": desc, "builtin": True}
            for i, (vid, label, desc) in enumerate(VOICE_CATALOG)]


def list_voices():
    try:
        if VOICE_DB.exists():
            d = json.loads(VOICE_DB.read_text("utf-8"))
            if isinstance(d, list) and d:
                return d
    except Exception:
        pass
    d = _seed_voices()
    VOICE_DB.write_text(json.dumps(d, ensure_ascii=False, indent=2), "utf-8")
    return d


def save_voices(lst):
    VOICE_DB.write_text(json.dumps(lst, ensure_ascii=False, indent=2), "utf-8")


def voice_by_key(key: str) -> dict:
    lib = list_voices()
    key = (key or "").strip()
    for v in lib:
        if v["id"] == key:
            return v
    for v in lib:  # 兼容旧项目：以前存的是引擎音色名
        if v.get("voice") == key:
            return v
    return lib[0]


def _font_family(path: Path) -> str:
    """从字体文件读内部 family 名（ASS 与浏览器 @font-face 都用它）"""
    cache = {}
    if FONT_META.exists():
        try:
            cache = json.loads(FONT_META.read_text("utf-8"))
        except Exception:
            cache = {}
    k = f"{path.name}|{path.stat().st_size}|{int(path.stat().st_mtime)}"
    if k in cache:
        return cache[k]
    cands = _font_name_candidates(path)
    # 族名不一定被 libass 认，实测哪一档能真正把字形渲出来
    good = ""
    for c in cands:
        if _font_render_ok(path, c):
            good = c
            break
    fam = good or (cands[0] if cands else path.stem)
    cache[k] = fam
    FONT_META.write_text(json.dumps(cache, ensure_ascii=False, indent=2), "utf-8")
    return fam


def _font_name_candidates(path: Path):
    out = []
    try:
        from fontTools.ttLib import TTFont
        tt = TTFont(str(path), fontNumber=0, lazy=True)
        en, other = {}, {}
        for rec in tt["name"].names:
            if rec.nameID not in (1, 4, 6, 16):
                continue
            try:
                s = rec.toUnicode().strip()
            except Exception:
                continue
            if not s:
                continue
            d = en if (rec.platformID == 3 and rec.langID == 1033) else other
            d.setdefault(rec.nameID, s)
        for d in (en, other):
            for nid in (1, 16, 4, 6):
                if d.get(nid) and d[nid] not in out:
                    out.append(d[nid])
    except Exception:
        pass
    if path.stem not in out:
        out.append(path.stem)
    return out


def _font_render_ok(path: Path, family: str) -> bool:
    """渲一张小图，与「不存在的字体」比对：不同才算这个族名真的生效"""
    if not str(family or "").strip() or any(ch in family for ch in ',"'):
        return False
    tmp = USER_DATA / "_fontprobe"
    tmp.mkdir(exist_ok=True)
    tag = hashlib.md5(f"{path.name}|{family}".encode()).hexdigest()[:10]
    ass = tmp / f"p{tag}.ass"
    ass.write_text("[Script Info]\nScriptType: v4.00+\nPlayResX: 400\nPlayResY: 160\nWrapStyle: 2\n\n"
                   "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
                   "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, "
                   "Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, "
                   "MarginV, Encoding\n"
                   f"Style: S,{family},44,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,"
                   "100,100,0,0,1,0,0,5,10,10,10,1\n\n[Events]\nFormat: Layer, Start, End, Style, "
                   "Name, MarginL, MarginR, MarginV, Effect, Text\n"
                   "Dialogue: 0,0:00:00.00,0:00:01.00,S,,0,0,0,,{\\pos(200,80)}永A8g\n", "utf-8")
    img = tmp / f"p{tag}.png"
    try:
        subprocess.run([FFMPEG, "-y", "-hide_banner", "-f", "lavfi", "-i", "color=c=black:s=400x160:d=1",
                        "-vf", f"ass=filename='{_ff_path(ass)}':fontsdir='{_ff_path(FONT_DIR)}'",
                        "-frames:v", "1", str(img)], capture_output=True, timeout=25)
    except Exception:
        return False
    ok = False
    if img.exists():
        ok = hashlib.md5(img.read_bytes()).hexdigest() != _miss_hash()
    for p in (ass, img):
        p.unlink(missing_ok=True)
    return ok


def _miss_hash() -> str:
    """兜底字体渲染结果的指纹（用于判断字体是否真的加载成功）"""
    if getattr(_miss_hash, "_v", ""):
        return _miss_hash._v
    tmp = USER_DATA / "_fontprobe"
    tmp.mkdir(exist_ok=True)
    ass = tmp / "_miss.ass"
    ass.write_text("[Script Info]\nScriptType: v4.00+\nPlayResX: 400\nPlayResY: 160\nWrapStyle: 2\n\n"
                   "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
                   "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, "
                   "Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, "
                   "MarginV, Encoding\n"
                   "Style: S,NoSuchFontZZZ,44,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,"
                   "100,100,0,0,1,0,0,5,10,10,10,1\n\n[Events]\nFormat: Layer, Start, End, Style, "
                   "Name, MarginL, MarginR, MarginV, Effect, Text\n"
                   "Dialogue: 0,0:00:00.00,0:00:01.00,S,,0,0,0,,{\\pos(200,80)}永A8g\n", "utf-8")
    img = tmp / "_miss.png"
    subprocess.run([FFMPEG, "-y", "-hide_banner", "-f", "lavfi", "-i", "color=c=black:s=400x160:d=1",
                    "-vf", f"ass=filename='{_ff_path(ass)}':fontsdir='{_ff_path(FONT_DIR)}'",
                    "-frames:v", "1", str(img)], capture_output=True, timeout=25)
    _miss_hash._v = hashlib.md5(img.read_bytes()).hexdigest() if img.exists() else ""
    return _miss_hash._v


def list_fonts():
    out = []
    for f in sorted(FONT_DIR.iterdir()):
        if f.suffix.lower() in FONT_EXT and f.is_file():
            fam = _font_family(f)
            alias = fam
            if re.search(r"ShuHei|数黑", fam, re.I):
                alias = "数黑体"
            elif re.search(r"PuHuiTi|普惠", fam, re.I):
                alias = "普惠体"
            out.append({"name": f.stem, "alias": alias, "family": fam, "path": str(f),
                        "url": file_url(f), "kind": "font", "ext": f.suffix.lower().lstrip(".")})
    # 数黑体作为默认首选，放进第一项
    out.sort(key=lambda x: (0 if re.search(r"ShuHei|数黑", x["family"], re.I) else 1, x["name"]))
    return out


def font_by_key(key: str):
    """key 可以是 family 名、文件名，也兼容旧版的「数黑体/普惠体」"""
    lib = list_fonts()
    if not lib:
        return None
    legacy = {"数黑体": "Alimama", "普惠体": "PuHuiTi"}
    key = (key or "").strip()
    for f in lib:
        if key and (f["family"] == key or f["name"] == key):
            return f
    if key in legacy:
        for f in lib:
            if legacy[key].lower() in f["family"].lower():
                return f
    return lib[0]


def list_bgm():
    return [{"name": f.stem, "path": str(f), "url": file_url(f), "kind": "bgm",
             "duration": round(_probe_duration(str(f)), 1), "size_mb": round(f.stat().st_size / 1048576, 1)}
            for f in sorted(BGM_LIB.iterdir()) if f.suffix.lower() in AUDIO_EXT]


def list_avatars():
    out = []
    for f in sorted(AVATAR_LIB.iterdir()):
        if f.suffix.lower() in VIDEO_EXT:
            out.append({"name": f.stem, "path": str(f), "url": file_url(f), "kind": "avatar",
                        "type": "video", "duration": round(_probe_duration(str(f)), 1),
                        "size_mb": round(f.stat().st_size / 1048576, 1)})
    for f in sorted(AVATAR_LIB.iterdir()):
        if f.suffix.lower() in IMAGE_EXT:
            out.append({"name": f.stem, "path": str(f), "url": file_url(f), "kind": "avatar",
                        "type": "image", "duration": 0, "size_mb": round(f.stat().st_size / 1048576, 1)})
    return out


def list_ref_voices():
    return [{"name": f.stem, "path": str(f), "url": file_url(f), "kind": "voiceref",
             "duration": round(_probe_duration(str(f)), 1)}
            for f in sorted(VOICE_DIR.iterdir()) if f.suffix.lower() in AUDIO_EXT]


def lib_add(kind: str, filename: str, data: bytes) -> dict:
    d = LIB_DIRS.get(kind)
    if not d:
        raise HTTPException(400, "不支持的素材类型")
    ext = Path(filename or "").suffix.lower()
    if ext not in _kind_ext[kind]:
        raise HTTPException(400, f"格式不支持：{ext or '未知'}，仅支持 {'/'.join(_kind_ext[kind])}")
    stem = re.sub(r"[^\w\u4e00-\u9fa5\-]+", "_", Path(filename).stem)[:40] or "asset"
    p = d / (stem + ext)
    i = 2
    while p.exists():
        p = d / f"{stem}_{i}{ext}"
        i += 1
    p.write_bytes(data)
    if kind == "font":
        FONT_META.unlink(missing_ok=True)
        return {"path": str(p), "name": p.stem, "family": _font_family(p)}
    return {"path": str(p), "name": p.stem}


def lib_delete(kind: str, path: str):
    d = LIB_DIRS.get(kind)
    if not d:
        raise HTTPException(400, "不支持的素材类型")
    p = Path(path)
    if not p.exists() or p.resolve().parent != d.resolve():
        raise HTTPException(400, "只能删除素材库内的文件")
    t = LIB_TRASH / kind
    t.mkdir(parents=True, exist_ok=True)
    dst = t / (time.strftime("%H%M%S_") + p.name)
    shutil.move(str(p), str(dst))
    if kind == "font":
        FONT_META.unlink(missing_ok=True)
    return {"ok": True, "moved": str(dst)}


# ---------------------------------------------------------------- LLM（零配置：内置引擎为默认，外部模型为可选增强）
def local_llm(prompt: str, system: str = "") -> str:
    """随包内置的零依赖文案引擎 —— 产品默认路径。

    不连 Ollama、不需要任何模型权重、不联网、不读本机安装，保证「客户下载即用」。
    按 prompt 意图分派：发布信息 JSON / 封面短标题 / 文案整理 / 原创改写。
    调用点统一以「\\n\\n<文案>」或「原文案：\\n<文案>」结尾，输入文案即最后一段。
    """
    parts = re.split(r"\n\s*\n", prompt.strip())
    body = parts[-1].strip()
    body = re.sub(r"^(原文案|文案|原文)\s*[:：]\s*", "", body).strip()
    if not body:
        body = prompt.strip()
    sents = [x.strip() for x in re.split(r"[。！？!?；;\n]+", body) if x.strip()] or [body]
    hook = sents[0]

    def clip(t: str, hi: int) -> str:
        t = re.sub(r"[\s，,、；;：:「」『』\"'（）()【】\[\]]+", "", t)
        return t[:hi]

    # ① 发布信息（llm_json 会从返回文本里抓 {...}），字段与前端约定一致
    if "返回JSON" in prompt or "只输出JSON" in prompt:
        kw = ""
        m = re.search(r"[A-Za-z][A-Za-z0-9]{1,}", body)
        if m:
            kw = m.group(0)
        else:
            m = re.search(r"[\u4e00-\u9fff]{2,4}(?:赚钱|变现|方法|工具|技巧|案例|干货)", body)
            if m:
                kw = m.group(0)
        return json.dumps({
            "title": clip(hook, 20) or "这条片子值得一看",
            "short_title": clip(hook, 16) or "值得一看",
            "tags": ["#" + (kw[:8] if kw else "干货分享"), "#AI工具", "#短视频运营"],
        }, ensure_ascii=False)

    # ② 封面主标题（12-20 字，避免截断在连词/助词上）
    if "封面主标题" in prompt:
        t = clip(hook, 20)
        t = re.sub(r"(?:且|而|但|并|或|和|与|把|被|很|非常|特别|还|就|都|也|的|地|得)$", "", t)
        return t or "这条片子值得一看"

    # ③ 正文：去口水词、分句
    cleaned = []
    for x in sents:
        x = re.sub(r"\s+", "", x)
        x = re.sub(r"^(嗯|啊|那个|然后|就是说|对吧|是吧|其实吧)[，,、\s]*", "", x)
        if x:
            cleaned.append(x)
    if not cleaned:
        cleaned = [clip(body, 200)]
    out = "。".join(cleaned).strip("。")

    # 原创改写：做表达层替换，产出新文案而非原文照搬
    if "改写" in prompt or "原创" in prompt:
        swap = [
            ("普通的人", "很多人没意识到"), ("也能", "照样能"), ("靠", "用"),
            ("狂赚", "做到"), ("这不是", "别以为这是"), ("更关键的是", "最值得留意的是"),
            ("都能够照搬", "可以直接复用"), ("真实干出来的", "实打实跑出来的"),
            ("方法", "打法"), ("事情", "结果"), ("其实", "说白了"), ("就是", "等于"),
        ]
        for a, b in swap:
            out = out.replace(a, b)
    return out + "。"


def llm(prompt: str, system: str = "", temperature: float = 0.7) -> str:
    """默认走内置零依赖引擎；仅当用户在配置里显式填了 ollama_url 才用外部模型。

    外部模型属于可选增强：连不上/超时时自动回退内置引擎，主流程永不中断、永不 500。
    """
    url = (CONFIG.get("ollama_url") or "").strip()
    if not url:
        return local_llm(prompt, system)
    url = url.rstrip("/") + "/api/chat"
    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})
    try:
        r = httpx.post(url, json={"model": CONFIG.get("ollama_model") or "qwen2.5:7b",
                                  "messages": messages, "stream": False,
                                  "options": {"temperature": temperature}}, timeout=60)
        r.raise_for_status()
        return r.json()["message"]["content"].strip()
    except (httpx.HTTPError, OSError, KeyError, ValueError):
        return local_llm(prompt, system)


def llm_json(prompt: str, system: str = "") -> dict:
    text = llm(prompt, system)
    m = re.search(r"\{[\s\S]*\}", text)
    if not m:
        raise ValueError("LLM 未返回 JSON：" + text[:200])
    return json.loads(m.group(0))


# ---------------------------------------------------------------- 任务系统（异步 + 进度）
JOBS = {}


def _job_update(jid, **kw):
    if jid in JOBS:
        JOBS[jid].update(**kw)
        JOBS[jid]["elapsed"] = round(time.time() - JOBS[jid]["t0"], 1)


def start_job(kind: str, fn):
    jid = uuid.uuid4().hex[:12]
    JOBS[jid] = {"id": jid, "kind": kind, "status": "running", "progress": 0,
                 "msg": "准备中…", "result": None, "error": None, "t0": time.time(), "elapsed": 0}
    def cb(p, msg=None):
        _job_update(jid, progress=round(min(99, max(0, p)), 1), **({"msg": msg} if msg else {}))
    def runner():
        try:
            res = fn(cb)
            _job_update(jid, status="done", progress=100, msg="完成", result=res)
        except HTTPException as e:
            _job_update(jid, status="error", error=str(e.detail), msg="失败")
        except Exception as e:
            _job_update(jid, status="error", error=f"{type(e).__name__}: {e}", msg="失败")
    threading.Thread(target=runner, daemon=True).start()
    return jid


@app.get("/api/job")
async def api_job(id: str):
    j = JOBS.get(id)
    if not j:
        raise HTTPException(404, "任务不存在或已过期")
    return j


def _run_ffmpeg(args, total_sec=0, cb=None, timeout=3600):
    """执行 ffmpeg 并按输出进度回调百分比"""
    p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         text=True, encoding="utf-8", errors="replace")
    err = []
    def reader():
        for line in p.stderr:
            err.append(line)
            if len(err) > 400:
                del err[:200]
    threading.Thread(target=reader, daemon=True).start()
    t0 = time.time()
    for line in p.stdout:
        if total_sec and cb and line.startswith("out_time_us="):
            try:
                us = int(line.split("=")[1].strip())
                cb(min(98.0, us / 1e6 / total_sec * 100), "正在合成画面与音轨…")
            except Exception:
                pass
        if time.time() - t0 > timeout:
            p.kill()
            raise HTTPException(504, "合成超时")
    p.wait()
    if p.returncode != 0:
        tail = "".join(err)[-800:]
        raise HTTPException(500, "合成失败：" + tail)
    return True


# ---------------------------------------------------------------- 文案提取
def download_douyin(link: str, out_dir: Path) -> dict:
    """调用本机已装的抖音下载 skill 脚本（Node）；抖音端偶发限流，失败自动重试一次"""
    last = {}
    for attempt in range(2):
        cmd = ["node", NODE_SCRIPT, "--out-dir", str(out_dir), link]
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=300,
                           encoding="utf-8", errors="replace")
        try:
            data = json.loads(p.stdout)
        except Exception:
            data = {"ok": False, "error": f"解析输出异常：{(p.stderr or p.stdout)[-300:]}"}
        if data.get("ok") and data.get("savedPath"):
            return data
        last = data
        if attempt == 0:
            time.sleep(2.5)
    raise HTTPException(500, "抖音解析失败（已重试）：" + str(last.get("error") or last.get("warnings") or "未知原因")
                        + "。可稍后重试，或直接上传本地视频。")


def transcribe(audio_path: Path) -> str:
    global WHISPER
    if WHISPER is None:
        from faster_whisper import WhisperModel
        WHISPER = WhisperModel(WHISPER_MODEL, device="cpu", compute_type="int8")
    segments, _ = WHISPER.transcribe(str(audio_path), language="zh", vad_filter=True)
    return "".join(seg.text for seg in segments)


def _do_extract(link: str, cb):
    s = state()
    d = workdir(s)
    src_video = d / "source_video.mp4"
    meta = {}
    if link.strip():
        cb(6, "解析对标视频链接…")
        meta = download_douyin(link.strip(), d)
        shutil.move(meta["savedPath"], src_video)
    elif s.get("source_video") and Path(s["source_video"]).exists():
        src_video = Path(s["source_video"])
    else:
        raise HTTPException(400, "请提供对标视频链接，或先上传本地视频")
    cb(26, "分离音轨…")
    audio = d / "source_audio.mp3"
    subprocess.run([FFMPEG, "-y", "-i", str(src_video), "-vn", "-ac", "1", "-ar", "16000",
                    "-b:a", "48k", str(audio)], capture_output=True, timeout=600)
    cb(40, "本地语音识别中（首次加载模型约 20 秒）…")
    try:
        raw = transcribe(audio)
    except Exception as e:
        raise HTTPException(500, f"语音识别失败: {e}")
    cb(76, "整理成可口播文案…")
    copy = llm(f"以下是一条爆款短视频的口播转写，请整理成条理清晰、可直接口播的文案，保留钩子与结构，输出正文：\n\n{raw}",
               system="你是短视频爆款文案整理专家。", temperature=0.4)
    s = state()
    s["source_video"] = str(src_video)
    s["raw_text"] = raw
    s["copy"] = copy
    s["source_meta"] = {k: meta.get(k) for k in ("title", "author", "durationText", "awemeId") if meta.get(k)}
    log(s, f"文案提取完成（{meta.get('title', '本地视频')}）")
    save_state(s)
    return {"raw_text": raw, "copy": copy, "meta": s["source_meta"]}


@app.post("/api/extract")
async def api_extract(link: str = Form(""), async_job: bool = Form(True)):
    if async_job:
        return {"job": start_job("extract", lambda cb: _do_extract(link, cb))}
    return _do_extract(link, lambda p, m=None: None)


@app.post("/api/upload_source")
async def api_upload_source(file: UploadFile = File(...)):
    s = state()
    d = workdir(s)
    p = d / "source_video.mp4"
    p.write_bytes(await file.read())
    s["source_video"] = str(p)
    log(s, f"已上传本地视频：{file.filename}")
    save_state(s)
    return {"ok": True, "path": str(p), "name": file.filename}


# ---------------------------------------------------------------- 改写 / 标题
def _do_rewrite(persona, product, video_type, persona_type, language, copy, cb):
    s = state()
    if copy.strip():
        s["copy"] = copy.strip()
        save_state(s)
    if not s["copy"]:
        raise HTTPException(400, "请先执行步骤1提取文案")
    cb(15, "分析原文钩子与结构…")
    prompt = f"""请把下面这条短视频文案改写成一条全新的原创文案，要求：
1. 保留原片的钩子结构、节奏和卖点顺序；
2. 表达、案例、用词全部换成新的，避免同质化违规；
3. 视频类型：{video_type}；人设类型：{persona_type}；改写语言：{language}；
4. 保持口播风格，长度接近原文。
{('账号人设补充：' + persona) if persona else ''}
{('推广主体/产品：' + product) if product else ''}
只输出改写后的文案正文，不要解释。

原文案：
{s['copy']}"""
    out = llm(prompt, system="你是资深短视频编导，擅长把对标文案改成安全又抓人的原创口播稿。")
    s = state()
    s["rewritten"] = out
    log(s, f"原创文案改写完成（{len(out)} 字）")
    save_state(s)
    cb(98, "保存中…")
    return {"rewritten": out, "length": len(out)}


@app.post("/api/rewrite")
async def api_rewrite(persona: str = Form(""), product: str = Form(""),
                      video_type: str = Form("带货口播"), persona_type: str = Form("命理人设"),
                      language: str = Form("中文（简体）"), copy: str = Form(""),
                      async_job: bool = Form(True)):
    fn = lambda cb: _do_rewrite(persona, product, video_type, persona_type, language, copy, cb)
    if async_job:
        return {"job": start_job("rewrite", fn)}
    return fn(lambda p, m=None: None)


@app.post("/api/title")
async def api_title(mode: str = Form("generate")):
    s = state()
    text = s["rewritten"] or s["copy"]
    if not text:
        raise HTTPException(400, "请先完成文案")
    data = llm_json(f"""根据这条短视频文案，生成抖音发布信息。返回JSON：
{{"title": "不满20字的爆款标题", "short_title": "6-16字视频号短标题", "tags": ["#话题1", "#话题2", "#话题3"]}}
标题要求：有钩子、留悬念、不夸大违规。话题要求：覆盖垂类+流量词，最多3个。

文案：
{text}""", system="你是抖音运营专家。只输出JSON。")
    s = state()
    s["title"] = data.get("title", "")
    s["short_title"] = data.get("short_title", "")
    s["tags"] = data.get("tags", [])
    log(s, "标题和话题生成完成")
    save_state(s)
    return {"title": s["title"], "short_title": s["short_title"], "tags": s["tags"]}


# ---------------------------------------------------------------- 自动保存（数据闭环）
SAVE_FIELDS = {"copy", "rewritten", "title", "short_title", "tags", "voice",
               "edit_params", "cover_params", "avatar_loop", "bgm_volume", "link_pasted",
               "srt_max_chars", "publish"}


@app.post("/api/save")
async def api_save(req: Request):
    try:
        body = await req.json()
    except Exception:
        raise HTTPException(400, "请求体必须是 JSON")
    if not isinstance(body, dict):
        raise HTTPException(400, "请求体必须是 JSON 对象")
    s = state()
    changed = []
    for k, v in body.items():
        if k in SAVE_FIELDS:
            s[k] = v
            changed.append(k)
    if changed:
        s["dirty"] = {"fields": changed, "at": time.strftime("%H:%M:%S")}
        save_state(s)
    return {"ok": True, "saved": changed, "at": time.strftime("%H:%M:%S")}


# ---------------------------------------------------------------- 字幕
PUNCT = "，。！？、；：,.!?;:"


def ts_srt(t: float) -> str:
    h, m = int(t // 3600), int(t % 3600 // 60)
    sec, ms = int(t % 60), int(round((t % 1) * 1000)) % 1000
    return f"{h:02d}:{m:02d}:{sec:02d},{ms:03d}"


def ts_ass(t: float) -> str:
    h, m = int(t // 3600), int(t % 3600 // 60)
    sec, cs = int(t % 60), int(round((t % 1) * 100)) % 100
    return f"{h:d}:{m:02d}:{sec:02d}.{cs:02d}"


def cues_from_words(words, max_chars=14):
    cues, cur = [], []
    for w in words:
        cur.append(w)
        txt = "".join(x["text"] for x in cur)
        dur = cur[-1]["t1"] - cur[0]["t0"]
        if len(txt) >= max_chars or (txt and txt[-1] in PUNCT) or dur >= 5.0:
            cues.append({"start": round(cur[0]["t0"], 2), "end": round(cur[-1]["t1"], 2), "text": txt})
            cur = []
    if cur:
        txt = "".join(x["text"] for x in cur)
        cues.append({"start": round(cur[0]["t0"], 2), "end": round(cur[-1]["t1"], 2), "text": txt})
    # 收尾：单个 cue 太短就并入上一条
    fixed = []
    for c in cues:
        if fixed and c["end"] - c["start"] < 0.35:
            fixed[-1]["end"] = c["end"]
            fixed[-1]["text"] += c["text"]
        else:
            fixed.append(c)
    return fixed


def write_srt(cues, path: Path):
    path.write_text("\n".join(f"{i+1}\n{ts_srt(c['start'])} --> {ts_srt(c['end'])}\n{c['text']}\n"
                              for i, c in enumerate(cues)), "utf-8")


def read_srt(path: Path):
    if not path or not Path(path).exists():
        return []
    raw = Path(path).read_text("utf-8", errors="replace")
    cues = []
    for blk in re.split(r"\n\s*\n", raw.strip()):
        lines = [l for l in blk.splitlines() if l.strip()]
        if len(lines) < 2:
            continue
        m = re.search(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)", blk)
        if not m:
            continue
        g = [int(x) for x in m.groups()]
        a = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000
        b = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000
        text = "".join(lines[2:]) if len(lines) > 2 else ""
        cues.append({"start": round(a, 2), "end": round(b, 2), "text": text})
    return cues


async def _tts(text: str, voice: str, mp3: Path, words_path: Path, rate="+0%", pitch="+0Hz"):
    comm = edge_tts.Communicate(text, voice, rate=rate, pitch=pitch, boundary="WordBoundary")
    words = []
    with open(mp3, "wb") as f:
        async for chunk in comm.stream():
            if chunk["type"] == "audio":
                f.write(chunk["data"])
            elif chunk["type"] == "WordBoundary":
                off, dur = chunk["offset"] / 1e7, chunk["duration"] / 1e7
                words.append({"t0": round(off, 3), "t1": round(off + dur, 3), "text": chunk["text"]})
    words_path.write_text(json.dumps(words, ensure_ascii=False), "utf-8")
    return words


def _do_tts(text, voice_key, cb):
    s = state()
    d = workdir(s)
    t = (text or "").strip() or s["rewritten"] or s["copy"]
    if not t:
        raise HTTPException(400, "没有可用的文案")
    v = voice_by_key(voice_key)
    mp3, wp, srt = d / "audio.mp3", d / "words.json", d / "subtitles.srt"
    cb(10, f"合成配音（{len(t)} 字 / {v['name']}）…")
    words = asyncio_run(_tts(t, v["voice"], mp3, wp,
                             v.get("rate") or CONFIG.get("tts_rate", "+0%"),
                             v.get("pitch") or "+0Hz"))
    cb(70, "生成字幕时间轴…")
    maxc = int(s.get("srt_max_chars") or 14)
    cues = cues_from_words(words, maxc)
    write_srt(cues, srt)
    dur = _probe_duration(mp3)
    if dur <= 0:
        raise HTTPException(500, "配音文件无效，请检查网络后重试")
    s = state()
    s["audio"], s["srt"], s["words"] = str(mp3), str(srt), str(wp)
    s["audio_duration"] = dur
    s["voice"] = v["id"]
    s["voice_name"] = v["name"]
    s["srt_max_chars"] = maxc
    log(s, f"音频生成完成（{v['name']}，{dur:.1f}s，字幕 {len(cues)} 条）")
    save_state(s)
    cb(99, "保存中…")
    return {"audio_duration": dur, "cues": len(cues)}


def asyncio_run(coro):
    import asyncio
    try:
        loop = asyncio.new_event_loop()
        return loop.run_until_complete(coro)
    finally:
        loop.close()


@app.post("/api/tts")
async def api_tts(text: str = Form(""), voice: str = Form(""), async_job: bool = Form(True)):
    fn = lambda cb: _do_tts(text, voice, cb)
    if async_job:
        return {"job": start_job("tts", fn)}
    return fn(lambda p, m=None: None)


@app.get("/api/voices")
async def api_voices():
    return {"voices": list_voices(), "refs": list_ref_voices(), "catalog": [
        {"voice": v, "name": n, "desc": d} for v, n, d in VOICE_CATALOG]}


@app.get("/api/library")
async def api_library():
    return {"fonts": list_fonts(), "bgm": list_bgm(), "avatars": list_avatars(),
            "voices": list_voices(), "refs": list_ref_voices()}


@app.post("/api/lib/upload")
async def api_lib_upload(kind: str = Form(...), file: UploadFile = File(...)):
    data = await file.read()
    if len(data) > 200 * 1048576:
        raise HTTPException(400, "文件超过 200MB")
    j = lib_add(kind, file.filename or "", data)
    return {"ok": True, **j, "library": {"fonts": list_fonts(), "bgm": list_bgm(),
                                         "avatars": list_avatars(), "voices": list_voices(),
                                         "refs": list_ref_voices()}}


@app.post("/api/lib/delete")
async def api_lib_delete(kind: str = Form(...), path: str = Form(...)):
    return {**lib_delete(kind, path), "library": {"fonts": list_fonts(), "bgm": list_bgm(),
                                                  "avatars": list_avatars(), "voices": list_voices(),
                                                  "refs": list_ref_voices()}}


@app.post("/api/voice_add")
async def api_voice_add(name: str = Form(""), voice: str = Form("zh-CN-YunyangNeural"),
                        rate: str = Form("+0%"), pitch: str = Form("+0Hz")):
    lib = list_voices()
    vid = voice if any(v["voice"] == voice for v in lib) else voice
    label = (name or "").strip() or next((n for v, n, _ in VOICE_CATALOG if v == voice), voice)
    entry = {"id": "v" + uuid.uuid4().hex[:6], "name": label, "engine": "edge",
             "voice": vid, "rate": rate or "+0%", "pitch": pitch or "+0Hz", "builtin": False}
    lib.append(entry)
    save_voices(lib)
    return {"ok": True, "voice": entry, "voices": lib}


@app.post("/api/voice_delete")
async def api_voice_delete(id: str = Form(...)):
    lib = [v for v in list_voices() if v["id"] != id]
    if not lib:
        raise HTTPException(400, "至少保留一个音色")
    save_voices(lib)
    return {"ok": True, "voices": lib}


@app.post("/api/voice_reset")
async def api_voice_reset():
    lib = _seed_voices()
    save_voices(lib)
    return {"ok": True, "voices": lib}


@app.post("/api/voice_preview")
async def api_voice_preview(voice: str = Form("")):
    """音色试听：截取文案前 22 字合成短音频（按音色缓存）"""
    s = state()
    v = voice_by_key(voice)
    text = (s.get("rewritten") or s.get("copy") or "").strip()
    sample = re.sub(r"\s+", "", text)[:22] or "这是一段音色试听，用来判断是否适合你的口播。"
    pdir = USER_DATA / "_preview"
    pdir.mkdir(exist_ok=True)
    key = hashlib.md5(f"{v['voice']}|{v.get('rate')}|{v.get('pitch')}|{sample}".encode()).hexdigest()[:12]
    mp3 = pdir / f"{v['id']}_{key}.mp3"
    if not mp3.exists() or mp3.stat().st_size < 1000:
        await _tts(sample, v["voice"], mp3, pdir / f"{v['id']}_{key}.json",
                   v.get("rate") or "+0%", v.get("pitch") or "+0Hz")
    if not mp3.exists() or mp3.stat().st_size < 1000:
        raise HTTPException(500, "试听生成失败")
    return {"url": file_url(mp3), "text": sample}


@app.get("/api/srt")
async def api_srt():
    s = state()
    cues = read_srt(s["srt"]) if s.get("srt") else []
    return {"cues": cues, "has_words": bool(s.get("words") and Path(s["words"]).exists()),
            "max_chars": s.get("srt_max_chars", 14)}


@app.post("/api/srt_save")
async def api_srt_save(req: Request):
    body = await req.json()
    cues = [{"start": float(c["start"]), "end": float(c["end"]), "text": str(c.get("text", "")).strip()}
            for c in body.get("cues", []) if str(c.get("text", "")).strip()]
    cues.sort(key=lambda c: c["start"])
    s = state()
    d = workdir(s)
    p = d / "subtitles.srt"
    write_srt(cues, p)
    s["srt"] = str(p)
    log(s, f"字幕已手动保存（{len(cues)} 条）")
    save_state(s)
    return {"ok": True, "cues": len(cues)}


@app.post("/api/srt_rebuild")
async def api_srt_rebuild(max_chars: int = Form(14)):
    s = state()
    if not s.get("words") or not Path(s["words"]).exists():
        raise HTTPException(400, "缺少分词时间轴，请重新生成音频")
    words = json.loads(Path(s["words"]).read_text("utf-8"))
    cues = cues_from_words(words, max(6, min(30, max_chars)))
    d = workdir(s)
    p = d / "subtitles.srt"
    write_srt(cues, p)
    s["srt"] = str(p)
    s["srt_max_chars"] = max_chars
    log(s, f"字幕重新断句（每行约 {max_chars} 字，{len(cues)} 条）")
    save_state(s)
    return {"ok": True, "cues": cues, "count": len(cues)}


# ---------------------------------------------------------------- 数字人
AVATAR_DIR = USER_DATA / "avatars"
AVATAR_DIR.mkdir(exist_ok=True)


@app.get("/api/avatars")
async def api_avatars():
    lib = list_avatars()
    return {"avatars": [a for a in lib if a["type"] == "video"],
            "images": [a for a in lib if a["type"] == "image"]}


@app.get("/api/bgm_library")
async def api_bgm_library():
    return {"bgm": list_bgm()}


@app.post("/api/select_bgm")
async def api_select_bgm(path: str = Form("")):
    s = state()
    if path and not Path(path).exists():
        raise HTTPException(400, "BGM 不存在")
    s["bgm"] = str(Path(path)) if path else ""
    log(s, f"背景音乐：{Path(path).name if path else '已移除'}")
    save_state(s)
    return {"ok": True, "bgm": path}


def _ensure_avatar_video(p: Path) -> Path:
    """静态图形象 → 生成 720x1280 静帧底片（可循环），视频原样返回。"""
    if p.suffix.lower() in VIDEO_EXT:
        return p
    out = ASSET_DIR / "_cache" / f"{p.stem}_静帧底片.mp4"
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists() and out.stat().st_mtime >= p.stat().st_mtime and out.stat().st_size > 10240:
        return out
    vf = ("scale=720:1280:force_original_aspect_ratio=increase,"
          "crop=720:1280,setsar=1")
    r = subprocess.run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
                        "-loop", "1", "-i", str(p), "-t", "6", "-vf", vf,
                        "-r", "30", "-c:v", "libx264", "-preset", "veryfast",
                        "-crf", "20", "-pix_fmt", "yuv420p", str(out)],
                       capture_output=True, timeout=180)
    if not out.exists() or out.stat().st_size < 10240:
        raise HTTPException(500, "静态图转底片失败：" + (r.stderr or b"").decode("utf-8", "ignore")[:200])
    return out


@app.post("/api/select_avatar")
async def api_select_avatar(path: str = Form("")):
    s = state()
    p = Path(path) if path else None
    if not p or not p.exists():
        raise HTTPException(400, "形象文件不存在")
    inside = any(p.resolve().parent == d.resolve() for d in (AVATAR_LIB,))
    if not inside:
        raise HTTPException(400, "只能选用形象库内的文件")
    vp = _ensure_avatar_video(p)
    s["avatar_video"] = str(vp)
    s["avatar_image"] = str(p)
    s["avatar_source"] = "library"
    log(s, f"已选用形象：{p.stem}" + ("（静态图已转静帧底片）" if vp != p else ""))
    save_state(s)
    return {"ok": True, "path": str(vp), "image": str(p), "still": vp != p,
            "duration": round(_probe_duration(str(vp)), 1)}


def _do_digital_human(loop_mode, avatar_path, cb):
    s = state()
    s["avatar_loop"] = loop_mode
    if avatar_path:
        ap = Path(avatar_path)
        vp = _ensure_avatar_video(ap) if ap.exists() else ap
        s["avatar_video"] = str(vp)
        s["avatar_image"] = str(ap)
        s["avatar_source"] = "library"
    cfg = CONFIG.get("comfyui", {})
    if not cfg.get("url") or not cfg.get("workflow"):
        p = Path(s["avatar_video"]) if s.get("avatar_video") else None
        if p and p.exists():
            save_state(s)
            cb(100, "已就绪")
            return {"video": str(p), "mode": "base_only", "loop": loop_mode,
                    "note": "已将所选形象作为底片接入剪辑；口型同步需配置 InfiniteTalk 工作流。"}
        raise HTTPException(400, "未选择形象，且未配置 ComfyUI 数字人工作流。")
    if not s.get("audio"):
        raise HTTPException(400, "请先生成音频（步骤03）")
    wf_path = Path(cfg["workflow"])
    if not wf_path.exists():
        raise HTTPException(400, f"工作流文件不存在: {wf_path}")
    d = workdir(s)
    wf = json.loads(wf_path.read_text("utf-8"))
    img = s.get("avatar_image") or cfg.get("default_image", "")
    for node in wf.values():
        for k, v in list(node.get("inputs", {}).items()):
            if isinstance(v, str) and "{{AUDIO}}" in v:
                node["inputs"][k] = v.replace("{{AUDIO}}", s["audio"])
            if isinstance(v, str) and "{{IMAGE}}" in v:
                node["inputs"][k] = v.replace("{{IMAGE}}", img)
    cb(10, "提交数字人工作流…")
    with httpx.Client(timeout=30) as c:
        r = c.post(cfg["url"] + "/prompt", json={"prompt": wf, "client_id": uuid.uuid4().hex})
        r.raise_for_status()
        pid = r.json()["prompt_id"]
        total = CONFIG.get("comfyui", {}).get("timeout_sec", 1800)
        for i in range(total // 3):
            time.sleep(3)
            cb(min(95, 10 + i * 90 / max(1, total // 3)), "数字人生成中…")
            h = c.get(f"{cfg['url']}/history/{pid}").json()
            if pid in h:
                for _, files in h[pid]["outputs"].items():
                    for f in files.get("videos", files.get("images", [])):
                        if f.get("type") == "output":
                            vr = c.get(f"{cfg['url']}/view", params={"filename": f["filename"],
                                                                    "subfolder": f.get("subfolder", ""), "type": "output"})
                            outp = d / "digital_human.mp4"
                            outp.write_bytes(vr.content)
                            s = state()
                            s["avatar_video"] = str(outp)
                            s["avatar_source"] = "comfyui"
                            log(s, "数字人视频生成完成")
                            save_state(s)
                            return {"video": str(outp)}
        raise HTTPException(504, "ComfyUI 生成超时")


@app.post("/api/digital_human")
async def api_digital_human(loop_mode: str = Form("智能循环"), avatar_image: str = Form(""),
                            async_job: bool = Form(True)):
    fn = lambda cb: _do_digital_human(loop_mode, avatar_image, cb)
    if async_job:
        return {"job": start_job("dh", fn)}
    return fn(lambda p, m=None: None)


# ---------------------------------------------------------------- 口型同步
LIPSYNC_DIR = BASE / "lipsync"
LIPSYNC_SCRIPT = LIPSYNC_DIR / "run.py"
_LS = CONFIG.get("lipsync", {}) or {}


def _lipsync_py() -> str:
    # 零配置：只认 config.json 里显式配置的路径，不猜客户机器上的任何安装位置
    c = (_LS.get("python") or "").strip()
    if c and Path(c).exists():
        return c
    raise HTTPException(400, "口型同步为可选扩展：请在 config.json 的 lipsync.python 指定 Python 路径")


def _gpu_free_mb() -> int:
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.free",
                              "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=8)
        return int((out.stdout or "").strip().splitlines()[0])
    except Exception:
        return -1


def _lipsync_ready() -> dict:
    # 零配置：口型同步为可选扩展，未配置时明确报「未启用」，不探测任何本机目录
    py = (_LS.get("python") or "").strip()
    root = (_LS.get("models") or "").strip()
    py_ok = bool(py) and Path(py).exists()
    w_ok = bool(root) and Path(root, "musetalkV15", "unet.pth").exists()
    ok = py_ok and w_ok and LIPSYNC_SCRIPT.exists()
    free = _gpu_free_mb()
    return {"ok": bool(ok), "python": py_ok, "models": w_ok,
            "script": LIPSYNC_SCRIPT.exists(), "root": root,
            "gpu_free_mb": free, "gpu_ok": free < 0 or free >= 3200}


def _do_lipsync(fps: float, batch: int, shift: int, out_size: str, cb):
    s = state()
    base = s.get("avatar_video") or ""
    aud = s.get("audio") or ""
    if not base or not Path(base).exists():
        raise HTTPException(400, "请先在「音频视频」步骤选定数字人形象")
    if not aud or not Path(aud).exists():
        raise HTTPException(400, "请先生成配音（步骤 03）")
    rdy = _lipsync_ready()
    if not rdy["ok"]:
        raise HTTPException(400, f"口型同步环境不完整：{rdy}")
    free = rdy.get("gpu_free_mb", -1)
    if free >= 0 and free < 3200:
        raise HTTPException(400, f"显卡空闲显存只剩 {free}MB，口型同步需要约 4GB。"
                                 "请先关掉占显存的程序（例如本地大模型 Ollama）再试")

    vp = _ensure_avatar_video(Path(base))
    d = workdir(s)
    out = d / "lipsync.mp4"
    py = _lipsync_py()
    env = dict(os.environ)
    env["MUSETALK_ROOT"] = rdy["root"].replace("\\", "/")
    env["PYTHONIOENCODING"] = "utf-8"
    cmd = [py, str(LIPSYNC_SCRIPT), "--video", str(vp), "--audio", str(aud),
           "--out", str(out), "--fps", str(fps or 25), "--batch", str(batch or 4),
           "--shift", str(shift or 0), "--size", out_size or "720x1280"]
    cb(1, "启动口型同步引擎…")
    log(s, f"口型同步开始：{Path(vp).name} + {Path(aud).name}")

    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         text=True, encoding="utf-8", errors="ignore",
                         cwd=str(BASE), env=env)
    tail, t0 = [], time.time()
    timeout = float(_LS.get("timeout_sec", 3600))
    try:
        for line in p.stdout:
            line = (line or "").strip()
            if not line:
                continue
            tail.append(line)
            tail[:] = tail[-12:]
            if line.startswith("{"):
                try:
                    o = json.loads(line)
                except Exception:
                    continue
                if o.get("ok") is False:
                    raise RuntimeError(o.get("error") or "口型同步失败")
                if "p" in o:
                    cb(min(97.0, 1 + float(o["p"]) * 0.96), o.get("stage") or "口型同步中")
            if time.time() - t0 > timeout:
                p.kill()
                raise HTTPException(504, "口型同步超时，已中止")
    finally:
        if p.poll() is None:
            p.kill()
    if p.returncode not in (0, None) and not out.exists():
        raise HTTPException(500, "口型同步失败：" + " | ".join(tail[-3:])[:400])
    if not out.exists() or out.stat().st_size < 10240:
        raise HTTPException(500, "口型同步没有产出文件：" + " | ".join(tail[-3:])[:300])

    s["lipsync_video"] = str(out)
    s["lipsync_fps"] = float(fps or 25)
    s["lipsync_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    save_state(s)
    dur = _probe_duration(str(out))
    log(s, f"口型同步完成：{dur:.1f}s / {out.stat().st_size/1048576:.1f}MB")
    cb(100, "口型同步完成")
    return {"path": str(out), "url": _url(str(out)), "duration": round(dur, 1),
            "size_mb": round(out.stat().st_size / 1048576, 1)}


@app.post("/api/lipsync")
async def api_lipsync(fps: float = Form(25), batch: int = Form(4), shift: int = Form(0),
                      size: str = Form("720x1280")):
    fn = lambda cb: _do_lipsync(fps, batch, shift, size, cb)
    return {"job": start_job("lipsync", fn)}


@app.post("/api/lipsync_clear")
async def api_lipsync_clear():
    s = state()
    s["lipsync_video"] = ""
    save_state(s)
    return {"ok": True}


@app.get("/api/lipsync_info")
async def api_lipsync_info():
    return _lipsync_ready()


@app.post("/api/upload_avatar")
async def api_upload_avatar(file: UploadFile = File(...)):
    """上传形象直接入库，之后在形象库里可复用、可删除"""
    j = lib_add("avatar", file.filename or "avatar.mp4", await file.read())
    s = state()
    s["avatar_video"] = j["path"]
    s["avatar_image"] = j["path"]
    s["avatar_source"] = "library"
    log(s, f"出镜视频已入库并选用：{j['name']}")
    save_state(s)
    return {"ok": True, "path": j["path"], "name": j["name"]}


@app.post("/api/upload_bgm")
async def api_upload_bgm(file: UploadFile = File(...)):
    j = lib_add("bgm", file.filename or "bgm.mp3", await file.read())
    s = state()
    s["bgm"] = j["path"]
    log(s, f"背景音乐已入库并选用：{j['name']}")
    save_state(s)
    return {"ok": True, "path": j["path"], "name": j["name"]}


@app.post("/api/upload_avatar_image")
async def api_upload_avatar_image(file: UploadFile = File(...), name: str = Form("")):
    ext = Path(file.filename or "a.png").suffix or ".png"
    p = AVATAR_DIR / ((name or Path(file.filename or "avatar").stem) + ext)
    p.write_bytes(await file.read())
    return {"ok": True, "path": str(p), "name": p.stem}


# ---------------------------------------------------------------- 字幕渲染（ASS，参数全部真实生效）
NO_LEAD = "，。！？、；：）】》」』%,.!?;:)]}"


def wrap_lines(text: str, max_chars: int):
    max_chars = max(4, int(max_chars))
    lines = []
    for para in str(text or "").replace("\r", "").split("\n"):
        para = para.strip()
        if not para:
            continue
        if len(para) <= max_chars:
            lines.append(para)
            continue
        # 先按行数均分，避免最后一行只剩一两个字
        n = -(-len(para) // max_chars)
        per = min(max_chars, -(-len(para) // n))
        cur = ""
        for ch in para:
            if len(cur) >= per:
                lines.append(cur)
                cur = ""
            cur += ch
        if cur:
            lines.append(cur)
    # 孤字回补：末行只剩 1 字时，从上一行借一个字
    for i in range(len(lines) - 1):
        if len(lines[i + 1]) == 1 and len(lines[i]) > 2:
            lines[i + 1] = lines[i][-1] + lines[i + 1]
            lines[i] = lines[i][:-1]
    # 标点不落行首
    for i in range(1, len(lines)):
        while lines[i] and lines[i][0] in NO_LEAD:
            lines[i - 1] += lines[i][0]
            lines[i] = lines[i][1:]
    return [l for l in lines if l.strip()]


def hex2ass(c: str) -> str:
    c = (c or "#FFFFFF").lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    r, g, b = c[0:2], c[2:4], c[4:6]
    return f"&H00{b}{g}{r}"


SUB_STYLES = {
    "白字黑边": {"pri": "#FFFFFF", "out": "#000000", "border": 1, "ow": 2.8},
    "黄字黑边": {"pri": "#FFD400", "out": "#000000", "border": 1, "ow": 2.8},
    "黄底黑字": {"pri": "#101010", "out": "#FFD400", "border": 3, "ow": 5.0},
    "白字红边": {"pri": "#FFFFFF", "out": "#E01B2B", "border": 1, "ow": 3.0},
}


def sub_metrics(p: dict):
    """统一的字幕排版度量，前后端共用同一套换算"""
    font_pct = float(p.get("font_pct", 100) or 100)
    width_pct = float(p.get("scale_x", 92) or 92)
    pitch_pct = float(p.get("scale_y", 125) or 125)
    pos_x = float(p.get("pos_x", 50) or 50)
    pos_y = float(p.get("pos_y", 86) or 86)
    fs = max(14, int(round(40 * font_pct / 100.0)))
    max_w = 720 * max(0.2, min(1.0, width_pct / 100.0))
    max_chars = max(4, int(max_w // (fs * 0.98)))
    pitch = max(fs * 0.95, fs * (pitch_pct / 100.0))
    x = 720 * max(0.0, min(100.0, pos_x)) / 100.0
    y = 1280 * max(0.0, min(100.0, pos_y)) / 100.0
    return {"fs": fs, "max_chars": max_chars, "pitch": pitch, "x": x, "y": y,
            "max_w": max_w, "font_pct": font_pct, "width_pct": width_pct}


def build_ass(cues, p: dict, out: Path, title_text: str = "", font_key: str = ""):
    m = sub_metrics(p)
    st = SUB_STYLES.get(p.get("style", "白字黑边"), SUB_STYLES["白字黑边"])
    f = font_by_key(font_key)
    font = f["family"] if f else "sans-serif"
    fs = m["fs"]
    title_box = float(p.get("title_box", 8) or 0)
    fs_title = int(round(720 * title_box / 200.0)) if title_box > 0 else 0
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: 720
PlayResY: 1280
WrapStyle: 2
ScaledBorderAndShadow: yes
YCbCr Matrix: TV.709

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: S,{font},{fs},{hex2ass(st['pri'])},{hex2ass(st['pri'])},{hex2ass(st['out'])},{hex2ass(st['out'])},0,0,0,0,100,100,0,0,{st['border']},{st['ow']},0,2,20,20,20,1
"""
    if fs_title:
        head += (f"Style: T,{font},{fs_title},{hex2ass('#FFD400')},{hex2ass('#FFD400')},"
                 f"{hex2ass('#000000')},{hex2ass('#000000')},0,0,0,0,100,100,0,0,1,3,0,8,30,30,30,1\n")
    head += "\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    ev = []
    if fs_title and title_text.strip():
        t = title_text.replace("\\n", "\n").replace("{", "（").replace("}", "）").strip()
        lines = [x for x in t.split("\n") if x.strip()][:2]
        ty = float(p.get("title_y", 5.5) if p.get("title_y") not in (None, "") else 5.5)
        y0 = 1280 * max(0.5, min(90.0, ty)) / 100.0
        for i, line in enumerate(lines):
            yy = y0 + i * fs_title * 1.3
            ev.append(f"Dialogue: 0,0:00:00.00,9:59:59.99,T,,0,0,0,,{{\\an8\\pos(360,{yy:.0f})}}{line}")
    for c in cues:
        text_ = str(c.get("text", "")).replace("{", "（").replace("}", "）").strip()
        if not text_:
            continue
        lines = wrap_lines(text_, m["max_chars"])
        n = len(lines)
        for i, line in enumerate(lines):
            yy = m["y"] - (n - 1 - i) * m["pitch"]
            yy = max(fs, min(1280 - 8, yy))
            ev.append(f"Dialogue: 0,{ts_ass(c['start'])},{ts_ass(c['end'])},S,,0,0,0,,"
                      f"{{\\an2\\pos({m['x']:.1f},{yy:.1f})}}{line}")
    out.write_text(head + "\n".join(ev) + "\n", "utf-8")
    return m


def _ff_path(p: str) -> str:
    return str(p).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")


def _do_edit(p: dict, cb):
    s = state()
    src = (s.get("lipsync_video") if Path(s.get("lipsync_video") or "").exists() else "") \
          or s["avatar_video"] or s["source_video"]
    if not src or not Path(src).exists():
        raise HTTPException(400, "没有可用的视频（数字人或对标源片）")
    d = workdir(s)
    out = d / "final_video.mp4"
    sub_on = bool(p.get("sub_on", True))
    title_text = p.get("main_title", "") or ""
    bgm_volume = float(p.get("bgm_volume", 30) or 0)

    src_dur = _probe_duration(src)
    aud = s.get("audio") if s.get("audio") and Path(s["audio"]).exists() else ""
    aud_dur = _probe_duration(aud) if aud else 0
    need_loop = bool(aud_dur > src_dur + 0.3)
    target = aud_dur if aud_dur else src_dur

    filters = []
    sw, sh = _probe_size(src)
    if sh and sh != 1280:
        filters.append("scale=720:1280:flags=lanczos")
        if sh < 1100:
            filters.append("unsharp=5:5:0.8:5:5:0.0")

    ass_file = None
    if sub_on and s.get("srt") and Path(s["srt"]).exists() and Path(s["srt"]).stat().st_size > 0:
        cues = read_srt(s["srt"])
        if cues:
            cb(4, f"排版字幕（{len(cues)} 条）…")
            ass_file = d / "burn.ass"
            build_ass(cues, p, ass_file, title_text, p.get("font", ""))
            filters.append(f"ass=filename='{_ff_path(ass_file)}':fontsdir='{_ff_path(FONT_DIR)}'")
    elif title_text.strip():
        ass_file = d / "burn.ass"
        build_ass([], p, ass_file, title_text, p.get("font", ""))
        filters.append(f"ass=filename='{_ff_path(ass_file)}':fontsdir='{_ff_path(FONT_DIR)}'")

    args = [FFMPEG, "-y", "-hide_banner", "-nostdin", "-progress", "pipe:1", "-nostats"]
    if need_loop:
        args += ["-stream_loop", "-1"]
    args += ["-i", src]

    idx, tts_i, bgm_i = 1, None, None
    if aud:
        args += ["-i", aud]
        tts_i = idx
        idx += 1
    bgm = s["bgm"] if s.get("bgm") and Path(s["bgm"]).exists() and bgm_volume > 0 else ""
    if bgm:
        args += ["-stream_loop", "-1", "-i", bgm]
        bgm_i = idx
        idx += 1

    if filters:
        args += ["-vf", ",".join(filters)]
    args += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
             "-pix_fmt", "yuv420p", "-r", "30", "-g", "60"]

    if tts_i is not None and bgm_i is not None:
        args += ["-filter_complex",
                 f"[{bgm_i}:a]volume={bgm_volume/100:.2f},afade=t=in:st=0:d=1.2[bg];"
                 f"[{tts_i}:a][bg]amix=inputs=2:duration=first:dropout_transition=2,"
                 f"loudnorm=I=-16:TP=-1.5:LRA=11[aout]",
                 "-map", "0:v", "-map", "[aout]", "-c:a", "aac", "-b:a", "192k", "-shortest"]
    elif tts_i is not None:
        args += ["-map", "0:v", "-map", f"{tts_i}:a", "-c:a", "aac", "-b:a", "192k", "-shortest"]
    elif bgm_i is not None:
        args += ["-filter_complex", f"[{bgm_i}:a]volume={bgm_volume/100:.2f}[aout]",
                 "-map", "0:v", "-map", "[aout]", "-c:a", "aac", "-shortest"]
    else:
        args += ["-map", "0:v", "-map", "0:a?", "-c:a", "copy"]
    args += ["-movflags", "+faststart", str(out)]

    cb(8, "开始合成…")
    _run_ffmpeg(args, total_sec=target, cb=cb, timeout=3600)
    if not out.exists() or out.stat().st_size < 10000:
        raise HTTPException(500, "合成失败，输出文件异常")

    s = state()
    s["final_video"] = str(out)
    s["final_duration"] = _probe_duration(str(out))
    s["edit_params"] = {k: p.get(k) for k in
                        ("style", "font", "scale_x", "scale_y", "pos_x", "pos_y",
                         "title_box", "title_y", "font_pct", "bgm_volume", "sub_on", "main_title")}
    s["bgm_volume"] = bgm_volume
    log(s, f"成片合成完成（{s['final_duration']:.1f}s / {out.stat().st_size//1048576}MB）")
    save_state(s)
    cb(100, "合成完成")
    return {"video": str(out), "duration": s["final_duration"], "size_mb": round(out.stat().st_size / 1048576, 1)}


@app.post("/api/edit")
async def api_edit(sub_on: bool = Form(True), style: str = Form("白字黑边"), font: str = Form("数黑体"),
                   scale_x: float = Form(92), scale_y: float = Form(125),
                   pos_x: float = Form(50), pos_y: float = Form(86),
                   title_box: float = Form(8), title_y: float = Form(5.5),
                   font_pct: float = Form(100),
                   bgm_volume: float = Form(30), main_title: str = Form(""),
                   async_job: bool = Form(True)):
    p = {"sub_on": sub_on, "style": style, "font": font, "scale_x": scale_x, "scale_y": scale_y,
         "pos_x": pos_x, "pos_y": pos_y, "title_box": title_box, "title_y": title_y,
         "font_pct": font_pct, "bgm_volume": bgm_volume, "main_title": main_title}
    fn = lambda cb: _do_edit(p, cb)
    if async_job:
        return {"job": start_job("edit", fn)}
    return fn(lambda x, m=None: None)


@app.post("/api/sub_preview")
async def api_sub_preview(style: str = Form("白字黑边"), font: str = Form("数黑体"),
                          scale_x: float = Form(92), scale_y: float = Form(125),
                          pos_x: float = Form(50), pos_y: float = Form(86),
                          title_box: float = Form(8), font_pct: float = Form(100)):
    """返回排版度量供前端像素级复现预览"""
    m = sub_metrics({"scale_x": scale_x, "scale_y": scale_y, "pos_x": pos_x,
                     "pos_y": pos_y, "font_pct": font_pct})
    m["fs_title"] = int(round(720 * float(title_box) / 200.0)) if float(title_box) > 0 else 0
    m["style"] = style
    m["font"] = font
    return m


# ---------------------------------------------------------------- 封面
def _do_cover(p: dict):
    s = state()
    src = s.get("source_video") if p.get("use_source") else (s["avatar_video"] or s["final_video"] or s["source_video"])
    if not src or not Path(src).exists():
        raise HTTPException(400, "没有可用视频帧")
    d = workdir(s)
    frame = d / "cover_frame.jpg"
    subprocess.run([FFMPEG, "-y", "-hide_banner", "-ss", str(p.get("frame_time") or "1"),
                    "-i", src, "-frames:v", "1", "-q:v", "2", str(frame)],
                   capture_output=True, timeout=60)
    if not frame.exists():
        raise HTTPException(500, "抽帧失败，请检查帧点时间")
    from PIL import Image, ImageDraw, ImageFont
    img = Image.open(frame).convert("RGB")
    W, H = img.size
    draw = ImageDraw.Draw(img)
    fs = max(18, int(W * float(p.get("title_size", 78)) / 1000))
    fsel = font_by_key(p.get("font", ""))
    font = None
    for cand in ([fsel["path"]] if fsel else []) + ["C:/Windows/Fonts/msyhbd.ttc"]:
        try:
            font = ImageFont.truetype(cand, fs)
            break
        except Exception:
            continue
    if font is None:
        font = ImageFont.load_default()

    align = p.get("align", "center")
    max_w = W * 0.88
    manual = str(p.get("main_title") or "").replace("\\n", "\n").split("\n")
    lines = []
    for seg in manual:
        seg = seg.strip()
        if not seg:
            continue
        cur = ""
        for ch in seg:
            if draw.textlength(cur + ch, font=font) > max_w:
                lines.append(cur)
                cur = ch
            else:
                cur += ch
        if cur:
            lines.append(cur)
    lines = lines[:3]
    gap = float(p.get("line_gap", 135)) / 100.0
    line_h = fs * gap
    y0 = H * float(p.get("title_y", 13)) / 100.0
    _tx = p.get("title_x")
    xpct = float(_tx) if _tx not in (None, "") else (6 if align == "left" else 94 if align == "right" else 50)
    ow = max(1, int(float(p.get("outline_width", 1.75)) * 3))
    tcol = p.get("title_color", "#FFD700")
    ocol = p.get("outline_color", "#000000")
    for i, line in enumerate(lines):
        y = y0 + i * line_h
        # 左右安全区：拖到太靠边时自动收进来，避免字被裁掉
        pad = W * 0.03
        lw = draw.textlength(line, font=font)
        xraw = W * xpct / 100.0
        if align == "left":
            x, anc = min(max(xraw, pad), max(pad, W - pad - lw)), "la"
        elif align == "right":
            x, anc = min(max(xraw, min(pad + lw, W - pad)), W - pad), "ra"
        else:
            lo, hi = pad + lw / 2, W - pad - lw / 2
            x, anc = (min(max(xraw, lo), hi) if lo <= hi else W / 2), "ma"
        try:
            draw.text((x, y), line, font=font, fill=tcol, anchor=anc,
                      stroke_width=ow, stroke_fill=ocol)
        except TypeError:
            for dx in range(-ow, ow + 1):
                for dy in range(-ow, ow + 1):
                    draw.text((x + dx, y + dy), line, font=font, fill=ocol, anchor=anc)
            draw.text((x, y), line, font=font, fill=tcol, anchor=anc)
        # 底部渐变遮罩，突出标题
    cover = d / "cover.png"
    img.save(cover)
    s = state()
    s["cover"] = str(cover)
    s["cover_frame"] = str(frame)
    s["cover_params"] = p
    log(s, f"封面生成完成（{len(lines)} 行）")
    save_state(s)
    return {"cover": str(cover), "frame": str(frame)}


@app.post("/api/cover")
async def api_cover(main_title: str = Form(""), frame_time: str = Form("00:00:01.200"),
                    title_color: str = Form("#FFD700"), title_size: float = Form(78),
                    outline_color: str = Form("#000000"), outline_width: float = Form(1.75),
                    title_y: float = Form(13), title_x: float = Form(50),
                    line_gap: float = Form(135),
                    align: str = Form("center"), font: str = Form(""),
                    use_source: bool = Form(False)):
    p = {"main_title": main_title, "frame_time": frame_time, "title_color": title_color,
         "title_size": title_size, "outline_color": outline_color, "outline_width": outline_width,
         "title_y": title_y, "title_x": title_x, "line_gap": line_gap, "align": align, "font": font,
         "use_source": use_source}
    return _do_cover(p)


def _offline_cover_title(text: str) -> str:
    """本机 LLM 离线时的封面标题降级：从文案首句提取 12-20 字短标题。

    不依赖任何外部服务，保证 /api/cover_ai_title 在 Ollama 未启动时仍返回 200，
    封面编辑流程不被打断。返回纯文本，前端无需改动。
    """
    first = re.split(r"[。！？!?\n]", text.strip(), maxsplit=1)[0]
    cleaned = re.sub(r"[\s，,、；;：:『』「」“”\"'（）()【】\[\]]+", "", first)
    if not cleaned:
        cleaned = re.sub(r"\s+", "", text.strip())[:20]
    if len(cleaned) > 20:
        cut = -1
        for sep in "，,、 ":
            pos = cleaned.rfind(sep, 12, 20)
            if pos > cut:
                cut = pos
        cleaned = cleaned[:cut if cut >= 12 else 18]
    return cleaned or "这条片子值得一看"


@app.get("/api/cover_ai_title")
async def api_cover_ai_title():
    s = state()
    text = s["rewritten"] or s["copy"]
    if not text:
        raise HTTPException(400, "请先完成文案")
    try:
        t = llm(f"为这条短视频拟一句封面主标题，12-20字，口语化、有画面感、可直接印在封面上，只输出标题本身：\n\n{text}",
                system="你是抖音爆款封面文案专家。", temperature=0.9)
        t = t.strip().strip('"').strip("「").strip("」").replace("\n", "")
        return {"title": t}
    except (HTTPException, httpx.HTTPError, OSError):
        # Ollama 离线：用文案首句生成离线标题，接口保持可用（不再 500）
        return {"title": _offline_cover_title(text), "mode": "offline",
                "note": "本机大模型未就绪，已用文案首句生成离线封面标题"}


@app.get("/api/frame")
async def api_frame(path: str, t: float = 1.2):
    """原分辨率抽帧，供封面实时预览"""
    src = Path(path)
    if not src.exists():
        raise HTTPException(404, "视频不存在")
    key = hashlib.md5(f"{path}|{t}".encode()).hexdigest() + ".jpg"
    out = THUMB_DIR / key
    if not out.exists():
        subprocess.run([FFMPEG, "-y", "-hide_banner", "-ss", str(t), "-i", str(src),
                        "-frames:v", "1", "-q:v", "3", str(out)], capture_output=True, timeout=60)
    if not out.exists():
        raise HTTPException(500, "抽帧失败")
    return FileResponse(out)


# ---------------------------------------------------------------- 发布
PLATFORMS = [{"name": "抖音", "key": "douyin", "color": "#14161C"},
             {"name": "小红书", "key": "xhs", "color": "#FF2442"},
             {"name": "视频号", "key": "wxchannel", "color": "#07C160"},
             {"name": "快手", "key": "kuaishou", "color": "#FF4906"},
             {"name": "百家号", "key": "baijia", "color": "#2B6CFF"}]


@app.get("/api/platforms")
async def api_platforms():
    return {"platforms": PLATFORMS,
            "note": "自动发布需各平台创作者授权（Cookie/开放平台），当前提供成片导出与文案一键复制闭环。"}


@app.post("/api/publish_info")
async def api_publish_info(short_title: str = Form(""), platforms: str = Form(""), note: str = Form("")):
    s = state()
    if short_title:
        s["short_title"] = short_title
    names = [p["name"] for p in PLATFORMS if p["key"] in platforms.split(",")]
    rec = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "platforms": names,
           "title": s["title"], "video": Path(s["final_video"]).name if s["final_video"] else ""}
    s["publish"] = rec
    s["publish_records"] = (s.get("publish_records") or [])[-19:] + [rec]
    if s["final_video"]:
        log(s, f"发布信息已生成（{('、'.join(names)) or '未选平台'}）")
    save_state(s)
    return {"ok": True, "record": rec,
            "video": s["final_video"],
            "video_name": Path(s["final_video"]).name if s["final_video"] else "",
            "title": s["title"], "short_title": s.get("short_title", ""),
            "tags": " ".join(s["tags"]), "cover": s["cover"],
            "duration": s["final_duration"]}


# ---------------------------------------------------------------- 运行环境
@app.get("/api/info")
async def api_info():
    llm_url = (CONFIG.get("ollama_url") or "").strip()
    ollama_ok, models = False, []
    if llm_url:
        try:
            r = httpx.get(llm_url.rstrip("/") + "/api/tags", timeout=2.0)
            if r.status_code == 200:
                ollama_ok = True
                models = [m.get("name") for m in r.json().get("models", [])]
        except Exception:
            pass
    comfy = CONFIG.get("comfyui", {})
    if not llm_url:
        engine = {"online": True, "name": "内置文案引擎（零配置，随包自带）",
                  "ollama_url": "", "model": "builtin-rules", "models": [],
                  "whisper": WHISPER_MODEL}
    else:
        engine = {"online": ollama_ok,
                  "name": "外部模型已连接" if ollama_ok else "外部模型未连接（已自动回退内置引擎）",
                  "ollama_url": llm_url,
                  "model": CONFIG.get("ollama_model", ""), "models": models,
                  "whisper": WHISPER_MODEL}
    return {
        "engine": engine,
        "comfyui": {"configured": bool(comfy.get("workflow")),
                    "url": comfy.get("url", ""), "workflow": comfy.get("workflow")},
        "paths": {"project": str(BASE), "user_data": str(USER_DATA),
                  "ffmpeg": FFMPEG, "download_script": NODE_SCRIPT},
        "voices": list_voices(),
        "platforms": PLATFORMS,
        "fonts": list_fonts(),
        "sub_styles": list(SUB_STYLES.keys()),
        "version": "1.0.0",
    }


# ---------------------------------------------------------------- 状态 / 文件
THUMB_DIR = USER_DATA / "thumbs"
THUMB_DIR.mkdir(exist_ok=True)


def file_url(p):
    """媒体 URL 必须做百分号编码：反斜杠/中文/空格会让浏览器直接判定为无源"""
    if not p or not Path(p).exists():
        return ""
    return "/file?path=" + quote(str(p), safe="")


def _url(p):
    return file_url(p)


@app.get("/api/state")
async def api_state():
    s = state()
    pid = s["project_id"]
    fonts, avatars, bgm_lib, voices = list_fonts(), list_avatars(), list_bgm(), list_voices()
    v = voice_by_key(s.get("voice"))
    size_ok = lambda p: bool(p) and Path(p).exists() and Path(p).stat().st_size > 1000
    return {**s,
            "cwd": str(USER_DATA / pid) if pid else "",
            "audio_url": _url(s["audio"]) if size_ok(s["audio"]) else "",
            "final_url": _url(s["final_video"]) if size_ok(s["final_video"]) else "",
            "cover_url": _url(s["cover"]), "cover_frame_url": _url(s.get("cover_frame", "")),
            "source_url": _url(s["source_video"]),
            "avatar_url": _url(s.get("lipsync_video") or s["avatar_video"]),
            "avatar_size": (lambda z: f"{z[0]}x{z[1]}")(_probe_size(s["avatar_video"])) if s.get("avatar_video") and Path(s["avatar_video"]).exists() else "",
            "lipsync_video": s.get("lipsync_video", ""),
            "lipsync_url": _url(s["lipsync_video"]) if s.get("lipsync_video") else "",
            "lipsync_info": _lipsync_ready(),
            "lipsync_at": s.get("lipsync_at", ""),
            "bgm_url": _url(s["bgm"]), "words_ready": size_ok(s.get("words")),
            "audio_duration": s["audio_duration"] if size_ok(s["audio"]) else 0,
            "avatars": avatars,
            "bgm_lib": bgm_lib,
            "fonts_lib": fonts,
            "voices_lib": voices,
            "voice_refs": list_ref_voices(),
            "voice": v["id"], "voice_name": v["name"],
            "sub_metrics": sub_metrics(s.get("edit_params") or {}),
            "final_duration": (s.get("final_duration") or _probe_duration(s["final_video"])) if size_ok(s["final_video"]) else 0}


@app.get("/api/projects")
async def api_projects():
    out = []
    for d in sorted(USER_DATA.iterdir(), reverse=True):
        if not d.is_dir() or d.name.startswith(("thumbs", "avatars", "_")):
            continue
        pf = d / "project.json"
        if not pf.exists():
            continue
        try:
            st = json.loads(pf.read_text("utf-8"))
        except Exception:
            continue
        out.append({"id": d.name, "title": st.get("title") or st.get("short_title") or "未命名项目",
                    "created_at": st.get("created_at") or time.strftime("%Y-%m-%d %H:%M",
                                                                       time.localtime(pf.stat().st_mtime)),
                    "done": [bool(st.get(k)) for k in ("copy", "title", "audio", "final_video", "cover")],
                    "final_url": _url(st.get("final_video", "")),
                    "cover_url": _url(st.get("cover", "")) if (d / "cover.png").exists() else "",
                    "current": d.name == cur_pid()})
    return {"projects": out}


@app.post("/api/project/new")
async def api_project_new():
    pid = time.strftime("%Y%m%d_%H%M%S")
    (USER_DATA / pid).mkdir(exist_ok=True)
    s = dict(DEFAULT_STATE)
    s["project_id"] = pid
    s["created_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    log(s, "新建项目")
    save_state(s)
    set_pid(pid)
    return {"ok": True, "project_id": pid}


@app.post("/api/project/open")
async def api_project_open(id: str = Form(...)):
    if not project_file(id).exists():
        raise HTTPException(404, "项目不存在")
    set_pid(id)
    return {"ok": True, "project_id": id}


@app.post("/api/project/delete")
async def api_project_delete(id: str = Form(...)):
    if id == cur_pid():
        raise HTTPException(400, "不能删除当前正在编辑的项目")
    d = USER_DATA / id
    if d.is_dir() and (d.resolve().parent == USER_DATA.resolve()):
        shutil.move(str(d), str(USER_DATA / "_trash" / id))
    return {"ok": True}


@app.delete("/api/project")
async def api_reset():
    """清空当前项目状态（保留已生成文件）"""
    pid = cur_pid()
    if pid:
        project_file(pid).unlink(missing_ok=True)
    return {"ok": True}


@app.post("/api/open_folder")
async def api_open_folder(path: str = Form("")):
    p = Path(path)
    if not p.exists():
        raise HTTPException(404, "目录不存在")
    target = p if p.is_dir() else p.parent
    try:
        if sys.platform.startswith("win"):
            os.startfile(str(target))
        else:
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(target)])
    except Exception as e:
        raise HTTPException(500, f"打开失败：{e}")
    return {"ok": True, "path": str(target)}


@app.get("/api/thumb")
async def api_thumb(path: str, t: float = 1.0):
    src = Path(path)
    if not src.exists():
        raise HTTPException(404, "视频不存在")
    key = hashlib.md5(f"{path}|{t}|s".encode()).hexdigest() + ".jpg"
    out = THUMB_DIR / key
    if not out.exists():
        subprocess.run([FFMPEG, "-y", "-hide_banner", "-ss", str(t), "-i", str(src),
                        "-frames:v", "1", "-vf", "scale=-2:720", "-q:v", "3", str(out)],
                       capture_output=True, timeout=60)
    if not out.exists():
        raise HTTPException(500, "抽帧失败")
    return FileResponse(out)


@app.get("/file")
async def api_file(path: str):
    p = Path(path)
    if not p.exists():
        raise HTTPException(404, "文件不存在")
    rp = p.resolve()
    allowed = [USER_DATA.resolve(), (BASE / "assets").resolve()]
    if not any(rp == a or a in rp.parents for a in allowed):
        raise HTTPException(404, "文件不存在")
    return FileResponse(rp)


app.mount("/", StaticFiles(directory=str(STATIC), html=True), name="static")

if __name__ == "__main__":
    import uvicorn
    print("AI短视频获客智能体 http://127.0.0.1:8765")
    uvicorn.run(app, host="127.0.0.1", port=8765, log_level="warning")
