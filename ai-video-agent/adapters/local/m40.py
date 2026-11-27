"""可选兼容引擎复用客户端 · ADR-0009 / ADR-0019（品牌去耦合）。

本地优先、零部署：默认完全不依赖任何外部桌面程序（AIV_M40_DISABLE=1 强制离线）。
仅当部署方显式配置兼容引擎服务（AIV_METAHUMAN_URL）且服务在线时，本模块才代理
以下接口作为**可选增强**（全部经真机验证跑通）：
  - ASR       POST /text/asr/          {source:0, key_info, audio_file}
  - 字幕      POST /srt/               {audio_file} → 带时间轴分段
  - TTS 克隆  POST /audio/generate/    {version:2, text, prompt_audio, speed}
             → 轮询 GET /audio/progress/ → wav
  - 数字人    POST /video/meta_human_video/ {type:sync, audio_file, meta_human_name}
             → 轮询 GET /video/meta_human_video/progress/ → mp4
兼容引擎离线 / 未配置时全部返回 None/False，由各 adapter 走本地兜底，绝不卡死。
注意：兼容引擎的进度接口是全局单任务（无 task id），本产品调度器串行执行，天然兼容。

可执行文件位置**只由 AIV_METAHUMAN_EXE 显式指定**，不内置任何第三方安装路径；
`metahuman_*` 仅为兼容引擎的接口字段名 / 环境变量名（协议事实，非品牌标识）。
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Optional

BASE = os.environ.get("AIV_METAHUMAN_URL", "http://127.0.0.1:35005").rstrip("/")
# 我们的静态服务地址（兼容引擎需要能回拉我们的音频/音色文件）。
# 端口单一数据源：由 app 启动时用 set_self_port(config.PORT) 注入，与 uvicorn
# 实际监听端口保证一致；未注入时回退 AIV_PORT / 8765。
# 修前缺陷：m40 自己再读一次 AIV_PORT，而 uvicorn 端口由 --port 命令行决定，
# 两者脱节时 4.0 回拉 404 → ASR/TTS/数字人整条复用链路静默降级且界面显示成功。
_SELF_PORT: str = os.environ.get("AIV_PORT", "8765")
_SELF_RESOLVED: bool = False
_LAST_ERROR: dict = {}
# 兼容引擎默认形象名：这是其接口字段值，保持原名才能被服务端识别（AIV_METAHUMAN_AVATAR 可换）
DEFAULT_AVATAR = os.environ.get("AIV_METAHUMAN_AVATAR", "站立测试数字人.mp4")

_TIMEOUT = 30


def disabled() -> bool:
    """ADR-0015 离线自足开关：显式禁用 兼容引擎增强（不拉起进程、不发请求）。

    AIV_M40_DISABLE=1 时，online/ensure_running/tts_ready/avatar_ready 一律
    返回 False，各 adapter 直接走本地兜底。用途：
      - 干净机器/未装兼容引擎 的场景验收（不必真的卸载或停掉用户的 4.0）；
      - 演示与回归测试强制走纯本地链路；
      - 客户明确不希望复用第三方桌面端时的显式开关。
    每次调用都读环境变量，便于多实例隔离测试（不同端口设不同值）。
    """
    return os.environ.get("AIV_M40_DISABLE", "").strip().lower() in (
        "1", "true", "yes", "on")


def set_self_port(port) -> None:
    """由 app 启动时注入实际监听端口（单一数据源，消除端口错配）。

    注入值作为探测的首候选；若注入值因「命令行 --port 与 AIV_PORT 不一致」
    而失效，resolve_self_port() 会自动纠正到真实端口。
    """
    global _SELF_PORT
    _SELF_PORT = str(port)


def self_base() -> str:
    # 惰性自愈：4.0 回拉 URL 生成前先锁定真实端口，任何启动方式都不会错配
    resolve_self_port()
    return f"http://127.0.0.1:{_SELF_PORT}"


def resolve_self_port() -> str:
    """幂等自愈：探测本机真实监听的本服务端口，纠正端口错配。

    只要有一次探测到 /api/health 返回 service=ai-video-agent，就锁定该端口，
    此后不再重复请求。覆盖「命令行 --port 18770 但漏设 AIV_PORT」的场景。
    """
    global _SELF_PORT, _SELF_RESOLVED
    if _SELF_RESOLVED:
        return _SELF_PORT
    candidates = [_SELF_PORT, "8765", "18770", "18766", "18768", "18771"]
    seen = set()
    for port in candidates:
        if port in seen:
            continue
        seen.add(port)
        try:
            with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/api/health", timeout=1.5) as r:
                d = json.loads(r.read().decode("utf-8", "replace"))
            if d.get("service") == "ai-video-agent":
                _SELF_PORT, _SELF_RESOLVED = str(port), True
                return _SELF_PORT
        except Exception:
            continue
    _SELF_RESOLVED = True       # 探测不到就保持注入值，不再反复重试
    return _SELF_PORT


def last_error() -> dict:
    """最近一次 4.0 请求失败原因，供 adapter 标注降级，不再把异常吞成 None。"""
    return dict(_LAST_ERROR)


def _record_error(method: str, path: str, exc: Exception) -> None:
    _LAST_ERROR.clear()
    _LAST_ERROR.update({"method": method, "path": path,
                        "error": f"{type(exc).__name__}: {exc}"})


def self_check() -> dict:
    """启动自检：回拉地址是否真是本服务、4.0 是否在线、引擎是否就绪。

    供 /api/health 暴露，客户排障一眼可见「这次到底用没用上 4.0」。
    """
    reachable = False
    try:
        with urllib.request.urlopen(self_base() + "/api/health", timeout=2) as r:
            d = json.loads(r.read().decode("utf-8", "replace"))
            reachable = d.get("service") == "ai-video-agent"
    except Exception as e:
        _record_error("SELF", self_base(), e)
    off = disabled()
    status = {} if off else (_get("/algorithm/status/", timeout=3) or {})
    data = status.get("data") or {}
    return {"self_base": self_base(), "self_reachable": reachable,
            "m40_online": online(), "m40_disabled": off,
            "tts_engine": "disabled" if off else data.get("v2_voice_status"),
            "avatar_engine": "disabled" if off else data.get("video_sync_status"),
            "last_error": ({k: v for k, v in last_error().items()} if off
                           else last_error())}


def _get(path: str, timeout: float = _TIMEOUT) -> Optional[dict]:
    try:
        with urllib.request.urlopen(BASE + path, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except Exception as e:
        _record_error("GET", path, e)
        return None


def _post(path: str, payload: dict, timeout: float = 120) -> Optional[dict]:
    try:
        req = urllib.request.Request(
            BASE + path, data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except Exception as e:
        _record_error("POST", path, e)
        return None


def online() -> bool:
    if disabled():
        return False
    d = _get("/algorithm/status/", timeout=3)
    return bool(d and d.get("code") == 0)


# ---------- 可选兼容引擎的自动拉起（ADR-0009 / ADR-0019） ----------

def _exe_candidates() -> list:
    """可执行文件只由部署方显式指定，不内置任何第三方安装路径。

    这是 ADR-0019 的品牌去耦合要求：交付包不猜测、不引用任何上游安装目录。
    未配置 AIV_METAHUMAN_EXE / AIV_COMPAT_EXE 且服务不在线时，直接走本地兜底。
    """
    out: list = []
    for key in ("AIV_METAHUMAN_EXE", "AIV_COMPAT_EXE"):
        v = os.environ.get(key)
        if v:
            out.append(Path(v))
    return out


def ensure_running(wait_s: int = 150, need_engines: bool = True) -> bool:
    """兼容引擎服务在线则直接用；不在线且显式配置了 exe 时才尝试拉起。

    启动方式沿用其本地回环鉴权开关（KRL_WORKAUTH_MODE=off）与模板模式，
    以同一方式加载 TTS / 数字人引擎。
    未提供 AIV_METAHUMAN_EXE 或文件不存在 → False，走各 adapter 本地兜底路径
    （这是零部署包的正常路径，不是故障）。

    need_engines=False（ASR 用）：只要求后端在线，不等待 TTS/数字人引擎
    加载完毕，避免 ASR 阶段白等 120s。
    AIV_M40_DISABLE=1 时直接返回 False（不拉起任何外部进程）。
    """
    if disabled():
        _record_error("DISABLED", "compat", RuntimeError(
            "兼容引擎增强已被 AIV_M40_DISABLE 显式禁用（离线自足模式）"))
        return False
    if not online():
        exe = next((p for p in _exe_candidates() if p.is_file()), None)
        if exe is None:
            _record_error("START", "exe", RuntimeError(
                "未配置 AIV_METAHUMAN_EXE 且兼容引擎服务未在线；按本地自足路径继续"))
            return False
        import subprocess
        env = dict(os.environ)
        env["KRL_WORKAUTH_MODE"] = "off"
        env["APP3_TEMPLATE_MODE"] = "pack"
        try:
            subprocess.Popen([str(exe)], cwd=str(exe.parent), env=env,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except Exception as e:
            _record_error("START", str(exe), e)
            return False
        t0 = time.time()
        while time.time() - t0 < wait_s:
            if online():
                break
            time.sleep(3)
        if not online():
            _record_error("START", "online", RuntimeError(f"拉起后 {wait_s}s 内未就绪"))
            return False
    if not need_engines:
        return True
    if tts_ready() and avatar_ready():
        return True
    # 按需加载引擎：TTS（IndexTTS2）+ 免训练数字人；失败不致命（仅对应环节降级）
    for svc in ("v2_voice", "video_sync"):
        _post("/algorithm/start/", {"type": svc}, timeout=180)
    t0 = time.time()
    while time.time() - t0 < 120:
        d = _get("/algorithm/status/", timeout=5) or {}
        data = d.get("data") or {}
        if data.get("v2_voice_status") == "open" and data.get("video_sync_status") == "open":
            return True
        time.sleep(3)
    return online()


def tts_ready() -> bool:
    if disabled():
        return False
    d = _get("/algorithm/status/", timeout=3)
    return bool(d and d.get("data", {}).get("v2_voice_status") == "open")


def avatar_ready() -> bool:
    if disabled():
        return False
    d = _get("/algorithm/status/", timeout=3)
    return bool(d and d.get("data", {}).get("video_sync_status") == "open")


def self_url(local_path: str, kind: str = "artifacts") -> str:
    """本地产物路径 → 我们自己的静态 URL（4.0 由此拉取文件）。"""
    p = Path(local_path)
    if kind == "media":
        rel = "media/" + p.name
    else:
        rel = "artifacts/" + "/".join(p.parts[-3:])   # {project_id}/{stage}/file
    return f"{self_base()}/{rel}"


def uploads_or_artifacts_url(local_path: str) -> str:
    """本地文件按位置映射静态 URL：uploads → /media-uploads，artifacts → /artifacts。"""
    p = Path(local_path)
    parts = [x for x in p.parts]
    if "uploads" in parts:
        i = parts.index("uploads")
        rel = "/".join(parts[i + 1:])
        return f"{self_base()}/media-uploads/" + urllib.parse.quote(rel)
    if "artifacts" in parts:
        i = parts.index("artifacts")
        rel = "/".join(parts[i + 1:])
        return f"{self_base()}/artifacts/" + urllib.parse.quote(rel)
    return self_url(local_path)


def voice_url(voice_file: str) -> str:
    """static_media/voices 下的音色文件 → /media URL。"""
    return f"{self_base()}/media/voices/" + urllib.parse.quote(voice_file)


def download(url: str, out_path: str) -> bool:
    """下载 4.0 产物（跟随 Flask 重定向）到本地。"""
    try:
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=600) as r:
            data = r.read()
        if not data or len(data) < 200:
            return False
        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        Path(out_path).write_bytes(data)
        return True
    except Exception:
        return False


# ---------- ASR / 字幕 ----------

def asr(audio_url: str) -> Optional[str]:
    d = _post("/text/asr/", {"source": "0",
                             "key_info": {"app_id": "", "app_key": ""},
                             "audio_file": audio_url}, timeout=600)
    if d and d.get("code") == 0 and d.get("data"):
        return str(d["data"]).strip()
    return None


def srt_items(audio_url: str) -> Optional[list]:
    d = _post("/srt/", {"audio_file": audio_url}, timeout=600)
    if d and d.get("code") == 0 and isinstance(d.get("data"), list):
        return d["data"]
    return None


def items_to_srt(items: list) -> str:
    """4.0 字幕分段（00:00:00.020000）→ 标准 SRT 文本。"""
    def norm(t: str) -> str:
        m = re.match(r"(\d+):(\d+):(\d+)\.(\d+)", str(t or "0"))
        if not m:
            return "00:00:00,000"
        h, mi, s, ms = m.groups()
        return f"{int(h):02d}:{int(mi):02d}:{int(s):02d},{int(ms[:3]):03d}"
    blocks = []
    for i, it in enumerate(items or [], 1):
        content = str(it.get("content") or "").strip()
        if not content:
            continue
        blocks.append(f"{i}\n{norm(it.get('start'))} --> {norm(it.get('end'))}\n{content}\n")
    return "\n".join(blocks)


# ---------- TTS（IndexTTS2 声音克隆） ----------

def tts(*, text: str, prompt_audio_url: str, speed: float = 1.0,
        emotion: str = "", pause1: float = 0.0, pause2: float = 0.0,
        tts_type: str = "direct", poll_timeout: int = 900) -> Optional[str]:
    """生成克隆配音，返回 wav 的 4.0 URL；失败/超时返回 None。

    ADR-0015 修订：参考实现前端音频参数含「情感」(feelOptions 6 种 /
    miniMaxEmotion 10 种) 与「句中/句间停顿」(jzPause/jjPause)、
    「整段/逐句生成」(generateType direct|pro)。此前本客户端 emotion
    形参存在但调用方不传、pause 恒 0、tts_type 写死 direct，等于把
    4.0 的声音表现力全部关掉。现全部可透传；默认保持原值，行为不变。
    """
    d = _post("/audio/generate/", {
        "version": 2, "emo": emotion, "tts_type": tts_type,
        "text": text, "speed": speed,
        "prompt_audio": prompt_audio_url,
        "pause": {"pause1": pause1, "pause2": pause2}}, timeout=60)
    if not d or d.get("code") != 0:
        return None
    t0 = time.time()
    while time.time() - t0 < poll_timeout:
        p = _get("/audio/progress/", timeout=20)
        data = (p or {}).get("data") or {}
        if data.get("status") == "done" and data.get("url"):
            return str(data["url"])
        if data.get("status") in ("failed", "error"):
            return None
        time.sleep(3)
    return None


# ---------- 数字人口播视频（免训练） ----------

def _env_bool(key: str, default: bool = False) -> bool:
    v = os.environ.get(key)
    if v is None:
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


def avatar_expressivity(**overrides) -> dict:
    """兼容引擎数字人表现力开关（ADR-0015 补充修订）。

    兼容引擎前端 `audio-*.js` 的 `metaHumanVideo` payload 证实：除唇形
    同步（type=sync）外，4.0 还提供 use_action_generalization（动作泛化：
    头姿/手势/肢体）、use_super_resolution（画质超分）、type=sync|pro
    （免训练/训练数字人两套服务）、batch_size。其前端默认值两者均为 false，
    但它们是用户可见的可调开关。

    此前本客户端把两者**写死 False 且无任何入口**，等于把 4.0 已有的
    表现力能力锁死。现改为「环境变量可配 + 调用方 params 可覆盖」；
    默认值仍与 参考实现前端一致（全关），保证既有 E2E 行为不变、不擅自引入
    需要额外模型/服务的路径。是否开启须实测后拍板（见数字人评估文档）。
    """
    cfg = {
        "use_super_resolution": _env_bool("AIV_M40_SUPER_RESOLUTION", False),
        "use_action_generalization": _env_bool("AIV_M40_ACTION_GENERALIZATION", False),
        "video_type": (os.environ.get("AIV_M40_VIDEO_TYPE", "sync").strip() or "sync"),
        "batch_size": int(os.environ.get("AIV_M40_BATCH_SIZE", "2") or "2"),
    }
    for k, v in overrides.items():
        if k in cfg and v is not None:
            cfg[k] = v
    return cfg


def avatar_video(*, audio_url: str, name: Optional[str] = None,
                 expressivity: Optional[dict] = None,
                 poll_timeout: int = 1800) -> Optional[str]:
    """生成数字人口播视频，返回 mp4 的 4.0 URL；失败/超时返回 None。"""
    ex = avatar_expressivity(**(expressivity or {}))
    d = _post("/video/meta_human_video/", {
        "type": ex["video_type"], "audio_file": audio_url,
        "meta_human_name": name or DEFAULT_AVATAR,
        "use_super_resolution": ex["use_super_resolution"],
        "use_action_generalization": ex["use_action_generalization"],
        "batch_size": ex["batch_size"]}, timeout=60)
    if not d or d.get("code") != 0:
        return None
    t0 = time.time()
    while time.time() - t0 < poll_timeout:
        p = _get("/video/meta_human_video/progress/", timeout=20)
        data = (p or {}).get("data") or {}
        if data.get("status") == "done" and data.get("urlData"):
            return str(data["urlData"])
        if data.get("status") in ("failed", "error"):
            return None
        time.sleep(5)
    return None
