"""声音克隆 · 可插拔适配层（ADR-0125，纯标准库，零配置无副作用）。

与 ``self_lipsync.py`` 三通道同构：产品整包不含任何权重、不依赖任何本机
绝对路径，音色作为「动态组成元素」按 voice_id 运行时解析参考音频。

三通道（由环境变量显式开启，零配置恒 off、逐字零回归）：
  1) off    —— 未配置 AIV_TTS_CLONE_URL，enabled()=False，现有 tts.py 链路不变
  2) local  —— 客户自部署开源权重服务（Apache-2.0 等宽松许可的零样本
              克隆模型），地址由 AIV_TTS_CLONE_URL 指定；产品不预设端口
  3) api    —— 客户自费云 API（效果对齐、费用自担），标准 REST + Bearer Key，
              地址 / Key 全由客户配置，产品不绑定厂商

标准 REST 契约（POST {base}/v1/tts/clone）：
  headers: Authorization: Bearer {key}   (仅 api)
  body: {"text":..., "ref_audio_b64":..., "ref_text":..., "language":"Chinese",
         "job_tag":..., "voice_id":...}
  200 {"wav_b64":...} 或 {"wav_url":...}      同步直返
  202 {"job_id":...}                          异步
  GET {base}/v1/tts/clone/{job_id} → {"status":"succeeded","wav_b64"/"wav_url":...}

任何失败统一包装 RuntimeError，由 tts.py 回落现有兜底，绝不卡死、绝不伪造。
"""
from __future__ import annotations

import base64
import json
import os
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional

from . import core_modules as _cm
from .local_lock import local_inference_lock, LocalBusyError  # noqa: F401

_LAST_ERROR: str = ""


# ---------------- 通道 D：本地独立推理引擎（Qwen3-TTS 等价，子进程隔离） ----------------
# 主后端进程不内嵌 torch/重型推理依赖；本地引擎跑在独立 venv 子进程里，适配器只做
# 路径解析 + 子进程调用 + 统一规格转码。路径优先级：环境变量覆盖 > 包内相对目录。
# 工程版/零配置客户包下包内目录不存在 → enabled()=False，行为逐字不变。

def _pkg_root() -> Path:
    """包根目录：adapters/local/<本文件> → adapters → server → 包根。"""
    return Path(__file__).resolve().parents[3]


def _local_python() -> str:
    return (os.environ.get("AIV_LOCAL_TTS_PYTHON", "").strip()
            or str(_pkg_root() / "runtime-tts" / "Scripts" / "python.exe"))


def _local_script() -> str:
    return (os.environ.get("AIV_LOCAL_TTS_SCRIPT", "").strip()
            or str(_pkg_root() / "src" / "run_local_tts.py"))


def _models_local() -> str:
    """本地权重目录（唇形 + 克隆 TTS 共用根）。"""
    return (os.environ.get("AIV_MODELS_LOCAL", "").strip()
            or str(_pkg_root() / "models-local"))


def _tts_model_dir() -> str:
    """克隆 TTS 模型目录（脚本内再定位 snapshot 子目录）。"""
    return (os.environ.get("AIV_TTS_MODEL_DIR", "").strip()
            or str(Path(_models_local()) / "qwen3tts-0.6b-base"))


def _local_ready() -> bool:
    """本地引擎就位判定：独立 venv python、推理脚本、本地权重目录都存在。"""
    try:
        return (Path(_local_python()).is_file()
                and Path(_local_script()).is_file()
                and Path(_models_local()).is_dir())
    except Exception:
        return False


def local_ready() -> bool:
    """本地引擎就位判定（公开，供快照 / 前端读取）。"""
    return _local_ready()


def model_installed() -> bool:
    """本地权重是否已下载就位（TTS 模型目录存在且含模型文件）。"""
    try:
        root = Path(_tts_model_dir())
        if not root.is_dir():
            return False
        for ext in (".pth", ".safetensors", ".bin", ".onnx"):
            if any(root.rglob(f"*{ext}")):
                return True
        return False
    except Exception:
        return False


def _set_err(e: Exception) -> None:
    global _LAST_ERROR
    _LAST_ERROR = f"{type(e).__name__}: {str(e)[:300]}"


def last_error() -> str:
    return _LAST_ERROR


def _svc() -> Dict[str, str]:
    """加密密钥槽位兜底（环境变量优先）。读取失败返回空 dict，不阻断链路。"""
    try:
        from license import keyring
        return keyring.get_service(keyring.SVC_CLONE_TTS)
    except Exception:
        return {"base_url": "", "key": "", "provider": ""}


def _url() -> str:
    return (os.environ.get("AIV_TTS_CLONE_URL", "").strip()
            or os.environ.get("AIV_TTS_CLONE_BASE", "").strip()
            or _svc()["base_url"]).rstrip("/")


def _key() -> str:
    return (os.environ.get("AIV_TTS_CLONE_KEY", "").strip()
            or _svc()["key"])


def base_url() -> str:
    return _url()


def provider() -> str:
    """''（不启用）| 'local-engine' | 'local' | 'api'。

    local-engine：本地独立推理引擎（子进程直调，不走 HTTP）；local/api 为既有
    REST 通道。AIV_TTS_CLONE_PROVIDER=off 可显式关闭。
    """
    p = (os.environ.get("AIV_TTS_CLONE_PROVIDER", "").strip().lower()
         or _svc()["provider"].lower())
    if p == "off":
        return ""
    if p == "local-engine":
        return "local-engine" if _local_ready() else ""
    if not _url():
        return ""
    if p in ("local", "api"):
        return p
    return "api" if _key() else "local"


def enabled() -> bool:
    return bool(provider())


def _headers() -> Dict[str, str]:
    h: Dict[str, str] = {"Content-Type": "application/json"}
    if provider() == "api" and _key():
        h["Authorization"] = "Bearer " + _key()
    return h


def _timeout() -> float:
    try:
        return max(30.0, float(os.environ.get("AIV_TTS_CLONE_TIMEOUT", "600")))
    except ValueError:
        return 600.0


def _local_timeout() -> float:
    """本地引擎超时（ADR-0138 决策 5：8GB 长超时，与云通道解耦）。

    本地 TTS 峰值显存约 2.17GB；默认放宽到 30 分钟，可由
    ``AIV_LOCAL_TTS_TIMEOUT`` 覆盖。超时由编排层如实 degraded 回落。
    """
    try:
        return max(300.0, float(os.environ.get("AIV_LOCAL_TTS_TIMEOUT", "1800")))
    except ValueError:
        return 1800.0


def _http(url: str, payload: Optional[dict] = None,
          timeout: Optional[float] = None, method: str = "POST") -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers=_headers() if data else _headers())
    with urllib.request.urlopen(req, timeout=timeout or _timeout()) as r:
        raw = r.read()
    if not raw:
        return {}
    return json.loads(raw.decode("utf-8", "replace"))


def online(timeout: float = 3.0) -> bool:
    p = provider()
    if not p:
        return False
    if p == "local-engine":
        return _local_ready()
    if not _url():
        return False
    try:
        with urllib.request.urlopen(_url() + "/health", timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def _b64_of(path: str) -> str:
    return base64.b64encode(Path(path).read_bytes()).decode("ascii")


def _fetch_wav_b64(info: dict, timeout: float) -> bytes:
    """从同步直返或异步轮询结果里取 wav 字节。"""
    b64 = info.get("wav_b64")
    if b64:
        return base64.b64decode(b64)
    url = info.get("wav_url")
    if url:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return r.read()
    jid = info.get("job_id")
    if not jid:
        raise RuntimeError("克隆服务响应缺少 wav_b64 / wav_url / job_id")
    deadline = time.time() + timeout
    endpoint = _url() + "/v1/tts/clone/" + str(jid)
    while time.time() < deadline:
        try:
            st = _http(endpoint, method="GET", timeout=30.0)
        except Exception as e:
            raise RuntimeError(f"克隆任务轮询失败：{e}")
        status = str(st.get("status") or "")
        if status == "succeeded":
            return _fetch_wav_b64(st, 60.0)
        if status in ("failed", "error"):
            raise RuntimeError(f"克隆任务失败：{st.get('error') or status}")
        time.sleep(1.5)
    raise RuntimeError("克隆任务超时")


def _prepare_ref_wav(ref_audio: str, out_wav: str, ffmpeg: str) -> str:
    """非 wav 参考音频先转成 24kHz mono wav（Qwen3 内部 soundfile 不直读 m4a/aac）。

    已是 wav 原样返回；无 ffmpeg 时抛错，不把不支持格式带进引擎。
    """
    ref = Path(ref_audio)
    if ref.suffix.lower() == ".wav":
        return str(ref)
    if not ffmpeg:
        raise RuntimeError("参考音频非 wav，且未提供 ffmpeg 无法转码")
    conv = Path(out_wav).parent / (ref.stem + "_ref.wav")
    conv.parent.mkdir(parents=True, exist_ok=True)
    rc = subprocess.run(
        [ffmpeg, "-y", "-v", "error", "-i", str(ref),
         "-ar", "24000", "-ac", "1", "-c:a", "pcm_s16le", str(conv)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=120)
    if rc.returncode != 0:
        raise RuntimeError(f"参考音频转码失败：{(rc.stderr or '')[:200]}")
    return str(conv)


def _run_local_engine(*, text: str, ref_audio: str, out_wav: str,
                      ffmpeg: str, ref_text: str, language: str,
                      voice_id: str, job_tag: str,
                      contract: Dict[str, Any]) -> Dict[str, Any]:
    """子进程直调本地 Qwen3-TTS 独立 venv，产出统一 24kHz mono s16le wav。"""
    if not _local_ready():
        raise RuntimeError("本地克隆引擎未就位（独立 venv / 推理脚本缺失）")
    ref_wav = _prepare_ref_wav(ref_audio, out_wav, ffmpeg)
    with local_inference_lock("本地声音克隆"):
        cmd = [_local_python(), _local_script(),
               "--ref", ref_wav, "--text", text, "--out", out_wav,
               "--model_dir", _tts_model_dir(),
               "--language", language]
        if ref_text and ref_text.strip():
            cmd += ["--ref-text", ref_text.strip()]
        t0 = time.time()
        r = subprocess.run(cmd, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=_local_timeout())
        if r.returncode != 0 or not Path(out_wav).is_file():
            raise RuntimeError(
                f"本地克隆引擎失败：{(r.stderr or r.stdout or '')[-500:]}")
        # 统一 16-bit PCM 24kHz mono wav，供下游 editor / avatar 稳定读取
        if ffmpeg:
            tmp = str(out_wav) + ".raw"
            Path(tmp).write_bytes(Path(out_wav).read_bytes())
            rc = subprocess.run(
                [ffmpeg, "-y", "-v", "error", "-i", tmp,
                 "-ar", "24000", "-ac", "1", "-c:a", "pcm_s16le", str(out_wav)],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=120)
            try:
                Path(tmp).unlink()
            except OSError:
                pass
            if rc.returncode != 0:
                raise RuntimeError(f"音频转码失败：{(rc.stderr or '')[:200]}")
        size = Path(out_wav).stat().st_size
        if size < 1024:
            raise RuntimeError(f"本地克隆返回音频过小（{size} B）")
        return {
            "engine": "local/本地开源权重声音克隆（独立推理引擎·离线）",
            "engine_source": "local",
            "network": False,
            "provider": "local-engine",
            "voice_id": voice_id,
            "ref_audio": Path(ref_audio).name,
            "voice_clone_supported": True,
            "vocal_expressivity": {
                "emotion": contract["emo"], "tts_type": contract["tts_type"],
                "speed": contract["speed"], "pause1": 0.0, "pause2": 0.0,
                "voice_clone_supported": True, "emotion_supported": False,
            },
            "elapsed_sec": round(time.time() - t0, 1),
            "bytes": size,
        }


def run(*, text: str, ref_audio: str, out_wav: str, ffmpeg: str = "",
        ref_text: str = "", language: str = "Chinese",
        voice_id: str = "", job_tag: str = "",
        emo: str = "", tts_type: str = "direct", speed: float = 1.0,
        pause1: float = 0.0, pause2: float = 0.0) -> Dict[str, Any]:
    """按参考音频克隆音色合成 text，写 out_wav，返回如实登记信息。

    出站表现力字段按 4.0 同款契约（IndexTTS-2.0）组装：``emo / tts_type /
    speed / pause{1,2}``，先经 ``core_modules`` 校验再发送。

    失败一律 RuntimeError（含服务不在线 / 无 Key / 返回异常），由 tts.py 回落。
    """
    p = provider()
    if not p:
        raise RuntimeError("声音克隆未启用（未配置 AIV_TTS_CLONE_URL）")
    if not text.strip():
        raise RuntimeError("克隆合成文本为空")
    if not ref_audio or not Path(ref_audio).is_file():
        raise RuntimeError(f"参考音频不存在：{ref_audio}")
    if p == "api" and not _key():
        raise RuntimeError("云 API 未配置 AIV_TTS_CLONE_KEY（费用自担，Key 由客户提供）")
    # 4.0 同款契约：字段名 / 默认值 / 约束由 core_modules 收口，非法即大声报错。
    contract = _cm.build_tts_payload(
        text=text, emo=emo, tts_type=tts_type, speed=speed,
        prompt_audio=Path(ref_audio).name, pause1=pause1, pause2=pause2)
    _cm.validate_tts_payload(contract)
    t0 = time.time()
    try:
        if p == "local-engine":
            return _run_local_engine(
                text=text, ref_audio=ref_audio, out_wav=out_wav, ffmpeg=ffmpeg,
                ref_text=ref_text, language=language, voice_id=voice_id,
                job_tag=job_tag, contract=contract)
        body = {
            "text": text,
            "ref_audio_b64": _b64_of(ref_audio),
            "ref_text": ref_text,
            "language": language,
            "voice_id": voice_id,
            "job_tag": job_tag,
            # 4.0 同款表现力字段（契约对齐 IndexTTS-2.0）
            "emo": contract["emo"],
            "tts_type": contract["tts_type"],
            "speed": contract["speed"],
            "pause": contract["pause"],
        }
        info = _http(_url() + "/v1/tts/clone", body, timeout=_timeout())
        wav = _fetch_wav_b64(info, _timeout())
        if len(wav) < 1024:
            raise RuntimeError(f"克隆服务返回音频过小（{len(wav)} B）")
        Path(out_wav).parent.mkdir(parents=True, exist_ok=True)
        Path(out_wav).write_bytes(wav)
        # 统一转 16-bit PCM wav，供下游 editor / avatar 稳定读取
        if ffmpeg:
            import subprocess
            tmp = str(out_wav) + ".raw"
            Path(tmp).write_bytes(wav)
            r = subprocess.run(
                [ffmpeg, "-y", "-v", "error", "-i", tmp,
                 "-ar", "24000", "-ac", "1", "-c:a", "pcm_s16le", str(out_wav)],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=120)
            try:
                Path(tmp).unlink()
            except OSError:
                pass
            if r.returncode != 0:
                raise RuntimeError(f"音频转码失败：{(r.stderr or '')[:200]}")
        return {
            "engine": info.get("engine") or ("自建/开源权重声音克隆"
                                             if p == "local" else "云 API 声音克隆"),
            "engine_source": "local" if p == "local" else "online",
            "network": p == "api",
            "provider": p,
            "voice_id": voice_id,
            "ref_audio": Path(ref_audio).name,
            "voice_clone_supported": True,
            "vocal_expressivity": {
                "emotion": emo, "tts_type": tts_type, "speed": speed,
                "pause1": pause1, "pause2": pause2,
                "voice_clone_supported": True,
                "emotion_supported": False,
            },
            "elapsed_sec": round(time.time() - t0, 1),
            "bytes": Path(out_wav).stat().st_size,
        }
    except RuntimeError:
        raise
    except (urllib.error.URLError, OSError, ValueError, KeyError) as e:
        _set_err(e)
        raise RuntimeError(f"声音克隆服务不可用（{type(e).__name__}: {str(e)[:180]}）")
    except Exception as e:
        _set_err(e)
        raise RuntimeError(f"声音克隆失败（{type(e).__name__}: {str(e)[:180]}）")
