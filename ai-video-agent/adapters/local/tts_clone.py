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
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional

from . import core_modules as _cm

_LAST_ERROR: str = ""


def _set_err(e: Exception) -> None:
    global _LAST_ERROR
    _LAST_ERROR = f"{type(e).__name__}: {str(e)[:300]}"


def last_error() -> str:
    return _LAST_ERROR


def _url() -> str:
    return (os.environ.get("AIV_TTS_CLONE_URL", "").strip()
            or os.environ.get("AIV_TTS_CLONE_BASE", "").strip()).rstrip("/")


def _key() -> str:
    return os.environ.get("AIV_TTS_CLONE_KEY", "").strip()


def base_url() -> str:
    return _url()


def provider() -> str:
    """''（不启用）| 'local' | 'api'。AIV_TTS_CLONE_PROVIDER=off 可显式关闭。"""
    if not _url():
        return ""
    p = os.environ.get("AIV_TTS_CLONE_PROVIDER", "").strip().lower()
    if p == "off":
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
