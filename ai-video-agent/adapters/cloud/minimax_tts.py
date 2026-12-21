"""MiniMax 云 TTS 适配器（T2A 同步合成 + 声音复刻）。

原生协议（开放平台，2026-12 取证）：
  1. 上传参考音频  ``POST {base}/v1/files/upload``  multipart，purpose=voice_clone
     -> ``file.file_id``
  2. 声音复刻      ``POST {base}/v1/voice_clone``  以 file_id 复刻音色，得到可复用
     的 ``voice_id``；按样本指纹缓存复用，避免重复复刻占账号配额
  3. 同步合成      ``POST {base}/v1/t2a_v2``  voice_setting{voice_id,speed,vol,
     pitch,emotion} + audio_setting{sample_rate,bitrate,format,channel}，返回
     ``data.audio``（hex 编码音频）

鉴权：``Authorization: Bearer <key>``。Key 来源对齐既有 BYOK：
  ① scheduler 注入的 ``ctx['credentials']['api_key']``
  ② keystore 中 ``api_key.minimax``
两项都没有 → 显式抛 CloudError，由调用方回落本地兜底，绝不伪造云产物。

纯标准库 urllib，主后端不装重依赖；音频统一转 24kHz / mono / pcm_s16le WAV。
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import subprocess
import tempfile
import time
import uuid
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional

from ..contracts.model import Artifacts, Error, Files, Metadata

PROVIDER = "minimax"
BASE_DEFAULT = "https://api.minimax.cn"
TTS_MODEL_DEFAULT = "speech-2.8-hd"
CLONE_TRIAL_MODEL = "speech-02-hd"
# 无参考音频时回落的系统音色（御姐女声），不冒充复刻
FALLBACK_VOICE = "female-yujie"

# MiniMax 情感枚举（neutral/happy/sad/angry/fearful/disgusted/surprised/serious）
_EMOTION_MAP = {
    "中性": "neutral", "neutral": "neutral", "平静": "neutral", "正常": "neutral",
    "开心": "happy", "快乐": "happy", "happy": "happy", "高兴": "happy",
    "悲伤": "sad", "难过": "sad", "伤心": "sad", "sad": "sad",
    "愤怒": "angry", "生气": "angry", "angry": "angry",
    "惊讶": "surprised", "surprised": "surprised",
    "恐惧": "fearful", "害怕": "fearful", "fearful": "fearful",
    "厌恶": "disgusted", "disgusted": "disgusted",
    "严肃": "serious", "serious": "serious",
}


class CloudError(RuntimeError):
    """MiniMax 不可用 / 返回异常；调用方据此显式回落，绝不冒充云产物。"""


def _base() -> str:
    return (os.environ.get("AIV_MINIMAX_BASE", "").strip() or BASE_DEFAULT).rstrip("/")


def _tts_model() -> str:
    return os.environ.get("AIV_MINIMAX_TTS_MODEL", "").strip() or TTS_MODEL_DEFAULT


def _now() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _key(ctx: Optional[dict] = None) -> str:
    c = (ctx or {}).get("credentials") or {}
    # 只接受明确标注为 minimax 的注入 Key：scheduler 按 resolver 选中的 provider
    # 注入 Key，tts 阶段 resolver 默认 dashscope → 注入的是百炼 Key；若不校验
    # provider 就用，会把百炼 Key 投给 MiniMax → 401（跨厂商 Key 污染，与唇形
    # self_lipsync 同源）。未标注 / 标注别家时回落 keyring 独立取 minimax Key。
    if str(c.get("provider") or "").lower() == PROVIDER:
        k = str(c.get("api_key") or "").strip()
        if k:
            return k
    # 服务器（saas）部署时凭证经 .env 注入：keystore 用机器码派生密钥，
    # 换机部署无法解密旧库，环境变量是唯一可复现的配置来源。
    env = os.environ.get("AIV_MINIMAX_KEY", "").strip()
    if env:
        return env
    try:
        from license import keyring
        k = str(keyring.get_api_key(PROVIDER) or "").strip()
    except Exception:
        k = ""
    return k


def _ffmpeg() -> str:
    try:
        from adapters.local import engines
        return engines.DEFAULT_FFMPEG
    except Exception:
        return "ffmpeg"


def _http_json(url: str, payload: Optional[dict], key: str,
               timeout: int = 240, method: str = "POST") -> dict:
    data = (json.dumps(payload, ensure_ascii=False).encode("utf-8")
            if payload is not None else None)
    headers = {"Authorization": "Bearer " + key, "Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        detail = e.read(1200).decode("utf-8", "replace")
        raise CloudError(f"HTTP {e.code}: {detail[:500]}") from e
    except Exception as e:
        raise CloudError(f"{type(e).__name__}: {str(e)[:300]}") from e
    if not raw:
        return {}
    try:
        return json.loads(raw.decode("utf-8", "replace"))
    except Exception as e:
        raise CloudError(f"响应不是 JSON: {raw[:200]!r}") from e


def _upload_ref(ref_bytes: bytes, key: str) -> str:
    """上传参考音频，返回 file_id。"""
    boundary = "----aivminimax"
    ct = f"multipart/form-data; boundary={boundary}"
    body = b""
    body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"purpose\"\r\n\r\n"
             f"voice_clone\r\n").encode("utf-8")
    body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; "
             f"filename=\"ref.wav\"\r\nContent-Type: audio/wav\r\n\r\n").encode("utf-8")
    body += ref_bytes + b"\r\n"
    body += f"--{boundary}--\r\n".encode("utf-8")
    url = _base() + "/v1/files/upload"
    req = urllib.request.Request(url, data=body, method="POST",
                                 headers={"Authorization": "Bearer " + key,
                                          "Content-Type": ct})
    try:
        with urllib.request.urlopen(req, timeout=240) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        detail = e.read(1200).decode("utf-8", "replace")
        raise CloudError(f"上传参考音频 HTTP {e.code}: {detail[:500]}") from e
    except Exception as e:
        raise CloudError(f"上传参考音频失败: {type(e).__name__}: {str(e)[:200]}") from e
    try:
        d = json.loads(raw.decode("utf-8", "replace"))
    except Exception as e:
        raise CloudError(f"上传响应不是 JSON: {raw[:200]!r}") from e
    file_id = (d.get("file") or {}).get("file_id")
    if file_id is None:
        # 兼容部分版本把 file_id 平铺在顶层
        file_id = d.get("file_id")
    if file_id is None:
        raise CloudError(f"上传未返回 file_id: {json.dumps(d, ensure_ascii=False)[:300]}")
    return int(file_id)


# ---- 复刻音色缓存（样本指纹 -> voice_id），与百炼缓存分厂商键 ----

def _cache_path() -> Path:
    try:
        from app import config
        return config.DATA_DIR / "voice_clone_cache.json"
    except Exception:
        return Path(tempfile.gettempdir()) / "aiv_voice_clone_cache.json"


def _load_cache() -> dict:
    try:
        return json.loads(_cache_path().read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_cache(c: dict) -> None:
    try:
        p = _cache_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(c, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def _stretch_clone_ref(ref_bytes: bytes) -> bytes:
    """复刻音频需 ≥10s；样本不足时真人声循环拼接至约 12s（不改变音色）。

    长样本原样返回；拼接失败则退回原始字节，由复刻接口按规范判定。
    """
    min_sec, target_sec = 10.0, 12.0
    tmp = tempfile.mkdtemp(prefix="aiv-mm-ref-")
    src = Path(tmp) / "in.wav"
    src.write_bytes(ref_bytes)
    try:
        import wave
        with wave.open(str(src), "rb") as w:
            dur = w.getnframes() / float(w.getframerate() or 24000)
    except Exception:
        dur = 0.0
    if dur >= min_sec:
        return ref_bytes
    loop = max(1, int(target_sec // dur) if dur > 0 else 5)
    out = Path(tmp) / "ref.wav"
    r = subprocess.run(
        [_ffmpeg(), "-y", "-v", "error", "-stream_loop", str(loop), "-i", str(src),
         "-ac", "1", "-ar", "24000", "-c:a", "pcm_s16le", str(out)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    if r.returncode != 0 or not out.is_file():
        return ref_bytes
    return out.read_bytes()


def _enroll_voice(ref_bytes: bytes, voice_id_hint: str, key: str,
                  trial_text: str) -> Dict[str, Any]:
    """上传参考音频 → 复刻音色，返回 {voice_id, cached, source_bytes}。"""
    fp = hashlib.sha256(ref_bytes).hexdigest()[:24]
    ck = f"minimax:{fp}"
    cache = _load_cache()
    hit = cache.get(ck) or {}
    if hit.get("voice_id"):
        return {"voice_id": hit["voice_id"], "cached": True,
                "source_bytes": len(ref_bytes)}

    upload_bytes = _stretch_clone_ref(ref_bytes)
    file_id = _upload_ref(upload_bytes, key)
    # 复刻 voice_id：合法前缀字母、长度 8-256；指纹派生 + 唯一后缀，避免后端残留占用导致重复克隆
    cloned_vid = "aiv" + fp + "-" + uuid.uuid4().hex[:10]
    # 官方契约：顶层 file_id（复刻音频 file_id）+ voice_id（自定义复用音色）。
    # clone_prompt 为可选增强（示例音频 + 对应文本），当前无样本文本故不接。
    payload = {
        "file_id": file_id,
        "voice_id": cloned_vid,
        "text": trial_text[:60],
        "model": _tts_model(),
        "need_noise_reduction": True,
        "need_volume_normalization": True,
    }
    d = _http_json(_base() + "/v1/voice_clone", payload, key, timeout=240)
    base = d.get("base_resp") or {}
    code = int(base.get("status_code") or 0)
    if code not in (0, 1000):
        raise CloudError(f"复刻音色失败: {base.get('status_msg') or code}")
    # 复刻音色即请求中自定义的 voice_id（后端按此注册并复用）；响应 demo_audio 为试听链接。
    voice_id = cloned_vid
    cache[ck] = {"voice_id": voice_id, "source": voice_id_hint,
                 "created_at": time.strftime("%Y-%m-%d %H:%M:%S")}
    _save_cache(cache)
    return {"voice_id": voice_id, "cached": False,
            "source_bytes": len(ref_bytes)}


def _emotion(emo: str) -> str:
    return _EMOTION_MAP.get(str(emo or "").strip().lower(), "neutral")


def _ref_path(ctx: dict) -> tuple:
    """复用本地 TTS 的参考音频解析：内置 voices/voice_samples + 上传 state。

    返回 (abs_path, name)；无参考音频返回 ("", "")。
    """
    try:
        from ..local import tts as local_tts
        path, name, _folder = local_tts._resolve_ref_path(ctx)
        return str(path or ""), str(name or "")
    except Exception:
        return "", ""


def synthesize(text: str, ctx: dict, out_wav: str) -> Dict[str, Any]:
    """MiniMax 真合成，写 WAV 到 out_wav。返回如实登记信息；失败抛 CloudError。"""
    if not str(text or "").strip():
        raise CloudError("MiniMax TTS 文本为空")
    key = _key(ctx)
    if not key:
        raise CloudError("未配置 MiniMax API Key（BYOK）")

    params = ctx.get("params") or {}
    # MiniMax 的合法区间：speed 0.5–2.0、vol 0–10、pitch -12–12；越界会被
    # 直接判 400，旧项目里存下的越界值不能把整条片子卡死。
    speed = max(0.5, min(2.0, float(params.get("tts_speed") or params.get("speed") or 1.0)))
    vol = max(0.0, min(10.0, float(params.get("tts_volume") or params.get("volume") or 1.0)))
    pitch = max(-12, min(12, int(float(params.get("tts_pitch") or 0))))
    emo = str(params.get("tts_emotion") or params.get("emotion") or "")

    ref_path, ref_name = _ref_path(ctx)
    # 声音库里直接选中的系统音色（如 male-qn-jingying）：MiniMax 原生支持，
    # 不需要复刻，也绝不能用它去当参考音频重复克隆。
    sys_vid = str(params.get("tts_voice_id") or "").strip()
    voice_id: str = ""
    cloned = False
    clone_info: Dict[str, Any] = {}
    if sys_vid:
        voice_id = sys_vid
        clone_info = {"source": str(params.get("voice_name") or ""), "system": True}
    elif ref_path and Path(ref_path).is_file():
        ref_bytes = Path(ref_path).read_bytes()
        enrolled = _enroll_voice(ref_bytes, ref_name, key, text)
        voice_id = enrolled["voice_id"]
        cloned = True
        clone_info = {"source": ref_name, "cached": enrolled["cached"],
                      "source_bytes": enrolled["source_bytes"]}
    if not voice_id:
        voice_id = FALLBACK_VOICE  # 无参考音频回落系统音色，如实标注非复刻

    payload = {
        "model": _tts_model(),
        "text": str(text),
        "stream": False,
        "voice_setting": {
            "voice_id": voice_id,
            "speed": speed,
            "vol": vol,
            "pitch": pitch,
            "emotion": _emotion(emo),
        },
        "audio_setting": {
            "sample_rate": 24000,
            "bitrate": 128000,
            "format": "mp3",
            "channel": 1,
        },
    }
    d = _http_json(_base() + "/v1/t2a_v2", payload, key, timeout=240)
    audio = (d.get("data") or {}).get("audio") or ""
    if not audio:
        raise CloudError(f"MiniMax 未返回音频: {json.dumps(d, ensure_ascii=False)[:300]}")
    try:
        raw = bytes.fromhex(audio)
    except ValueError as e:
        raise CloudError(f"MiniMax 音频编码解析失败: {e}") from e
    if len(raw) < 1024:
        raise CloudError(f"MiniMax 返回音频过小（{len(raw)} B）")

    Path(out_wav).parent.mkdir(parents=True, exist_ok=True)
    # 统一转 24kHz / mono / pcm_s16le WAV，供下游 editor / avatar 稳定读取
    tmp = str(out_wav) + ".raw"
    Path(tmp).write_bytes(raw)
    r = subprocess.run(
        [_ffmpeg(), "-y", "-v", "error", "-i", tmp,
         "-ar", "24000", "-ac", "1", "-c:a", "pcm_s16le", str(out_wav)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    try:
        Path(tmp).unlink()
    except OSError:
        pass
    if r.returncode != 0:
        raise CloudError(f"音频转码失败: {(r.stderr or '')[:200]}")

    import wave
    try:
        with wave.open(out_wav, "rb") as w:
            duration = round(w.getnframes() / float(w.getframerate() or 24000), 3)
    except Exception:
        duration = 0.0
    return {"model": _tts_model(), "voice": voice_id, "voice_clone": cloned,
            "cached": clone_info.get("cached", False), "clone_info": clone_info,
            "bytes": Path(out_wav).stat().st_size, "duration": duration}


def run(ctx: dict) -> Artifacts:
    """统一签名 run(ctx) -> Artifacts，与 adapters/cloud/tts.py 同构。"""
    job_id = ctx.get("job_id", "")
    stage = ctx.get("stage") or ctx.get("adapter") or "tts"
    params = ctx.get("params") or {}
    # 复用本地 TTS 的文本优先级
    try:
        from ..local import tts as local_tts
        text = local_tts._pick_text(ctx)
    except Exception:
        text = str(params.get("text") or params.get("rewritten_text") or "")
    if not text:
        return Artifacts(
            job_id=job_id, profile_source="cloud", provider=PROVIDER,
            metadata=Metadata(stage=stage, created_at=_now()),
            error=Error(code="INPUT_MISSING", retryable=False,
                        message="MiniMax TTS 需要配音文本（params.text / rewritten_text / 上游 SRT）"))

    out_dir = ctx.get("artifacts_dir")
    if out_dir:
        p = Path(out_dir)
        p.mkdir(parents=True, exist_ok=True)
        wav = p / "tts.wav"
    else:
        wav = Path(tempfile.mkdtemp(prefix="aiv-minimax-tts-")) / "tts.wav"

    voice_selected = str(params.get("voice_id") or "")
    try:
        r = synthesize(text, ctx, str(wav))
    except CloudError as e:
        return Artifacts(
            job_id=job_id, profile_source="cloud", provider=PROVIDER,
            metadata=Metadata(stage=stage, created_at=_now()),
            error=Error(code="CLOUD_UNAVAILABLE", retryable=True, message=str(e)[:800]))

    applied = {"speed": float(params.get("tts_speed") or 1.0),
               "volume": float(params.get("tts_volume") or 1.0),
               "emotion": str(params.get("tts_emotion") or ""),
               "emotion_supported": True,
               "voice_clone_supported": bool(r["voice_clone"]),
               "cloud_params_supported": True}
    # 字幕随配音一起产出：文字与这份语音逐字一致。MiniMax 同步接口不返回
    # 词级时间轴，按字数占比把文案铺满真实音频时长（如实标 tts-estimate）。
    from ..local.editor import write_tts_srt
    dur = float(r.get("duration") or 0)
    srt_path, srt_source = write_tts_srt(text, dur, Path(wav).parent)
    clone_info = r.get("clone_info") or {}
    payload = {
        "voice_id": voice_selected,
        "voice_selected": voice_selected,
        "voice_applied": r["voice"],
        "voice_clone_supported": bool(r["voice_clone"]),
        "params_applied": applied,
        "vocal_expressivity": applied,
        "tts_model": str(params.get("tts_model") or ""),
        "tts_lang": str(params.get("tts_lang") or "普通话"),
        "engine": (f"minimax/{r['model']} (voice_clone 复刻, voice_id={r['voice']})"
                   if r["voice_clone"] else
                   f"minimax/{r['model']} (system voice={r['voice']})"),
        "engine_source": "cloud", "network": True,
        "cloud_model": r["model"], "cloud_voice": r["voice"],
        "audio_bytes": r["bytes"],
        "text_chars": len(text), "duration": dur,
        "subtitle_source": srt_source or "none",
        "word_timestamps": False,
    }
    if r["voice_clone"]:
        payload.update({
            "clone_voice_id": r["voice"],
            "clone_cached": bool(r.get("cached")),
            "clone_source": clone_info.get("source"),
            "clone_source_bytes": clone_info.get("source_bytes"),
            "fallback_note": "已按所选音色样本经 MiniMax 复刻，音色与试听同源",
        })
    else:
        payload["fallback_note"] = ("所选音色无随包参考音频，回落 MiniMax 系统音色（非复刻）")
    return Artifacts(
        job_id=job_id, profile_source="cloud", provider=PROVIDER,
        files=Files(wav=str(wav), srt=srt_path or None),
        metadata=Metadata(stage=stage, voice_id=voice_selected or r["voice"],
                          duration=dur, sample_rate=24000,
                          created_at=_now()),
        payload=payload)
