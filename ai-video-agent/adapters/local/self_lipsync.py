"""数字人真唇形 · 可插拔 provider（ADR-0124 · 2026-12-06 终极目标落地）。

产品不预设、不硬编码任何地址 / 端口 / 权重路径 —— 客户按自己机器能力二选一，
两条通道都产出与本地 photo 成片**同规格**（1080x1920 / 30fps / H264+AAC）的真唇形：

  1) comfy（客户自部署开源权重服务）：地址由 AIV_LIPSYNC_URL 或存量
     AIV_SELF_LIPSYNC_URL 指定，沿用 ComfyUI 兼容协议。参考实现技术、非调用
     复刻对象程序；服务装在哪、权重放哪全由客户决定。
  2) api（客户自费云 API）：标准 REST 契约 + Bearer Key，跑不动大模型的机器
     也能取得相同效果，费用自担。地址 / Key 由 AIV_LIPSYNC_URL / AIV_LIPSYNC_KEY
     配置，产品不绑定任何厂商。
  3) dashscope（阿里百炼 VideoRetalk，自费）：人物视频 + 配音异步改口型，原生
     协议适配在 adapters/cloud/lipsync_dashscope.py；Key 由 AIV_LIPSYNC_KEY 或
     唇形服务槽位提供，地址用默认百炼域名，无需手填服务地址。

零配置（三个变量都没设）→ enabled()=False → avatar.py 静默跳过、回落 photo
静态底片，任何机器双击整包都能出片。外网只发生在客户显式配置了云 API 之后。

对外接口与 ADR-0122 P1 逐字一致（enabled / online / run / last_error / fps /
batch_size / timeout_sec / base_url），avatar.py 读取方式不变；零新增字段 / 表 / 面板。
任一环节失败抛 RuntimeError，由 avatar.py 捕获回落，绝不卡死。

标准云 API 契约（api 模式，厂商按此实现即可接入）：
  POST {url}/v1/lipsync            Bearer {key}
    {"video_b64":..., "audio_b64":..., "job_tag":..., "fps":25}
    200 {"video_b64":...} 或 {"video_url":...}        同步直返
    202 {"job_id":...}                                异步
  GET  {url}/v1/lipsync/{job_id}   → {"status":"succeeded","video_b64"/"video_url":...}
"""
from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.services import cloud_budget
from . import core_modules as _cm
from .local_lock import local_inference_lock

_last_error: str = ""


def last_error() -> str:
    return _last_error


def _set_err(msg: str) -> None:
    global _last_error
    _last_error = str(msg)[:800]


# ---------------- 配置解析（零硬编码地址） ----------------

def _svc() -> Dict[str, str]:
    """加密密钥槽位兜底（环境变量优先）。读取失败返回空 dict，不阻断链路。"""
    try:
        from license import keyring
        return keyring.get_service(keyring.SVC_LIPSYNC)
    except Exception:
        return {"base_url": "", "key": "", "provider": ""}


def _url() -> str:
    """新变量优先；兼容存量 AIV_SELF_LIPSYNC_URL（客户旧配置零改动）；再回落加密槽位。"""
    return (os.environ.get("AIV_LIPSYNC_URL", "").strip()
            or os.environ.get("AIV_SELF_LIPSYNC_URL", "").strip()
            or _svc()["base_url"]).rstrip("/")


def _key() -> str:
    return (os.environ.get("AIV_LIPSYNC_KEY", "").strip()
            or _svc()["key"])


def _cloud_edition() -> bool:
    """云端发行包 / 强制云：AIV_MODEL_EDITION=cloud 或 AIV_FORCE_CLOUD=1。"""
    ed = os.environ.get("AIV_MODEL_EDITION", "").strip().lower()
    force = os.environ.get("AIV_FORCE_CLOUD", "").strip().lower() in ("1", "true", "yes")
    return ed == "cloud" or force


def _dashscope_key(api_key: str = "") -> str:
    """百炼 Key 优先级：显式传入 > env AIV_LIPSYNC_KEY > BYOK/内置 > keyring > 唇形槽位。

    ``api_key`` 由 avatar.py 从调度器注入的 ``ctx['credentials']`` 透传，
    让云端版走同一把百炼 Key（不再因未读 ctx 而误判为「未配置」）。
    """
    explicit = str(api_key or "").strip()
    if explicit:
        return explicit
    env = os.environ.get("AIV_LIPSYNC_KEY", "").strip()
    if env:
        return env
    try:
        from . import engines
        cfg = engines.llm_byok() or {}
        # 只接受百炼自家的 Key；火山等其他厂商 Key 不能拿去调 DashScope。
        prov = str(cfg.get("provider") or "").lower()
        base = str(cfg.get("base_url") or "").lower()
        if prov == "dashscope" or "dashscope" in base:
            k = str(cfg.get("api_key") or "").strip()
            if k:
                return k
    except Exception:
        pass
    try:
        from license import keyring
        k = str(keyring.get_api_key("dashscope") or "").strip()
        if k:
            return k
        return str((keyring.get_service(keyring.SVC_LIPSYNC) or {}).get("key") or "").strip()
    except Exception:
        return ""


def _mediakit_key(api_key: str = "") -> str:
    """火山 MediaKit Key 优先级：显式传入 > env AIV_MEDIAKIT_KEY > keyring。

    注意：**不**回落到百炼 Key 或通用唇形槽位 —— 跨厂商 Key 调 MediaKit 必然
    鉴权失败，且可能误烧别家账单。MediaKit 与百炼各自独立取 Key。
    """
    explicit = str(api_key or "").strip()
    if explicit:
        return explicit
    env = os.environ.get("AIV_MEDIAKIT_KEY", "").strip()
    if env:
        return env
    try:
        from license import keyring
        return str(keyring.get_api_key("mediakit") or "").strip()
    except Exception:
        return ""


# ---------------- 通道 D：本地独立推理引擎（MuseTalk 等价，子进程隔离） ----------------
# 主后端进程不内嵌 torch/重型推理依赖；本地引擎跑在独立 venv 子进程里，适配器只做
# 路径解析 + 子进程调用 + 统一规格转码。路径优先级：环境变量覆盖 > 包内相对目录。
# 工程版/零配置客户包下包内目录不存在 → enabled()=False，行为逐字不变。

def _pkg_root() -> Path:
    """包根目录：adapters/local/<本文件> → adapters → server → 包根。"""
    return Path(__file__).resolve().parents[3]


def _engine_root() -> Path:
    """本地引擎根目录：环境变量 > 包内（客户包）> 工程版外置目录。

    客户发行包把 runtime-local / src / models-local 打在同一层；工程版把独立
    venv 与权重放在包外，位置由环境变量 ``AIV_ENGINE_ROOT`` / ``AIV_MODELS_LOCAL``
    指定（也接受与产品目录并列的 ``aiv_models``）。这里纯按存在性探测，都没有
    就回落包根 —— 零配置客户包的行为与改动前逐字一致（local_ready=False）。

    产品包里绝不写死任何本机盘符路径（发行门禁 HARD 红线：客户机上不存在这些
    目录，写死只会让「零配置」名不副实）。
    """
    env = os.environ.get("AIV_ENGINE_ROOT", "").strip()
    if env:
        return Path(env)
    pkg = _pkg_root()
    # 发行包形态：引擎三件套独立成 <包>/engine/（不混进 server/，
    # 避免被发行门禁当成产品源码扫描 4GB 第三方依赖）
    for base in (pkg, pkg / "server", pkg / "engine"):
        if (base / "runtime-local").is_dir() or (base / "models-local").is_dir():
            return base
    cands = []
    for key in ("AIV_MODELS_LOCAL", "AIV_ENGINE_ROOT"):
        v = os.environ.get(key, "").strip()
        if v:
            cands.append(Path(v))
    cands.append(pkg.parent / "aiv_models")
    for cand in cands:
        if (cand / "models").is_dir() and (cand / "src").is_dir():
            return cand
    return pkg


def _local_python() -> str:
    env = os.environ.get("AIV_LOCAL_LIPSYNC_PYTHON", "").strip()
    if env:
        return env
    root = _engine_root()
    # 1) 发行包/工程版通用：引擎自带解释器（依赖装在它自己的 site-packages 里）
    for rel in (("runtime-local", "python", "python.exe"),
                ("runtime-local", "Scripts", "python.exe")):
        p = root.joinpath(*rel)
        if p.is_file():
            return str(p)
    # 2) 兜底：包自带 CPython（推理依赖由 PYTHONPATH 注入）
    for cand in (root.parent / "runtime" / "python.exe", root / "runtime" / "python.exe"):
        if cand.is_file():
            return str(cand)
    return str(root / "runtime-local" / "python" / "python.exe")


def _local_deps() -> str:
    """本地推理依赖目录（torch / diffusers / transformers 等）。"""
    root = _engine_root()
    for rel in (("runtime-local", "python", "Lib", "site-packages"),
                ("runtime-local", "Lib", "site-packages")):
        p = root.joinpath(*rel)
        if p.is_dir():
            return str(p)
    return str(root / "runtime-local" / "python" / "Lib" / "site-packages")


def _local_script() -> str:
    return (os.environ.get("AIV_LOCAL_LIPSYNC_SCRIPT", "").strip()
            or str(_engine_root() / "src" / "run_local_lipsync.py"))


def _latentsync_script() -> str:
    return (os.environ.get("AIV_LATENTSYNC_SCRIPT", "").strip()
            or str(_engine_root() / "src" / "run_latentsync.py"))


def _latentsync_ready() -> bool:
    """LatentSync 通道就位判定：推理脚本 + 主权重（完整）+ whisper + VAE 齐备。

    主权重按体积校验：下载中断会留下半截文件，若只看「存在」会把残缺权重当
    可用，推理时直接崩在 state_dict 加载。
    """
    try:
        models = Path(_models_local())
        ckpt = models / "latentsync" / "latentsync_unet.pt"
        return (Path(_latentsync_script()).is_file()
                and ckpt.is_file() and ckpt.stat().st_size > 4_500_000_000
                and (models / "latentsync" / "whisper" / "tiny.pt").is_file()
                and (models / "sd-vae" / "config.json").is_file())
    except Exception:
        return False


def local_engine() -> str:
    """本地唇形引擎：``latentsync``（首选，潜扩散）| ``musetalk``（兜底，轻量）。

    ``AIV_LOCAL_ENGINE`` 可显式锁定；未指定时按权重就位情况自动优选，
    LatentSync 缺权重就静默回落 MuseTalk，客户包行为不因缺权重而中断。
    """
    want = (os.environ.get("AIV_LOCAL_ENGINE") or "auto").strip().lower()
    if want == "musetalk":
        return "musetalk"
    if want == "latentsync":
        return "latentsync" if _latentsync_ready() else "musetalk"
    return "latentsync" if _latentsync_ready() else "musetalk"


def _models_local() -> str:
    """本地权重目录（唇形 + 克隆 TTS 共用根）。

    客户包叫 models-local；工程版外置目录叫 models。两者都认。
    """
    env = os.environ.get("AIV_MODELS_LOCAL", "").strip()
    if env:
        return env
    root = _engine_root()
    for name in ("models-local", "models"):
        if (root / name).is_dir():
            return str(root / name)
    return str(root / "models-local")


def _local_ready() -> bool:
    """本地引擎就位判定：解释器 + 推理脚本 + 权重目录 + 推理依赖四件齐。"""
    try:
        return (Path(_local_python()).is_file()
                and Path(_local_script()).is_file()
                and Path(_models_local()).is_dir()
                and (Path(_local_deps()) / "torch").is_dir())
    except Exception:
        return False


def local_ready() -> bool:
    """本地引擎就位判定（公开，供快照 / 前端读取）。"""
    return _local_ready()


def model_installed() -> bool:
    """本地权重是否已下载就位（权重目录存在且含模型文件）。"""
    try:
        root = Path(_models_local())
        if not root.is_dir():
            return False
        for ext in (".pth", ".safetensors", ".bin", ".onnx"):
            if any(root.rglob(f"*{ext}")):
                return True
        return False
    except Exception:
        return False


def provider(api_key: str = "", provider_override: str = "") -> str:
    """''（不启用）| 'comfy' | 'api' | 'dashscope' | 'mediakit' | 'omnihuman' | 'local'。

    ``provider_override``：售卖档位按任务显式指定的引擎（如高品质档
    ``omnihuman``），优先于环境变量；仅在该引擎凭证齐备时生效。

    AIV_LIPSYNC_PROVIDER 显式指定；未指定时新变量/界面槽位默认标准云 API
    契约、存量旧变量默认 comfy 兼容协议。AIV_LIPSYNC_PROVIDER=off 可显式关闭。
    dashscope 走百炼 VideoRetalk 原生协议，只配 Key 即可启用（地址用默认域名）。
    mediakit 走火山 AI MediaKit 视频口型对齐原生协议，Key 由 AIV_MEDIAKIT_KEY
    或 keyring api_key.mediakit 提供；效果优于百炼且单价更低，作为云端默认。

    云端发行包（AIV_MODEL_EDITION=cloud）：未显式配置时按 Key 可用性自动优选
    —— 有 MediaKit Key 走 MediaKit，否则有百炼 Key 走百炼 —— 避免误落到
    「静态底片 + 配音」合成（嘴部不逐帧重建 → 观感像马赛克 / 假牙）。
    显式 AIV_LIPSYNC_PROVIDER 始终优先于自动优选，便于回滚/灰度。
    """
    override = str(provider_override or "").strip().lower()
    if override:
        if override == "omnihuman":
            from ..cloud import omnihuman
            return "omnihuman" if omnihuman.available()[0] else ""
        if override == "dashscope":
            return "dashscope" if _dashscope_key(api_key) else ""
        if override == "mediakit":
            return "mediakit" if _mediakit_key(api_key) else ""
        return ""
    p = (os.environ.get("AIV_LIPSYNC_PROVIDER", "").strip().lower()
         or _svc()["provider"].lower())
    if p == "off":
        return ""
    if p == "omnihuman":
        from ..cloud import omnihuman
        return "omnihuman" if omnihuman.available()[0] else ""
    if p == "mediakit":
        return "mediakit" if _mediakit_key(api_key) else ""
    if p == "dashscope":
        return "dashscope" if _dashscope_key(api_key) else ""
    if p == "local":
        return "local" if _local_ready() else ""
    if p in ("comfy", "api"):
        return p if _url() else ""
    if not p and _cloud_edition():
        # 自动优选：MediaKit 优先（效果/成本更优），百炼兜底；都无 Key 则关闭。
        # 关键：各引擎**独立**从自己的来源（env/keyring）取 Key，不吃调度器注入的
        # api_key —— 那把 Key 只属于 resolver 选中的 provider，喂给别家会造成跨
        # 厂商鉴权污染（如百炼 Key 误投 MediaKit → 401，且 401 不可降级 → 唇形整
        # 条失败回落静态底片，反而比百炼更糟）。
        if _mediakit_key():
            return "mediakit"
        if _dashscope_key():
            return "dashscope"
    if not p and not _cloud_edition() and _local_ready():
        # 本地发行版：引擎就位就用本地唇形（零边际成本、不上云）。
        # 不启用时显式 AIV_LIPSYNC_PROVIDER=off；没装引擎时 _local_ready() 为假，
        # 仍然回落到「静态底片 + 配音」，与改动前一致。
        return "local"
    if not _url():
        return ""
    legacy = bool(os.environ.get("AIV_SELF_LIPSYNC_URL", "").strip())
    return "api" if os.environ.get("AIV_LIPSYNC_URL", "").strip() or not legacy else "comfy"


def enabled() -> bool:
    """显式配置才启用；零配置客户包永远返回 False。"""
    return provider() != ""


def base_url() -> str:
    return _url()


def fps() -> int:
    try:
        return max(1, int(os.environ.get("AIV_SELF_LIPSYNC_FPS", "25")))
    except ValueError:
        return 25


def _default_batch_size() -> int:
    # 8GB 便携机默认保守档 2；脚本内再按空闲显存逐级降到 1，避免爆显存 OOM。
    try:
        return max(1, int(os.environ.get("AIV_SELF_LIPSYNC_BATCH", "2")))
    except ValueError:
        return 2


def batch_size() -> int:
    return _default_batch_size()


def timeout_sec() -> int:
    try:
        return max(60, int(os.environ.get("AIV_SELF_LIPSYNC_TIMEOUT", "900")))
    except ValueError:
        return 900


def _local_timeout_sec() -> int:
    """本地引擎超时（ADR-0138 决策 5：8GB 长超时，与云通道 900s 解耦）。

    历史实测单条 34~54 分钟，默认放宽到 60 分钟；可由
    ``AIV_LOCAL_LIPSYNC_TIMEOUT`` 覆盖。超时/显存不足由编排层如实 degraded 回落。
    """
    try:
        return max(600, int(os.environ.get("AIV_LOCAL_LIPSYNC_TIMEOUT", "3600")))
    except ValueError:
        return 3600


def _headers() -> Dict[str, str]:
    h: Dict[str, str] = {}
    if provider() == "api" and _key():
        h["Authorization"] = "Bearer " + _key()
    return h


def _http(url: str, payload: Optional[dict] = None,
          timeout: float = 10.0, raw: bool = False,
          headers: Optional[Dict[str, str]] = None) -> Any:
    body = (json.dumps(payload, ensure_ascii=False).encode("utf-8")
            if payload is not None else None)
    h = dict(headers or {})
    if body is not None:
        h.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(
        url, data=body, headers=h,
        method="POST" if payload is not None else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read()
    if raw:
        return data
    return json.loads(data.decode("utf-8", "replace")) if data else {}


def online(timeout: float = 2.0) -> bool:
    """只读探活。comfy 探 /system_stats；api 不强制厂商提供探活端点
    （提交时校验即可，避免为接一个云厂商多加一条硬契约）。
    """
    p = provider()
    if not p:
        return False
    if p == "dashscope":
        return bool(_dashscope_key())
    if p == "mediakit":
        return bool(_mediakit_key())
    if p == "omnihuman":
        from ..cloud import omnihuman
        return omnihuman.available()[0]
    if p == "local":
        return _local_ready()
    if p != "comfy":
        return bool(_url())
    try:
        d = _http(base_url() + "/system_stats", timeout=timeout,
                  headers=_headers())
        return bool(d.get("system"))
    except Exception as e:
        _set_err(f"真唇形服务探活失败：{e}")
        return False


# ---------------- 通用产物处理 ----------------

def _duration_of(mp4: str, ffmpeg: str) -> float:
    """读成片时长（秒）：优先 ffprobe 容器时长，回退 ffmpeg 进度里的**最大值**。

    为什么取最大值：`ffmpeg -f null -` 的进度经管道缓冲后，stderr 里第一条
    `time=` 可能停在中途（实测 15.8s 的片子读到 13.1），取 max 才等于真实时长。
    这是报表字段，读错会让「时长」统计与实际不符（P2，2026-12-21 验收发现）。
    """
    probe = str(Path(ffmpeg).with_name("ffprobe.exe")) if ffmpeg else "ffprobe"
    if Path(probe).is_file():
        r = subprocess.run(
            [probe, "-v", "error", "-show_entries", "format=duration",
             "-of", "csv=p=0", mp4],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=60)
        try:
            v = float((r.stdout or "").strip())
            if v > 0:
                return v
        except (TypeError, ValueError):
            pass
    r = subprocess.run([ffmpeg, "-i", mp4, "-f", "null", "-"],
                       capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=120)
    hits = re.findall(r"time=(\d+):(\d+):(\d+\.?\d*)", r.stderr or "")
    if not hits:
        return 0.0
    return max(int(a) * 3600 + int(b) * 60 + float(c) for a, b, c in hits)


def _src_spec(src: str):
    """读源视频 宽/高/帧率；读不到返回 (0,0,0)（则走重编码兜底）。"""
    try:
        import json as _json
        from . import engines
        r = subprocess.run(
            [engines.DEFAULT_FFPROBE, "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=width,height,r_frame_rate", "-of", "json", src],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=60)
        s = (_json.loads(r.stdout or "{}").get("streams") or [{}])[0]
        num, _, den = str(s.get("r_frame_rate") or "0/1").partition("/")
        fps = float(num) / float(den or 1)
        return int(s.get("width") or 0), int(s.get("height") or 0), round(fps, 2)
    except Exception:
        return 0, 0, 0


def _transcode(src: str, audio: str, out_mp4: str, ffmpeg: str,
               a_delay: float = 0.0) -> None:
    """把任意通道产物统一成产品既有成片规格：1080x1920 / 30fps / H264+AAC，
    音轨恒用产品自己的 TTS 配音 → 与 photo 兜底产物在 editor/cover 环节无差别。

    免重编：云端已直出 1080×1920 / 30fps 时直接拷视频轨，只换/补音轨，
    避免「官方 → 再压一次 → editor 再压一次」的累积损失；不满足才缩放重编。
    """
    w, h, fps = _src_spec(src)
    # 音画时移补偿：本地引擎产出的口型比配音晚约 133ms，音轨后补静音对齐。
    # 只对本地通道生效（云通道本身是准的，默认 0 不传）。
    af = ["-filter:a", f"adelay={int(round(a_delay * 1000))}:all=1"] if a_delay > 0.001 else []
    if (w, h) == (1080, 1920) and abs(fps - 30.0) < 0.01:
        cmd = [ffmpeg, "-y", "-v", "error",
               "-i", src, "-i", audio,
               "-map", "0:v:0", "-map", "1:a:0",
               "-c:v", "copy", *af, "-c:a", "aac", "-b:a", "160k",
               "-shortest", out_mp4]
        r = subprocess.run(cmd, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=600)
        if r.returncode == 0 and Path(out_mp4).is_file():
            return
    cmd = [ffmpeg, "-y", "-v", "error",
           "-i", src, "-i", audio,
           "-map", "0:v:0", "-map", "1:a:0",
           "-vf", ("scale=1080:1920:force_original_aspect_ratio=increase:flags=lanczos,"
                   "crop=1080:1920,fps=30"),
           # 显式近无损：libx264 不写 -crf 会默认 23，等于把官方出片再压一次，
           # 后段 editor 还会再编一次 → 观感「越往后越糊」。这里用 crf18 实现
           # 近似视觉无损，保证交付前只剩必要的一次压缩。
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
           "-pix_fmt", "yuv420p",
           *af, "-c:a", "aac", "-b:a", "160k", "-shortest", out_mp4]
    r = subprocess.run(cmd, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=600)
    if r.returncode != 0 or not Path(out_mp4).is_file():
        raise RuntimeError(f"ffmpeg 统一规格失败：{(r.stderr or '')[-500:]}")


# ---------------- 通道 A：客户自部署开源权重（ComfyUI 兼容协议） ----------------

def _submit(video: str, audio: str, job_tag: str) -> str:
    prompt = {
        "1": {"class_type": "MuseTalkRun",
              "inputs": {"video_path": video, "audio_path": audio,
                         "bbox_shift": 0, "batch_size": batch_size()}},
        "2": {"class_type": "SaveImage",
              "inputs": {"images": ["1", 0],
                         "filename_prefix": f"aiv_self_{job_tag}"}},
    }
    d = _http(base_url() + "/prompt", {"prompt": prompt}, timeout=30.0,
              headers=_headers())
    if d.get("error") or d.get("node_errors"):
        raise RuntimeError("提交失败：" + json.dumps(d, ensure_ascii=False)[:600])
    pid = d.get("prompt_id")
    if not pid:
        raise RuntimeError("提交未返回 prompt_id")
    return str(pid)


def _wait(pid: str, timeout: int) -> Dict[str, Any]:
    t0 = time.time()
    while time.time() - t0 < timeout:
        time.sleep(3)
        try:
            hist = _http(base_url() + "/history/" + urllib.parse.quote(pid),
                         timeout=15.0, headers=_headers())
        except Exception:
            continue
        if pid not in hist:
            continue
        rec = hist[pid] or {}
        st = rec.get("status") or {}
        if st.get("completed"):
            return rec
        if st.get("status_str") == "error":
            msgs = [str(m[1].get("message", ""))[:400]
                    for m in st.get("messages", [])
                    if isinstance(m, list) and len(m) > 1 and isinstance(m[1], dict)]
            raise RuntimeError("推理出错：" + " | ".join(msgs)[:600])
    raise RuntimeError(f"推理超时 {timeout}s")


def _frames_from_history(rec: Dict[str, Any]) -> List[dict]:
    out: List[dict] = []
    for node in (rec.get("outputs") or {}).values():
        for im in (node.get("images") or []):
            if isinstance(im, dict) and im.get("filename"):
                out.append(im)
    return out


def _download_frames(images: List[dict], frame_dir: Path) -> int:
    def _order(im: dict) -> int:
        m = re.search(r"(\d+)", str(im.get("filename", "")))
        return int(m.group(1)) if m else 0

    images = sorted(images, key=_order)
    frame_dir.mkdir(parents=True, exist_ok=True)
    for i, im in enumerate(images, 1):
        q = urllib.parse.urlencode({
            "filename": im.get("filename", ""),
            "subfolder": im.get("subfolder", ""),
            "type": im.get("type", "output")})
        data = _http(base_url() + "/view?" + q, timeout=30.0, raw=True,
                     headers=_headers())
        if not data or len(data) < 100:
            raise RuntimeError(f"帧下载异常：{im.get('filename')}")
        (frame_dir / f"{i:06d}.png").write_bytes(data)
    return len(images)


def _run_comfy(video: str, audio: str, out_mp4: str,
               ffmpeg: str, tag: str, contract: Dict[str, Any]) -> Dict[str, Any]:
    if not online():
        raise RuntimeError(
            f"自部署推理服务未就绪（{base_url()}）：{last_error() or '无响应'}")
    pid = _submit(video, audio, tag)
    rec = _wait(pid, timeout_sec())
    images = _frames_from_history(rec)
    if not images:
        raise RuntimeError("推理完成但未返回任何帧（SaveImage 输出为空）")
    import tempfile
    with tempfile.TemporaryDirectory(prefix="aiv-selflipsync-") as td:
        frame_dir = Path(td) / "frames"
        n = _download_frames(images, frame_dir)
        raw = str(Path(td) / "raw.mp4")
        cmd = [ffmpeg, "-y", "-v", "error",
               "-framerate", str(fps()), "-i", str(frame_dir / "%06d.png"),
               "-i", audio,
               "-vf", ("scale=1080:1920:force_original_aspect_ratio=increase,"
                       "crop=1080:1920,fps=30"),
               "-c:v", "libx264", "-pix_fmt", "yuv420p",
               "-c:a", "aac", "-b:a", "160k", "-shortest", raw]
        r = subprocess.run(cmd, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=600)
        if r.returncode != 0:
            raise RuntimeError(f"ffmpeg 合成失败：{(r.stderr or '')[-500:]}")
        _transcode(raw, audio, out_mp4, ffmpeg)
    return {"frames": n, "engine": "self/自有开源权重真唇形（客户自部署服务）",
            "contract": contract}


# ---------------- 通道 B：客户自费云 API（标准 REST 契约） ----------------

def _poll_api(job_id: str) -> Dict[str, Any]:
    t0 = time.time()
    while time.time() - t0 < timeout_sec():
        time.sleep(2)
        try:
            d = _http(base_url() + "/v1/lipsync/" + urllib.parse.quote(job_id),
                      timeout=20.0, headers=_headers())
        except Exception:
            continue
        st = str(d.get("status", "")).lower()
        if d.get("video_b64") or d.get("video_url"):
            return d
        if st in ("succeeded", "done", "completed", "success"):
            return d
        if st in ("failed", "error", "cancelled"):
            raise RuntimeError(f"云端推理失败：{str(d.get('error', ''))[:300]}")
    raise RuntimeError(f"云端推理超时 {timeout_sec()}s")


def _run_api(video: str, audio: str, out_mp4: str,
             ffmpeg: str, tag: str, contract: Dict[str, Any]) -> Dict[str, Any]:
    if not _key():
        raise RuntimeError("云 API 未配置 AIV_LIPSYNC_KEY（费用自担，Key 由客户提供）")
    payload = {
        "video_b64": base64.b64encode(Path(video).read_bytes()).decode("ascii"),
        "audio_b64": base64.b64encode(Path(audio).read_bytes()).decode("ascii"),
        "job_tag": tag, "fps": fps(),
        # 4.0 同款数字人契约（LipSyncPro 同类）：类型 / 形象名 / 表现力开关 / 批大小
        "type": contract["type"],
        "meta_human_name": contract["meta_human_name"],
        "use_super_resolution": contract["use_super_resolution"],
        "use_action_generalization": contract["use_action_generalization"],
        "batch_size": contract["batch_size"],
        "template_info": contract["template_info"],
    }
    d = _http(base_url() + "/v1/lipsync", payload,
              timeout=min(180, timeout_sec()), headers=_headers())
    if d.get("job_id") and not (d.get("video_b64") or d.get("video_url")):
        d = _poll_api(str(d["job_id"]))
    raw_bytes: Optional[bytes] = None
    if d.get("video_b64"):
        try:
            raw_bytes = base64.b64decode(str(d["video_b64"]))
        except Exception as e:
            raise RuntimeError(f"云 API 返回 video_b64 非法：{e}")
    elif d.get("video_url"):
        u = str(d["video_url"])
        if u.startswith("/"):
            u = base_url() + u
        raw_bytes = _http(u, timeout=180, raw=True, headers=_headers())
    if not raw_bytes or len(raw_bytes) < 5000:
        raise RuntimeError("云 API 未返回有效成片（无 video_b64 / video_url）")
    import tempfile
    with tempfile.TemporaryDirectory(prefix="aiv-cloudlipsync-") as td:
        raw = Path(td) / "raw.mp4"
        raw.write_bytes(raw_bytes)
        _transcode(str(raw), audio, out_mp4, ffmpeg)
    return {"frames": 0, "engine": "cloud/自费云 API 真唇形（效果对齐·费用自担）"}


# ---------------- 通道 C：百炼 VideoRetalk（原生协议） ----------------

def _run_dashscope(video: str, audio: str, out_mp4: str,
                   ffmpeg: str, tag: str, contract: Dict[str, Any],
                   api_key: str = "") -> Dict[str, Any]:
    keyv = _dashscope_key(api_key)
    if not keyv:
        raise RuntimeError("百炼云唇形未配置 Key（AIV_LIPSYNC_KEY / 唇形服务槽位，费用自担）")
    cloud_budget.authorize_for_audio(tag, "dashscope", audio)
    from ..cloud import lipsync_dashscope as ds
    res = ds.run(video, audio, keyv, timeout=timeout_sec())
    _transcode(res["raw_mp4"], audio, out_mp4, ffmpeg)
    return {"frames": 0,
            "engine": "cloud/dashscope VideoRetalk 真唇形（按秒计费·费用自担）",
            "contract": contract}


# ---------------- 通道 C2：火山 MediaKit 视频口型对齐（原生协议） ----------------

def _run_mediakit(video: str, audio: str, out_mp4: str,
                  ffmpeg: str, tag: str, contract: Dict[str, Any],
                  api_key: str = "") -> Dict[str, Any]:
    keyv = _mediakit_key(api_key)
    if not keyv:
        raise RuntimeError("MediaKit 云唇形未配置 Key（AIV_MEDIAKIT_KEY / keyring，费用自担）")
    cloud_budget.authorize_for_audio(tag, "mediakit", audio)
    from ..cloud import lipsync_mediakit as mk
    res = mk.run(video, audio, keyv, timeout=timeout_sec())
    _transcode(res["raw_mp4"], audio, out_mp4, ffmpeg)
    return {"frames": 0,
            "engine": "cloud/mediakit 视频口型对齐（按量计费·费用自担）",
            "contract": contract}


# ---------------- 通道 C3：即梦 OmniHuman 2.0（高品质档） ----------------

def _omnihuman_timeout() -> int:
    try:
        return max(600, int(os.environ.get("AIV_OMNIHUMAN_TIMEOUT", "3600")))
    except ValueError:
        return 3600


def _run_omnihuman(video: str, audio: str, out_mp4: str,
                   ffmpeg: str, tag: str, contract: Dict[str, Any]) -> Dict[str, Any]:
    from ..cloud import omnihuman
    ok, reason = omnihuman.available()
    if not ok:
        raise RuntimeError(f"OmniHuman 未就绪：{reason}")
    # 高品质档单价 0.5 元/秒，付费前按音频时长做预算预检（失败即阻断）。
    cloud_budget.authorize_for_audio(tag, "omnihuman", audio)
    res = omnihuman.run(video, audio, timeout=_omnihuman_timeout())
    _transcode(res["raw_mp4"], audio, out_mp4, ffmpeg)
    return {"frames": 0,
            "engine": "cloud/即梦 OmniHuman 2.0 数字人（0.5 元/秒·费用自担）",
            "contract": contract}


# ---------------- 云端多引擎降级链 ----------------

# 仅这些错误视为「可换引擎重试」：超时 / 限流(429) / 5xx / 网络抖动。
# 鉴权失败(401/403)、参数非法、人脸未检出等确定性错误不降级 —— 换引擎也救不了，
# 还可能静默烧别家账单。
_RETRYABLE_HINTS = ("超时", "timeout", "timed out", "timed-out", "429",
                    "rate", "limit", "限流", "throttl",
                    "500", "502", "503", "504", "http 5",
                    "connection", "网络", "temporarily", "暂时", "重试")


def _is_retryable(e: Exception) -> bool:
    msg = str(e).lower()
    return any(h in msg for h in _RETRYABLE_HINTS)


def _cloud_candidates(api_key: str = "", primary: str = "") -> List[str]:
    """云端唇形候选顺序（按各自 Key 独立解析，主引擎优先、其余兜底）。

    关键：兜底引擎用空 api_key 独立取 Key，**不吃主引擎注入的那把 Key**
    （调度器按主 provider 注入的 ctx.credentials.api_key 是别家的，直接透传
    会让兜底引擎拿错 Key → 鉴权失败）。
    """
    cands: List[str] = []
    if primary == "mediakit":
        if _mediakit_key(api_key):
            cands.append("mediakit")
        if _dashscope_key(""):
            cands.append("dashscope")
    elif primary == "dashscope":
        if _dashscope_key(api_key):
            cands.append("dashscope")
        if _mediakit_key(""):
            cands.append("mediakit")
    return cands


# ---------------- 通道 D：本地独立推理引擎 ----------------

def _run_local(video: str, audio: str, out_mp4: str,
               ffmpeg: str, tag: str, contract: Dict[str, Any]) -> Dict[str, Any]:
    if not _local_ready():
        raise RuntimeError("本地推理引擎未就位（独立 venv / 推理脚本缺失）")
    import tempfile
    bs = contract.get("batch_size") or _default_batch_size()
    # 贴回策略：只替换嘴部（BiSeNet mouth 11/12/13），腮部/下颌/鼻下皮肤
    # 一律保留原片；再用 LAB 色彩匹配把生成块色阶对齐原片，消除嘴周那圈
    # 「雾」。锐化只在贴回区内生效，高清素材给到 0.8、低清 0.65。
    _w, _h, _ = _src_spec(video)
    _short = min(_w, _h) if _w and _h else 0
    _hd = _short >= 700
    _sharp_def = "0.8" if _hd else "0.65"
    _detail_def = "0"
    _blend_def = "0.35"
    with local_inference_lock("本地唇形"):
        with tempfile.TemporaryDirectory(prefix="aiv-locallipsync-") as td:
            frames = str(Path(td) / "frames")
            raw = str(Path(td) / "raw.mp4")
            engine = local_engine()
            if engine == "latentsync":
                # 主引擎：潜空间扩散 + 时序层，256 对齐人脸重建下半脸，
                # 官方 1.5 版 8GB 显存可跑（OOM 时脚本内部自动关 CFG 重试）。
                cmd = [_local_python(), _latentsync_script(),
                       "--video_path", video, "--audio_path", audio,
                       "--out_mp4", raw, "--tmp_dir", td,
                       "--models_dir", _models_local(),
                       "--inference_steps",
                       (os.environ.get("AIV_LATENTSYNC_STEPS") or "24").strip(),
                       "--guidance_scale",
                       (os.environ.get("AIV_LATENTSYNC_GUIDANCE") or "2.0").strip(),
                       "--ffmpeg", ffmpeg or "ffmpeg"]
            else:
                cmd = [_local_python(), _local_script(),
                       "--video_path", video, "--audio_path", audio,
                       "--out_mp4", raw, "--result_dir", frames, "--tmp_dir", td,
                       "--models_dir", _models_local(),
                       # margin 只补一点点下巴（16 会让 256 块里嘴占比更小、更糊）。
                       "--parsing_mode", (os.environ.get("AIV_LIPSYNC_PARSING") or "mouth").strip(),
                       "--extra_margin", (os.environ.get("AIV_LIPSYNC_MARGIN") or "8").strip(),
                       "--sharp_amount", (os.environ.get("AIV_LIPSYNC_SHARP") or _sharp_def).strip(),
                       # 细节回贴默认关：原帧闭合唇形的高频叠进张开的嘴会出重影。
                       "--detail_gain", (os.environ.get("AIV_LIPSYNC_DETAIL") or _detail_def).strip(),
                       # GFPGAN 兜底增强：只增强人脸区（对齐修复 + 掩膜羽化贴回），
                       # 补 256 贴回区丢掉的皮肤/睫毛/牙齿高频；权重缺失自动按 none 处理。
                       "--enhancer", (os.environ.get("AIV_LIPSYNC_ENHANCER") or "gfpgan").strip(),
                       "--enhancer_blend",
                       (os.environ.get("AIV_LIPSYNC_ENHANCER_BLEND") or _blend_def).strip(),
                       "--ffmpeg", ffmpeg or "ffmpeg",
                       "--use_float16", "--batch_size", str(bs)]
            # 发行包用自带 CPython + 独立依赖目录：PYTHONPATH 注入推理依赖，
            # 既不复制解释器，也不污染 server 运行时的依赖树。
            _env = os.environ.copy()
            _deps = _local_deps()
            if Path(_deps).is_dir():
                _env["PYTHONPATH"] = (_deps + os.pathsep + _env["PYTHONPATH"]
                                      if _env.get("PYTHONPATH") else _deps)
            r = subprocess.run(cmd, capture_output=True, text=True,
                               encoding="utf-8", errors="replace",
                               env=_env,
                               timeout=_local_timeout_sec())
            if r.returncode != 0 or not Path(raw).is_file():
                raise RuntimeError(
                    f"本地推理引擎失败（{engine}）：{(r.stderr or r.stdout or '')[-500:]}")
            # 音画时移补偿：MuseTalk v1.5 实测与真人原片差 1 帧（≈33ms），
            # 不需要额外推后音轨（历史 133ms 补偿是给旧引擎的，已取消默认值）。
            # 仍需微调时用 AIV_LIPSYNC_V_DELAY 显式指定。
            _ad = float(os.environ.get("AIV_LIPSYNC_V_DELAY", "0") or 0)
            _transcode(raw, audio, out_mp4, ffmpeg, a_delay=_ad)
    eng = ("local/LatentSync 1.5 潜扩散真唇形（独立推理引擎·离线）"
           if engine == "latentsync"
           else "local/本地开源权重真唇形（独立推理引擎·离线）")
    return {"frames": 0, "engine": eng, "contract": contract}


# ---------------- 统一入口（对外签名不变） ----------------
def run(*, video_path: str, audio_path: str, out_mp4: str,
        ffmpeg: str, job_tag: str = "",
        lip_type: str = "sync", use_super_resolution: bool = False,
        use_action_generalization: bool = False, batch_size: Optional[int] = None,
        meta_human_name: str = "", template_info: Optional[Dict[str, Any]] = None,
        api_key: str = "", provider_override: str = "") -> Dict[str, Any]:
    """真唇形合成，返回与 _photo_composite 同形的 info dict。

    出站表现力字段按 4.0 同款契约（LipSyncPro 同类）组装：``type / audio_file /
    meta_human_name / use_super_resolution / use_action_generalization /
    batch_size / template_info``，先经 ``core_modules`` 校验再发送。

    ``api_key``：可选，调度器注入的 ``ctx['credentials'].api_key``；云端版透传后
    无需再依赖环境变量/keyring 也能走百炼 VideoRetalk。

    失败一律抛 RuntimeError，由 avatar.py 捕获后回落静态底片（绝不卡死）。
    """
    global _last_error
    _last_error = ""
    p = provider(api_key, provider_override)
    if not p:
        raise RuntimeError("真唇形未启用（未配置 AIV_LIPSYNC_URL / AIV_SELF_LIPSYNC_URL）")
    if not Path(video_path).is_file():
        raise RuntimeError(f"形象视频不存在：{video_path}")
    if not Path(audio_path).is_file():
        raise RuntimeError(f"配音音频不存在：{audio_path}")

    # 4.0 同款契约：形象名缺省回退形象视频文件名；批大小未显式指定时走适配器环境默认。
    name = (meta_human_name or "").strip() or Path(video_path).stem
    contract = _cm.build_lipsync_payload(
        audio_file=Path(audio_path).name, meta_human_name=name,
        lip_type=lip_type, use_super_resolution=use_super_resolution,
        use_action_generalization=use_action_generalization,
        batch_size=batch_size if batch_size is not None else _default_batch_size(),
        template_info=template_info)
    _cm.validate_lipsync_payload(contract)

    tag = re.sub(r"[^A-Za-z0-9_-]", "", job_tag or "")[:24] or str(int(time.time()))
    t0 = time.time()
    # 云端多引擎降级：主引擎失败且为「可回落错误」（超时/限流/5xx/网络）时，
    # 自动切兜底引擎；鉴权失败/参数非法/人脸未检出等确定性错误不降级（换引擎也
    # 救不了，且会静默烧别家账单）。单候选（comfy/local/api 或仅一个云 Key）
    # 行为与历史逐字一致。
    primary = p
    candidates = (_cloud_candidates(api_key, primary=primary)
                  if p in ("mediakit", "dashscope") else [p])
    info: Optional[Dict[str, Any]] = None
    last_exc: Optional[Exception] = None
    for cand in candidates:
        try:
            # 只把调度器注入的 api_key 喂给主引擎；兜底引擎传空串，令其从自己的
            # 来源（env/keyring）独立取 Key —— 避免跨厂商 Key 污染（见 provider()）。
            run_key = api_key if cand == primary else ""
            if cand == "comfy":
                info = _run_comfy(video_path, audio_path, out_mp4, ffmpeg, tag, contract)
            elif cand == "mediakit":
                info = _run_mediakit(video_path, audio_path, out_mp4, ffmpeg, tag,
                                     contract, api_key=run_key)
            elif cand == "dashscope":
                info = _run_dashscope(video_path, audio_path, out_mp4, ffmpeg, tag,
                                      contract, api_key=run_key)
            elif cand == "omnihuman":
                info = _run_omnihuman(video_path, audio_path, out_mp4, ffmpeg, tag,
                                      contract)
            elif cand == "local":
                info = _run_local(video_path, audio_path, out_mp4, ffmpeg, tag, contract)
            else:
                info = _run_api(video_path, audio_path, out_mp4, ffmpeg, tag, contract)
            p = cand  # 记录实际跑通的引擎，供返回 provider/network 字段
            break
        except cloud_budget.CloudBudgetError:
            raise
        except Exception as e:
            last_exc = e
            _set_err(e)
            if len(candidates) <= 1 or not _is_retryable(e):
                break
            continue
    if info is None:
        e = last_exc or RuntimeError("真唇形通道未启用")
        # 对外契约：失败一律抛 RuntimeError，由 avatar.py 捕获后回落 photo 静态
        # 底片，绝不把 urllib / ffmpeg 等底层异常泄漏到编排层，也绝不卡死。
        if isinstance(e, RuntimeError):
            # 这里已脱离 except 上下文，必须显式 raise e；
            # 裸 raise 会变成「No active exception to reraise」并掩盖真实原因。
            raise e
        raise RuntimeError(f"真唇形通道异常：{type(e).__name__}: {e}") from e

    size = Path(out_mp4).stat().st_size
    if size < 10_000:
        raise RuntimeError(f"成片异常小（{size} B）")
    # 牙齿时域稳定：唇形引擎逐帧独立重建嘴部，牙齿亮度/轮廓帧间漂移，
    # 播放时像「牙齿一直在变」。后处理只动牙齿候选像素，失败则保留原片。
    try:
        from . import video_stab
        _stab = str(Path(out_mp4).with_name("stab.mp4"))
        if video_stab.stabilize(str(out_mp4), _stab, ffmpeg):
            os.replace(_stab, out_mp4)
            info["teeth_stabilized"] = True
    except Exception as e:  # 稳定失败绝不影响已出片
        _set_err(e)
    return {"engine": info["engine"],
            "provider": p,
            "frames": info.get("frames", 0),
            "network": p in ("api", "dashscope", "mediakit", "omnihuman"),
            "duration": round(_duration_of(out_mp4, ffmpeg), 1),
            "elapsed_sec": round(time.time() - t0, 1),
            "teeth_stabilized": bool(info.get("teeth_stabilized")),
            "expressivity": contract}
