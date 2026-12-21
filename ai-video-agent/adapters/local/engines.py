"""本机真实引擎探测与调用（ADR-0006）。

主后端跑在干净的 Python 3.13（只有 FastAPI 依赖）；ASR/TTS 的重依赖
（faster-whisper / ctranslate2 / edge-tts）复用本机已有的 Python 3.11 venv，
通过子进程调用 workers/ 下的独立脚本。

设计约束：
- 零安装、零新包、零付费；不修改用户任何已有环境。
- HF_HUB_OFFLINE=1 强制离线，模型缺失时明确报错，绝不悄悄联网下载。
- 全部用 subprocess(list) 调用，不经过 shell —— 规避 Windows 盘符/滤镜转义坑。
- 引擎路径可用环境变量覆盖，便于客户机换成自己的环境或云 API。
"""
from __future__ import annotations

import glob
import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any, Dict, Optional

WORKERS_DIR = Path(__file__).resolve().parent / "workers"
def _bundled_asr_model() -> str:
    """ADR-0052: zero-config bundle ships its own ASR model.
    Explicit AIV_ASR_MODEL still wins; otherwise use <bundle>/models/faster-whisper-base.
    Falls back to the historical HF cache name when running from a dev tree."""
    env = os.environ.get("AIV_ASR_MODEL", "").strip()
    if env:
        return env
    root = Path(__file__).resolve().parents[3]
    d = root / "models" / "faster-whisper-base"
    if (d / "model.bin").is_file():
        return str(d)
    return "small"


def _bundled_llm_gguf() -> str:
    """ADR-0080: local-edition bundle ships exactly one local LLM weight.

    Explicit AIV_LLM_GGUF still wins; otherwise auto-discover
    <bundle>/models/*.gguf (same layering as _bundled_asr_model).
    A dev tree has no <root>/models, so it stays empty -> zero regression.
    """
    env = os.environ.get("AIV_LLM_GGUF", "").strip()
    if env:
        return env
    root = Path(__file__).resolve().parents[3]
    d = root / "models"
    if d.is_dir():
        for p in sorted(d.glob("*.gguf")):
            if p.is_file() and p.stat().st_size > 0:
                return str(p)
    return ""


DEFAULT_ASR_MODEL = _bundled_asr_model()
DEFAULT_TTS_VOICE = os.environ.get("AIV_TTS_VOICE", "zh-CN-YunxiNeural")
def _resolve_bin(name: str, env_key: str) -> str:
    """零配置发行包：显式环境变量 → PATH → 包内 bin/，不依赖客户机任何安装。"""
    env = os.environ.get(env_key, "").strip()
    if env and Path(env).is_file():
        return env
    which = shutil.which(name)
    if which:
        return which
    root = Path(__file__).resolve().parents[3]
    for cand in (name + ".exe", name):
        p = root / "bin" / cand
        if p.is_file():
            return str(p)
    return name


DEFAULT_FFMPEG = _resolve_bin("ffmpeg", "AIV_FFMPEG")
DEFAULT_FFPROBE = _resolve_bin("ffprobe", "AIV_FFPROBE")
# ADR-0017：视频编码器可配置。默认 libx264 保持历史行为逐字不变；
# 换 LGPL 构建时 libx264 不可用，可设 AIV_FFMPEG_VCODEC=mpeg4 / libopenh264。
# 不写死在业务代码里，否则「换 LGPL ffmpeg」只是换了个 exe，合成链路仍会挂。
# ADR-0043：交付态默认 auto（SAPI 离线优先，缺失时回落包内 edge-tts 并如实标 network）；
# 显式 local=严格离线零网络，online=强制 edge-tts。
TTS_ENGINE = os.environ.get("AIV_TTS_ENGINE", "auto").strip().lower()


def tts_engine() -> str:
    """运行时读取 TTS 引擎选择，避免模块级常量固化导致配置切换不生效。"""
    return os.environ.get("AIV_TTS_ENGINE", TTS_ENGINE).strip().lower()


def ffmpeg_vcodec() -> str:
    """运行时读取视频编码器，默认 libx264（行为不变）。"""
    return (os.environ.get("AIV_FFMPEG_VCODEC") or "libx264").strip()


_X264_FAMILY = ("libx264", "libx265")


def ffmpeg_video_opts(crf: int = 21) -> list[str]:
    """视频编码参数。

    默认 libx264 时与历史逐字一致；换成 LGPL 构建常见的 mpeg4 /
    libopenh264 时自动改走 -b:v —— 这些编码器不接受 -preset/-crf，
    硬传会直接失败，所以「换个 LGPL exe」必须连参数一起换。
    """
    vcodec = ffmpeg_vcodec()
    if vcodec in _X264_FAMILY:
        return ["-c:v", vcodec, "-preset", "veryfast",
                "-crf", str(crf), "-pix_fmt", "yuv420p"]
    # LGPL 编码器不接受 crf：按画质档折算码率，使「视频质量」控件在
    # 两种构建下都真生效（中档 = 3500k，与替换前的固定值一致）。
    kbps = 1800 if crf >= 26 else (5500 if crf <= 18 else 3500)
    return ["-c:v", vcodec, "-b:v", f"{kbps}k", "-pix_fmt", "yuv420p"]
# LLM（改写/标题）：不自建本地模型（ADR-0009 用户红线）。
# 走 4.0 同款 BYOK 云 API（火山 ark / 百炼 dashscope，OpenAI 兼容），
# Key 存本机加密存储；AIV_LLM_BASE/AIV_LLM_MODEL 可整体覆盖。
# 火山方舟现役型号（2026-11 官方价目表）：2-0-mini 最省；旧 1-6-flash-250415 已归档下线。型号随版本更新，可用 AIV_LLM_MODEL 覆盖。
LLM_PROVIDERS = {
    # 业务方向（2026-11-28 成哥拍板）：火山优先、百炼兜底。
    # llm_byok() 按 dict 顺序取第一把可用 Key；两把并存时必须先取火山，
    # 否则客户填了火山 Key 仍会静默走百炼（隐藏断点）。
    "volcengine": {"base": "https://ark.cn-beijing.volces.com/api/v3",
                   "model": os.environ.get("AIV_LLM_MODEL", "doubao-seed-2-0-mini-260428")},
    "dashscope": {"base": "https://dashscope.aliyuncs.com/compatible-mode/v1",
                  "model": os.environ.get("AIV_LLM_MODEL", "qwen-plus")},
}
# 可选外部数字人引擎：默认空（不启用）。仅当显式配置 AIV_METAHUMAN_URL 时才会调用，
# 零配置发行包不连接任何客户机器上的服务。
DEFAULT_METAHUMAN_URL = os.environ.get("AIV_METAHUMAN_URL", "")
STATIC_MEDIA_DIR = Path(__file__).resolve().parents[2] / "app" / "static_media"

# Ark (Volcengine) API keys are UUID-shaped; Dashscope/OpenAI use sk- prefix.
_ARK_KEY_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


def classify_llm_key(api_key: str, base_url: str = "") -> Dict[str, Any]:
    """ADR-0063: which Doubao entry point does this key belong to, and can we use it?

    Doubao has several entry points and they are NOT interchangeable:
      * Volcengine Ark (personal / enterprise): OpenAI-compatible, Bearer key.
        Personal and enterprise accounts share the *same* key format; what
        differs is which models / inference endpoints the account activated.
      * Feishu (Lark) open platform: needs app_id + app_secret exchanged for
        tenant_access_token; not OpenAI-compatible, unsupported here.
      * doubao.com web app: no public API at all.

    Returns {kind, label, usable, compat, reason, account_note}.
    """
    key = str(api_key or "").strip()
    base = str(base_url or "").strip().lower()
    if not key:
        return {"kind": "empty", "label": "未配置", "usable": False, "compat": "none",
                "reason": "尚未填写 Key", "account_note": ""}
    if key.startswith("cli_") or "feishu" in base or "larksuite" in base:
        return {"kind": "feishu", "label": "飞书开放平台", "usable": False,
                "compat": "tenant_access_token",
                "reason": "飞书接入是 app_id + app_secret 换 tenant_access_token，"
                          "不是 OpenAI 兼容接口，本版本不支持直连",
                "account_note": "要跑改写/标题，请改用火山方舟或阿里百炼的 API Key"}
    if "doubao.com" in base and "volces" not in base:
        return {"kind": "doubao-web", "label": "豆包网页版", "usable": False,
                "compat": "none",
                "reason": "豆包网页版没有公开 API，无法直连",
                "account_note": "请到火山方舟控制台创建 API Key（个人/企业均可）"}
    if "volces.com" in base or _ARK_KEY_RE.match(key):
        return {"kind": "ark", "label": "火山方舟（豆包）", "usable": True,
                "compat": "openai-compatible",
                "reason": "OpenAI 兼容接口，Bearer 鉴权，可直连",
                "account_note": "个人版与企业版是同一套 Key；差别在该账号是否已开通"
                                "所用模型/推理接入点（ep-xxx），未开通会报模型不存在"}
    if key.startswith("sk-"):
        return {"kind": "openai-compatible", "label": "OpenAI 兼容服务", "usable": True,
                "compat": "openai-compatible",
                "reason": "OpenAI 兼容接口，Bearer 鉴权，可直连", "account_note": ""}
    return {"kind": "unknown", "label": "未识别", "usable": False, "compat": "unknown",
            "reason": "Key 形态未识别：既不是 sk- 开头，也不是方舟 UUID 形态",
            "account_note": "请确认复制的是 API Key，而不是 App ID / Secret"}


class EngineError(RuntimeError):
    """引擎不可用或执行失败（不重试，直接给可读指引）。"""


@dataclass(frozen=True)
class EngineInfo:
    python: str
    asr_model: str = DEFAULT_ASR_MODEL
    tts_voice: str = DEFAULT_TTS_VOICE
    ffmpeg: str = DEFAULT_FFMPEG
    ffprobe: str = DEFAULT_FFPROBE
    offline: bool = True

    def as_dict(self) -> Dict[str, Any]:
        return asdict(self)


# 按能力探测：ASR 不再被 TTS 依赖绑架（ADR-0015）。
# 客户机只装了 faster-whisper 没装 edge-tts 时，ASR 仍应可用。
_PROBE = {
    "asr": "import faster_whisper",
    "sapi": "import win32com.client",
    "edge": "import edge_tts",
    "pillow": "import PIL",
    "llm": "pass",
}
_CACHE: Dict[str, EngineInfo] = {}


def _candidates() -> list[Path]:
    # 零配置发行包：只使用随包自带的解释器；不扫描开发者或客户机器上的任何安装目录。
    out: list[Path] = []
    override = os.environ.get("AIV_ENGINE_PYTHON")
    if override:
        out.append(Path(override))
    out.append(Path(sys.executable))
    return out


def detect(force: bool = False, need: str = "asr") -> EngineInfo:
    """按 need 找可用解释器，结果按能力分别缓存。

    need=asr    → faster_whisper（ASR 兜底）
    need=sapi   → win32com（本机 SAPI 语音，默认 TTS）
    need=edge   → edge_tts（显式 online TTS）
    need=pillow → PIL（封面）
    need=llm    → 任意可用 python（llm_worker 只用标准库 urllib）
    """
    if need in _CACHE and not force:
        return _CACHE[need]
    probe = _PROBE.get(need, "pass")
    tried: list[str] = []
    for py in _candidates():
        if not py.is_file():
            tried.append(f"{py} (不存在)")
            continue
        try:
            p = subprocess.run(
                [str(py), "-c", probe],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=25)
            if p.returncode == 0:
                _CACHE[need] = EngineInfo(python=str(py))
                return _CACHE[need]
            tried.append(f"{py} (缺依赖: {(p.stderr or '').strip()[:80]})")
        except Exception as e:
            tried.append(f"{py} ({type(e).__name__})")
    raise EngineError(
        f"未找到可用的本机引擎（need={need}）。"
        "可用 AIV_ENGINE_PYTHON 指向已装依赖的 python.exe。"
        "已尝试：\n  - " + "\n  - ".join(tried))


def _vendor_abi_matches(vendor: Path) -> bool:
    """vendor 内的编译扩展必须与当前解释器 ABI 一致才可注入。

    发行包曾把 cp313 的 pydantic_core 打进 vendor，而运行时是 3.11：
    注入后子进程 import openai 会报 `ArgsKwargs ... (unknown location)`。
    这里按 pydantic_core 的扩展文件名判断，不匹配就退回解释器自带依赖。
    """
    core = vendor / "pydantic_core"
    if not core.is_dir():
        return True
    tag = f"cp{sys.version_info.major}{sys.version_info.minor}"
    return any(core.glob(f"_pydantic_core.{tag}-*"))


def _call(worker: str, payload: Dict[str, Any], timeout: int,
          need: str = "asr") -> Dict[str, Any]:
    eng = detect(need=need)
    cmd = [eng.python, str(WORKERS_DIR / worker),
           "--payload", json.dumps(payload, ensure_ascii=False)]
    env = os.environ.copy()
    env["HF_HUB_OFFLINE"] = "1"          # 模型必须已在本机缓存
    env["PYTHONIOENCODING"] = "utf-8"
    # 交付态兜底：以服务方式启动时主解释器的 user site 可能不可见，
    # 子进程 import openai 会失败。把包内 vendor/pylibs 显式注入子进程
    # PYTHONPATH，与启动方式无关（worker 内也有同一份兜底）。
    _vendor = Path(__file__).resolve().parents[2] / "vendor" / "pylibs"
    # 只有与当前解释器 ABI 匹配的 vendor 才能注入：跨版本（例如包内是 cp313、
    # 运行时是 3.11）会把不兼容的 pydantic/pydantic_core 顶到 sys.path 前面，
    # 导致子进程 import openai 直接失败（ArgsKwargs / unknown location）。
    if _vendor.is_dir() and _vendor_abi_matches(_vendor):
        _old = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = str(_vendor) + (os.pathsep + _old if _old else "")
    try:
        p = subprocess.run(cmd, capture_output=True, text=True,
                           encoding="utf-8", errors="replace",
                           timeout=timeout, env=env)
    except subprocess.TimeoutExpired as e:
        raise EngineError(f"{worker} 超时 {timeout}s") from e
    if p.returncode != 0:
        raise EngineError(f"{worker} 失败 (rc={p.returncode}): "
                          f"{(p.stderr or p.stdout or '').strip()[-800:]}")
    for line in reversed((p.stdout or "").splitlines()):
        line = line.strip()
        if line.startswith("{") and line.endswith("}"):
            try:
                data = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not data.get("ok"):
                raise EngineError(f"{worker}: {data.get('error', '未知错误')}")
            return data
    raise EngineError(f"{worker} 未返回有效 JSON: {(p.stdout or '')[-400:]}")


def asr(*, audio: str, out_srt: str, out_txt: Optional[str] = None,
        model: Optional[str] = None, language: str = "zh",
        beam_size: Optional[int] = None,
        timeout: int = 300) -> Dict[str, Any]:
    """真实语音识别 → SRT + 纯文本 + 结构化元数据。

    beam_size=None 走 worker 默认（5，8-stage 质量基线不动）；
    提取文案等速度敏感场景可显式传 1
    （ADR-0057 实测：18.2s→7.5s，文本相似度 0.905）。
    """
    eng = detect(need="asr")
    payload = {
        "audio": audio, "out_srt": out_srt, "out_txt": out_txt,
        "model": model or eng.asr_model, "language": language,
        "device": "cpu", "compute_type": "int8",
        "initial_prompt": "以下是普通话口播内容，请使用简体中文转写。",
    }
    if beam_size is not None:
        payload["beam_size"] = int(beam_size)
    return _call("asr_worker.py", payload, timeout, need="asr")


def tts(*, text: str, out_wav: str, voice: Optional[str] = None,
        rate: Optional[str] = None, sample_rate: int = 24000,
        timeout: int = 180, volume: Optional[float] = None,
        pause_in: float = 0, pause_between: float = 0,
        tts_type: str = "direct", voice_hint: str = "") -> Dict[str, Any]:
    """真实语音合成 → 24kHz 单声道 wav（ADR-0015 默认零网络）。

    AIV_TTS_ENGINE:
      local         → 本机 SAPI 中文语音，零网络 / 零下载 / 零授权风险
      online        → edge-tts 微软在线服务（显式选择才联网）
      auto（默认）  → 在线中文多音色优先（按所选音色映射），失败/断网回落 SAPI；
                       可用 AIV_TTS_ENGINE=local 一键切回纯离线极速
    返回值统一带 network 字段，供 adapter 写 engine_source / degraded。
    """
    eng = detect(need="sapi" if tts_engine() == "local" else "edge")
    # ADR-0061：4.0 generateAudio 参数链全量透传给 worker（SAPI / edge 共用）
    payload = {"text": text, "out_wav": out_wav,
               "voice": voice or eng.tts_voice, "rate": rate,
               "sample_rate": sample_rate, "ffmpeg": eng.ffmpeg,
               "ffprobe": eng.ffprobe, "volume": volume,
               "pause_in": pause_in, "pause_between": pause_between,
               "tts_type": tts_type, "voice_hint": voice_hint}
    if tts_engine() == "online":
        r = _call("tts_worker.py", payload, timeout, need="edge")
        r["network"] = True
        r["engine"] = "edge-tts (online)"
        return r
    # ADR-0064：auto 改为「在线中文多音色优先、失败/断网回落本机 SAPI」。
    #   4.0 generateAudio() 走的也是在线音色服务；本机 SAPI 实测只有
    #   1 个中文语音（Huihui / 女声），任何所选音色都会落成同一个女声。
    #   在线优先让「选的音色」真实生效，断网时仍能零配置出声，不中断流程。
    if tts_engine() == "auto":
        try:
            r = _call("tts_worker.py", payload, min(timeout, 30), need="edge")
            r["network"] = True
            r["engine"] = "edge-tts (auto)"
            return r
        except EngineError as e:
            r = _call("tts_sapi_worker.py", payload, timeout, need="sapi")
            r["network"] = False
            r["fallback_reason"] = f"在线音色不可用，已回落本机 SAPI：{e}"
            return r
    r = _call("tts_sapi_worker.py", payload, timeout, need="sapi")
    r["network"] = False
    return r


# 4.0 同款「客户零配置」位（wordService=0 平台代付 / 内置默认 Key）。
# 代码里绝不硬编码任何第三方凭证：4.0 的代付 Key 既已失效、也属他人资产。
# 由产品发布方在打包时注入（环境变量或加密 keystore）；默认全空时行为等同纯 BYOK。
# ADR-0072: edition selector. Empty default keeps prior behavior verbatim.
def model_edition() -> str:
    v = os.environ.get("AIV_MODEL_EDITION", "").strip().lower()
    return v if v in ("cloud", "local") else ""


BUILTIN_LLM_ENV = {
    "base_url": "AIV_BUILTIN_LLM_BASE",
    "api_key": "AIV_BUILTIN_LLM_KEY",
    "model": "AIV_BUILTIN_LLM_MODEL",
}


def llm_builtin() -> Optional[Dict[str, str]]:
    """产品内置 Key（4.0 wordService=0 平台代付同款「客户零配置」位）。

    优先级：环境变量 AIV_BUILTIN_LLM_{BASE,KEY,MODEL}（发布时注入）
            → 加密 keystore 的 builtin_llm（厂商打包工具写入）。
    三项必须齐全才启用；默认全空返回 None，产品行为与纯 BYOK 完全一致。
    """
    base = os.environ.get(BUILTIN_LLM_ENV["base_url"], "").strip()
    key = os.environ.get(BUILTIN_LLM_ENV["api_key"], "").strip()
    model = os.environ.get(BUILTIN_LLM_ENV["model"], "").strip()
    if not (base and key and model):
        try:
            from license import keyring
            d = keyring.get_builtin_llm() or {}
            base = base or str(d.get("base_url") or "")
            key = key or str(d.get("api_key") or "")
            model = model or str(d.get("model") or "")
        except Exception:
            pass
    if not (base and key and model):
        return None
    return {"provider": "builtin", "base_url": base,
            "api_key": key, "model": model}


def llm_byok() -> Optional[Dict[str, str]]:
    """解析可用的云 LLM 配置（4.0 wordService 同款三级 Key 来源）。

    ① 产品内置 Key（零配置）→ ② 用户 BYOK（「模型配置」页填写，加密
    keystore，火山优先、百炼兜底）→ ③ 都没有返回 None（调用方明确报错）。
    返回 {provider, base_url, api_key, model}。
    （ADR-0009：不自建本地模型，模型能力只走 兼容引擎增强 / BYOK 云。）
    """
    builtin = llm_builtin()
    if builtin:
        return builtin
    try:
        from license import keyring
    except Exception:
        return None
    edition = model_edition()
    if edition == "local":
        # ADR-0072 local edition: never read any cloud key.
        return None
    providers = LLM_PROVIDERS
    if edition == "cloud":
        # Single vendor first: dashscope; volcengine kept as fallback only.
        providers = {k: LLM_PROVIDERS[k] for k in ("dashscope", "volcengine")
                     if k in LLM_PROVIDERS}
    skipped: list = []
    for provider, info in providers.items():
        key = keyring.get_api_key(provider)
        if not key:
            continue
        # ADR-0063: never hand a non-OpenAI-compatible credential (Feishu app id,
        # doubao web token, unknown shape) to the chat client -- skip it so the
        # next provider can serve, and keep the reason for diagnostics.
        cls = classify_llm_key(key, info["base"])
        if not cls.get("usable"):
            skipped.append({"provider": provider, "kind": cls.get("kind"),
                            "reason": cls.get("reason")})
            continue
        return {"provider": provider, "base_url": info["base"],
                "api_key": key, "model": info["model"],
                "key_kind": cls.get("kind"), "key_label": cls.get("label")}
    if skipped:
        print("[BYOK] skipped unusable keys: %s" % json.dumps(skipped, ensure_ascii=False),
              file=sys.stderr)
    return None


def llm(*, system: str, user: str, base_url: str, api_key: str,
        model: str, temperature: float = 0.7, max_tokens: int = 1024,
        timeout: int = 300) -> Dict[str, Any]:
    """云 LLM 改写/标题（ADR-0013：可选增强）。BYOK 云直连，零平台中转。"""
    return _call("llm_worker.py", {
        "system": system, "user": user,
        "base_url": base_url, "api_key": api_key, "model": model,
        "temperature": temperature, "max_tokens": max_tokens,
        "timeout": timeout,
    }, timeout + 30, need="llm")


# ---- 本地 LLM（ADR-0013 默认主路径 / ADR-0015 后端可插拔，不再硬绑 Ollama）----
# 默认空：零配置包不主动探测任何本地常驻服务；需外部模型时显式配置 AIV_LOCAL_LLM_URL
_LOCAL_LLM_URL = os.environ.get("AIV_LOCAL_LLM_URL", "").rstrip("/")
_LLM_PREFER = os.environ.get("AIV_LLM_PREFER", "local").strip().lower()
# backend: auto（默认，依次探测）| ollama | openai（llama.cpp server / LM Studio / vLLM）| gguf（进程内 llama_cpp，零常驻服务）
_LOCAL_LLM_BACKEND = os.environ.get("AIV_LOCAL_LLM_BACKEND", "auto").strip().lower()
_LOCAL_LLM_OPENAI_URL = os.environ.get(
    "AIV_LOCAL_LLM_OPENAI_URL", "http://127.0.0.1:8080").rstrip("/")
_LOCAL_LLM_OPENAI_KEY = os.environ.get("AIV_LOCAL_LLM_OPENAI_KEY", "")
_LLM_GGUF = _bundled_llm_gguf()


def _http_json(url: str, payload: Optional[dict] = None,
               timeout: float = 3, headers: Optional[dict] = None) -> Optional[dict]:
    import urllib.request
    try:
        req = urllib.request.Request(
            url, data=(json.dumps(payload, ensure_ascii=False).encode("utf-8")
                       if payload is not None else None),
            headers=headers or {"Content-Type": "application/json"},
            method="POST" if payload is not None else "GET")
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except Exception:
        return None


def local_llm_config() -> Optional[Dict[str, str]]:
    """探测可用的本地 LLM 后端，返回 {backend, base_url, model}。

    auto 顺序：gguf 进程内 → 显式 OpenAI 兼容本地服务 → Ollama。
    「不硬绑 Ollama」的关键：只要有一条本地后端可用就不依赖常驻 Ollama 服务。
    配置每次从环境变量读取（模块常量仅为默认值），便于运行时切换与测试。
    """
    backend = os.environ.get("AIV_LOCAL_LLM_BACKEND",
                             _LOCAL_LLM_BACKEND).strip().lower()
    gguf = _bundled_llm_gguf()
    openai_url = os.environ.get("AIV_LOCAL_LLM_OPENAI_URL",
                                _LOCAL_LLM_OPENAI_URL).rstrip("/")
    ollama_url = os.environ.get("AIV_LOCAL_LLM_URL",
                                _LOCAL_LLM_URL).rstrip("/")
    # ① 进程内 GGUF（零常驻服务，最符合零部署）
    if backend in ("auto", "gguf") and gguf and Path(gguf).is_file():
        try:
            import importlib.util
            if importlib.util.find_spec("llama_cpp") is not None:
                return {"backend": "gguf", "base_url": "in-process",
                        "model": Path(gguf).name}
        except Exception:
            pass
    if backend == "gguf":
        return None

    # ② OpenAI 兼容本地服务（llama.cpp server / LM Studio / vLLM，无常驻 Ollama）
    # 零配置发行包不主动探测本机常驻服务：只有部署方显式配置该 URL 才探测，
    # 否则跳过，避免无谓的连接超时。
    if backend in ("auto", "openai") and os.environ.get(
            "AIV_LOCAL_LLM_OPENAI_URL", "").strip():
        d = _http_json(openai_url + "/v1/models")
        names = [str(m.get("id") or "") for m in ((d or {}).get("data") or [])]
        names = [n for n in names if n]
        if names:
            return {"backend": "openai", "base_url": openai_url,
                    "model": names[0]}
    if backend == "openai":
        return None

    # ③ Ollama（当前开发机已验证路径）
    # 空 URL 绝不能拼出 "/api/tags"：Request 构造会抛
    # ValueError: unknown url type，导致 resolve_llm() 零配置下直接崩、点「改写」500。
    # 零配置包不主动探测任何本地常驻服务，无显式配置时直接返回 None。
    if not ollama_url:
        return None
    d = _http_json(ollama_url + "/api/tags")
    names = [str(m.get("name") or "") for m in ((d or {}).get("models") or [])]
    names = [n for n in names if n]
    if not names:
        return None
    return {"backend": "ollama", "base_url": ollama_url,
            "model": next((n for n in names if "qwen" in n.lower()), names[0])}


def local_llm_model() -> Optional[str]:
    """兼容旧调用：返回模型名；不启动服务、不下载权重。"""
    cfg = local_llm_config()
    return cfg["model"] if cfg else None


def llm_local(*, system: str, user: str, temperature: float = 0.7,
              max_tokens: int = 1024, timeout: int = 300,
              backend: Optional[str] = None) -> Dict[str, Any]:
    """本地 LLM 改写/标题：按 backend 分派，不再硬编码 Ollama /api/chat。

    backend=ollama → Ollama /api/chat（开发机默认，已实测）
    backend=openai → OpenAI 兼容本地服务 /v1/chat/completions（llama.cpp server 等）
    backend=gguf   → 进程内 llama_cpp.Llama（零常驻服务，随包权重路径）
    返回结构统一：{text, provider, base_url, model, backend, elapsed_sec}
    """
    import time
    cfg = local_llm_config()
    if not cfg:
        raise EngineError("本机 LLM 不可用：未检测到任何本地模型后端")
    use = backend or cfg["backend"]
    if use not in ("ollama", "openai", "gguf"):
        raise EngineError(f"未知本地 LLM 后端：{use}")
    model, base = cfg["model"], cfg["base_url"]
    messages = [{"role": "system", "content": system},
                {"role": "user", "content": user}]
    t0 = time.time()

    if use == "gguf":
        try:
            from llama_cpp import Llama
        except ImportError as e:
            raise EngineError(
                "gguf 后端需要 llama-cpp-python（随包运行时），当前未安装。"
                "可执行 scripts/prepare_portable_llm.py 准备随包权重与运行时") from e
        llm = Llama(model_path=_bundled_llm_gguf(),
                    n_ctx=2048, verbose=False)
        # ADR-0080: Qwen3 thinks by default; the think block eats the token
        # budget and pollutes the copy. Use Qwen3's official /no_think soft
        # switch on the system turn, then strip any leftover block.
        gguf_messages = [dict(m) for m in messages]
        if gguf_messages:
            gguf_messages[0]["content"] = (
                (gguf_messages[0].get("content") or "") + "\n/no_think")
        out = llm.create_chat_completion(messages=gguf_messages,
                                         temperature=temperature,
                                         max_tokens=max_tokens)
        text = ((out.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
    elif use == "openai":
        d = _http_json(base + "/v1/chat/completions",
                       {"model": model, "messages": messages,
                        "temperature": temperature, "max_tokens": max_tokens,
                        "stream": False},
                       timeout=timeout,
                       headers={"Content-Type": "application/json",
                                "Authorization": "Bearer " + (
                                    os.environ.get("AIV_LOCAL_LLM_OPENAI_KEY",
                                                   _LOCAL_LLM_OPENAI_KEY) or "local")})
        if not d:
            raise EngineError(f"本地 OpenAI 兼容服务无响应：{base}")
        text = ((d.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
    else:
        d = _http_json(base + "/api/chat",
                       {"model": model, "stream": False, "messages": messages,
                        "options": {"temperature": temperature,
                                    "num_predict": max_tokens}},
                       timeout=timeout)
        if not d:
            raise EngineError(f"本地 LLM 调用失败或无响应：{base}")
        text = ((d.get("message") or {}).get("content") or "").strip()

    if not text.strip():
        raise EngineError("本地 LLM 未返回有效文本")
    return {"text": text.strip(), "provider": "local", "base_url": base,
            "model": model, "backend": use,
            "elapsed_sec": round(time.time() - t0, 1)}


def resolve_llm() -> Optional[Dict[str, str]]:
    """ADR-0013/0015 四级解析：本地(默认) → 内置 Key → 用户 BYOK → None。

    本地优先探测可插拔后端（gguf / openai / ollama），返回值带 backend 字段
    供 llm_local 分派；AIV_LLM_PREFER=cloud 可显式切云增强。
    未配 Key 且无任何本地后端时返回 None，调用方明确报错，不静默降级。
    """
    prefer = os.environ.get("AIV_LLM_PREFER", _LLM_PREFER).strip().lower()
    if model_edition() == "cloud":
        # ADR-0072 cloud edition: force cloud compute, skip local backend probe.
        prefer = "cloud"
    if prefer != "cloud":
        cfg = local_llm_config()
        if cfg:
            return {"provider": "local", **cfg, "api_key": ""}
    return llm_byok()


def cover(*, out_png: str, title1: str = "", title2: str = "",
          video: Optional[str] = None, timeout: int = 120,
          bg_image: Optional[str] = None,
          style: Optional[dict] = None,
          title_kind: str = "",
          layout: Optional[dict] = None,
          design_bg: Optional[str] = None) -> Dict[str, Any]:
    """真实封面渲染（Pillow + 成片首帧 / 插件纯设计底图 / 自定义背景）。

    ADR-0036：bg_image 为 4.0 coverMake「封面底图选择 / 自定义背景」的
    本机路径；style 为共用文字样式（颜色/描边/阴影/字号/字体）。
    两者均可选，缺省时行为与历史逐字一致。
    ADR-0093：layout / design_bg 来自模板插件契约，随 payload 下发，
    增删封面模板只改插件目录，不再改本文件与 cover_worker.py。
    两者缺省时 cover_worker 回落 4.0 内置 4 档，产物逐字不变。
    """
    eng = detect(need="pillow")
    return _call("cover_worker.py", {
        "out_png": out_png, "title1": title1, "title2": title2,
        "video": video or "", "ffmpeg": eng.ffmpeg,
        "fonts_dir": str(STATIC_MEDIA_DIR / "fonts"),
        "bg_image": bg_image or "", "style": style or {},
        "title_kind": title_kind or "",
        "layout": layout or {}, "design_bg": design_bg or "",
    }, timeout, need="pillow")


def publish(*, video: str, title: str = "", topics: Optional[list] = None,
            profile_dir: Optional[str] = None, dry_run: bool = False,
            package_path: str = "", login_wait_s: int = 300,
            platforms: Optional[list] = None,
            timeout: int = 1500) -> Dict[str, Any]:
    """真实发布（Playwright 持久化浏览器，照搬 4.0 流程）。dry_run 只出发布包。

    timeout 需覆盖 worker 最坏路径：登录等待 300s + 上传 900s +
    发布确认 120s + 失败保留浏览器 90s ≈ 1410s，留余量取 1500s
    （外层再加 60s；前端 publisher 预算 2100s 兜得住）。
    """
    eng = detect(need="llm")
    return _call("publish_worker.py", {
        "video": video, "title": title, "topics": topics or [],
        "profile_dir": profile_dir or "",
        "dry_run": dry_run, "package_path": package_path,
        "login_wait_s": login_wait_s,
        "platforms": platforms or ["douyin"],  # 4.0 publish(C) 逐平台各调一次
    }, timeout + 60, need="llm")


def metahuman_online(timeout: float = 2.0) -> bool:
    """4.0 本地服务（数字人引擎）是否在线。只探测，不发起生成。"""
    import urllib.request
    try:
        req = urllib.request.Request(DEFAULT_METAHUMAN_URL, method="GET")
        with urllib.request.urlopen(req, timeout=timeout):
            return True
    except Exception:
        return False
