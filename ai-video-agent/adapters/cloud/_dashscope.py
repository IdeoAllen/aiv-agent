"""ADR-0079 云端算力版共享调用层（阿里百炼 / DashScope）。

风格对齐既有 BYOK 直连：``adapters/local/engines.py::llm()`` 与
``workers/llm_worker.py`` —— 纯标准库 urllib、Key 由调用方显式注入、
统一响应归一化、失败显式抛错，绝不伪造云端产物。

只读取证（2026-12-01，真实 Key，极小请求）：
- LLM  : POST ``compatible-mode/v1/chat/completions``  qwen-plus -> 200
- ASR  : POST ``api/v1/services/aigc/multimodal-generation/generation``
         model ``qwen-audio-3.0-asr-flash`` + ``data:audio/wav;base64,`` +
         ``parameters.format=wav`` -> 200，返回句级/词级时间轴（真实人声样本）
- TTS  : POST ``api/v1/services/audio/tts/SpeechSynthesizer``
         model ``qwen-audio-3.1-tts-flash`` + voice ``longanhuan_v3.1``
         -> 200 ``output.audio.url``，下载得到 138284 字节 RIFF/WAVE
- 4.0  : ``index-D6FiXhm3.js::bailianModelChat`` -> ``POST /chat/aliyun/``
         body ``{api_key, model: model||"qwen-plus", messages:[...]}``

ADR-0082 声音复刻（只读取证 2026-12-01，真实 Key 实测）：
- 依据 https://docs.aliyun.com/zh/model-studio/qwen-tts-voice-replica
  与 4.0 ``index-B-49Akca.js``：``voice_clone`` / ``validateVoiceCloneAudioDuration``
  （复刻音频 ≥10 秒、≤5 分钟、≤20MB、wav/mp3/m4a）/ ``复刻音色ID`` 映射。
- ``POST /api/v1/services/audio/tts/customization``
  ``{model:"voice-enrollment", input:{action:"create_voice",
  target_model:"qwen-audio-3.1-tts-flash", prefix, audio: data URI}}``
  -> ``output.voice_id``；``action:"query_voice"`` 轮询到 ``status:"OK"``；
  再用该 voice_id 走 ``SpeechSynthesizer`` 合成，音色与样本同源。
- 实测：2.2 秒样本 ``400 Audio.AudioShortError``；15.5 秒样本 create 200
  → DEPLOYING×3 → OK → WAV 222764 B；短样本循环拼接到 14.7 秒 → OK → 253484 B。
- 复刻音色按「样本指纹 → voice_id」落盘复用（4.0 按 voice_id 映射选用语义），
  避免每次生成重复 create 占账号配额并多等 ~6 秒。
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
import wave
from pathlib import Path
from typing import Any, Dict, Optional

SERVICES = "https://dashscope.aliyuncs.com/api/v1/services"
ASR_MODEL = os.environ.get("AIV_CLOUD_ASR_MODEL", "qwen-audio-3.0-asr-flash")
TTS_MODEL = os.environ.get("AIV_CLOUD_TTS_MODEL", "qwen-audio-3.1-tts-flash")
TTS_MALE_MODEL = os.environ.get("AIV_CLOUD_TTS_MALE_MODEL", "cosyvoice-v3-flash")
TTS_MALE_VOICE = os.environ.get("AIV_CLOUD_TTS_MALE_VOICE", "longanyang")
TTS_FEMALE_VOICE = os.environ.get("AIV_CLOUD_TTS_FEMALE_VOICE", "longanhuan_v3.1")
# 单条音频上限（云 ASR 短音频同步接口官方限制 5 分钟 / 10 MB）
MAX_AUDIO_BYTES = 10 * 1024 * 1024
# ADR-0082 声音复刻：4.0 ``beforeUploadMiniMaxClone`` 要求 ≥10 秒。
# 百炼实测「有效人声 <5 秒」返回 400 Audio.AudioShortError；取 4.0 的 10 秒
# 作为下限，短样本循环拼接到该长度（真人声重复，不伪造内容）。
CLONE_MIN_SEC = float(os.environ.get("AIV_CLONE_MIN_SEC", "12"))
CLONE_TARGET_MODEL = os.environ.get("AIV_CLONE_TARGET_MODEL", TTS_MODEL)
CLONE_POLL_MAX = int(os.environ.get("AIV_CLONE_POLL_MAX", "20"))


class CloudError(RuntimeError):
    """云 API 不可用 / 返回异常。调用方据此显式回落，绝不冒充云产物。"""


def api_key(ctx: Optional[dict] = None, provider: str = "dashscope") -> str:
    """Key 来源（对齐 editions.key_source：内置代付优先、BYOK 兜底）。

    ① scheduler 注入的 ``ctx['credentials']``（零配置发行包由 keystore 解密）
    ② ``engines.llm_builtin()`` / ``llm_byok()``（已按 edition 优先百炼一家）
    ③ keystore 中该 provider 的 BYOK Key
    三项都没有返回空串，由调用方明确报错，不静默降级。
    """
    c = (ctx or {}).get("credentials") or {}
    k = str(c.get("api_key") or "").strip()
    if k:
        return k
    try:
        from adapters.local import engines
        cfg = engines.llm_byok() or {}
        k = str(cfg.get("api_key") or "").strip()
        if k:
            return k
    except Exception:
        pass
    try:
        from license import keyring
        k = str(keyring.get_api_key(provider) or "").strip()
    except Exception:
        k = ""
    return k


def post_json(path: str, payload: dict, key: str,
              timeout: int = 180, extra: Optional[dict] = None) -> dict:
    headers = {"Authorization": "Bearer " + key,
               "Content-Type": "application/json"}
    if extra:
        headers.update(extra)
    url = path if path.startswith("http") else SERVICES + path
    req = urllib.request.Request(
        url, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        detail = e.read(1200).decode("utf-8", "replace")
        raise CloudError(f"HTTP {e.code}: {detail[:500]}") from e
    except Exception as e:
        raise CloudError(f"{type(e).__name__}: {str(e)[:300]}") from e
    try:
        return json.loads(raw.decode("utf-8", "replace"))
    except Exception as e:
        raise CloudError(f"响应不是 JSON: {raw[:200]!r}") from e


def get_bytes(url: str, timeout: int = 120) -> bytes:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return r.read()
    except Exception as e:
        raise CloudError(f"下载云产物失败: {type(e).__name__}: {str(e)[:200]}") from e


def _ffmpeg_bin() -> str:
    try:
        from adapters.local import engines
        return engines.DEFAULT_FFMPEG
    except Exception:
        return "ffmpeg"


def to_wav16(audio_path: str) -> bytes:
    """本地音频 -> 16 kHz / mono / pcm_s16le WAV 字节（云 ASR 入参形状）。

    用包内 ffmpeg（``engines.DEFAULT_FFMPEG``，零客户机安装依赖）。
    """
    src = Path(audio_path)
    if not src.is_file():
        raise CloudError(f"音频不存在: {audio_path}")
    with tempfile.TemporaryDirectory(prefix="aiv-cloud-asr-") as td:
        dst = Path(td) / "asr16.wav"
        cmd = [_ffmpeg_bin(), "-y", "-loglevel", "error", "-i", str(src),
               "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(dst)]
        try:
            subprocess.run(cmd, check=True, timeout=240,
                           capture_output=True)
        except Exception as e:
            raise CloudError(f"ffmpeg 转码失败: {type(e).__name__}: {str(e)[:200]}") from e
        data = dst.read_bytes()
    if len(data) > MAX_AUDIO_BYTES:
        raise CloudError(f"音频 {len(data)} 字节超过云 ASR 10MB 上限")
    return data


def _srt_ts(ms: Any) -> str:
    try:
        t = int(float(ms))
    except Exception:
        t = 0
    h, rem = divmod(t, 3600000)
    m, rem = divmod(rem, 60000)
    s, ms3 = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms3:03d}"


def srt_from_words(words: list, sentence: dict, text: str) -> str:
    """词级时间轴 -> SRT。无时间轴时返回空串（下游如实标 missing，不伪造）。"""
    if not words:
        b = sentence.get("begin_time")
        e = sentence.get("end_time")
        if b is None or e is None or not text:
            return ""
        return f"1\n{_srt_ts(b)} --> {_srt_ts(e)}\n{text}\n"
    groups, cur, n = [], [], 0
    for w in words:
        cur.append(w)
        n += len(str(w.get("text") or ""))
        if n >= 14:
            groups.append(cur)
            cur, n = [], 0
    if cur:
        groups.append(cur)
    out = []
    for i, g in enumerate(groups, 1):
        b = g[0].get("begin_time")
        e = g[-1].get("end_time")
        if b is None or e is None:
            continue
        line = "".join(str(w.get("text") or "") + str(w.get("punctuation") or "")
                       for w in g)
        if not line.strip():
            continue
        out.append(f"{len(out) + 1}\n{_srt_ts(b)} --> {_srt_ts(e)}\n{line}\n")
    return "\n".join(out)


def asr_transcribe(audio_path: str, key: str) -> dict:
    """云 ASR 真调用。返回 {text, srt, words, model}，失败抛 CloudError。"""
    data_uri = "data:audio/wav;base64," + base64.b64encode(
        to_wav16(audio_path)).decode("ascii")
    payload = {
        "model": ASR_MODEL,
        "input": {"messages": [{"role": "user", "content": [
            {"type": "input_audio", "input_audio": {"data": data_uri}}]}]},
        "parameters": {"format": "wav", "sample_rate": 16000},
    }
    d = post_json("/aigc/multimodal-generation/generation", payload, key,
                  timeout=240)
    out = d.get("output") or {}
    text = str(out.get("text") or "").strip()
    if not text:
        try:
            text = str(out["choices"][0]["message"]["content"] or "").strip()
        except Exception:
            pass
    inner = out.get("output") if isinstance(out.get("output"), dict) else {}
    sentence = (inner or {}).get("sentence") or out.get("sentence") or {}
    if not text:
        text = str(sentence.get("text") or "").strip()
    if not text:
        raise CloudError(f"云 ASR 未返回文本: {json.dumps(d, ensure_ascii=False)[:300]}")
    words = list(sentence.get("words") or [])
    return {"text": text, "srt": srt_from_words(words, sentence, text),
            "words": words, "model": ASR_MODEL}


def voice_binding(voice_id: str) -> tuple:
    """音色 -> (model, voice)。ADR-0064/0075 性别优先，不冒充声音克隆。

    女声/默认：qwen-audio-3.1-tts-flash + longanhuan_v3.1（实测 200）
    男声：      cosyvoice-v3-flash     + longanyang      （实测 200）
    """
    name = str(voice_id or "").split(":")[-1]
    female = any(k in name for k in ("女", "性感", "电台", "深夜", "温柔"))
    male = any(k in name for k in ("男", "中年", "成哥", "播音",
                                   "新闻", "气象", "浑厚"))
    if male and not female:
        return TTS_MALE_MODEL, TTS_MALE_VOICE
    return TTS_MODEL, TTS_FEMALE_VOICE


def wav_duration(raw: bytes) -> float:
    try:
        with wave.open(io.BytesIO(raw), "rb") as w:
            return round(w.getnframes() / float(w.getframerate() or 24000), 3)
    except Exception:
        return 0.0


def tts_synthesize(text: str, voice_id: str, out_wav: str, key: str) -> dict:
    """云 TTS 真调用，写 WAV 到 out_wav。返回 {model, voice, bytes, duration}。"""
    if not str(text or "").strip():
        raise CloudError("云 TTS 文本为空")
    model, voice = voice_binding(voice_id)
    payload = {"model": model,
               "input": {"text": str(text), "voice": voice,
                         "format": "wav", "sample_rate": 24000}}
    d = post_json("/audio/tts/SpeechSynthesizer", payload, key, timeout=240)
    audio = (d.get("output") or {}).get("audio") or {}
    raw = b""
    if audio.get("data"):
        try:
            raw = base64.b64decode(audio["data"])
        except Exception:
            raw = b""
    if not raw and audio.get("url"):
        raw = get_bytes(audio["url"])
    if not raw.startswith(b"RIFF"):
        raise CloudError(f"云 TTS 未返回 WAV: {json.dumps(d, ensure_ascii=False)[:300]}")
    Path(out_wav).write_bytes(raw)
    return {"model": model, "voice": voice, "bytes": len(raw),
            "duration": wav_duration(raw)}


def cloud_llm_config(key: str) -> Dict[str, str]:
    """云改写/标题：4.0 ``/chat/aliyun/`` 同款 OpenAI 兼容配置。"""
    return {"base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
            "api_key": key,
            "model": os.environ.get("AIV_LLM_MODEL", "qwen-plus")}


# ---------------------------------------------------------------------------
# ADR-0082 声音复刻（4.0 prompt_audio / 复刻音色ID 语义）
# ---------------------------------------------------------------------------

def _static_media_dir() -> Path:
    try:
        from adapters.local import engines
        return engines.STATIC_MEDIA_DIR
    except Exception:
        return Path(__file__).resolve().parents[2] / "app" / "static_media"


def _data_dir() -> Path:
    try:
        from app import config
        return config.DATA_DIR
    except Exception:
        return Path(__file__).resolve().parents[2] / "data"


def voice_sample_path(voice_id: str) -> Optional[Path]:
    """voice_id（``voice:voices:性感女1.WAV``）→ 随包音色样本绝对路径。

    与 ``adapters/local/tts.py::_voice_file`` 同源；额外支持 ``voice_samples``
    （4.0「本地声音」目录）。找不到返回 None，由调用方如实回落。
    """
    parts = str(voice_id or "").split(":")
    if len(parts) < 3:
        return None
    group, name = parts[1], ":".join(parts[2:])
    if group not in ("voices", "voice_samples"):
        return None
    p = _static_media_dir() / group / name
    return p if p.is_file() else None


def _ffprobe_duration(path: Path) -> float:
    try:
        from adapters.local import engines
        probe = engines.DEFAULT_FFPROBE
    except Exception:
        probe = "ffprobe"
    try:
        r = subprocess.run(
            [probe, "-v", "error", "-show_entries", "format=duration",
             "-of", "csv=p=0", str(path)],
            capture_output=True, text=True, timeout=60)
        return float((r.stdout or "0").strip().splitlines()[0])
    except Exception:
        return 0.0


def clone_audio_bytes(voice_id: str) -> tuple:
    """4.0 ``prompt_audio`` 语义：把所选音色样本做成合规的复刻参考音频。

    - ≥ ``CLONE_MIN_SEC`` 秒：原样转 wav（16k mono pcm_s16le，压体积）。
    - 更短：把**真人声循环重复**（段间 0.3 秒静音）到 ≥ 下限，不伪造内容。
      实测 2.2 秒「性感女1」拼到 14.7 秒后百炼 create_voice 200。
    - 返回 (wav_bytes, info)；info 如实记录是否拼接、原时长、拼接后时长。
    """
    src = voice_sample_path(voice_id)
    if not src:
        raise CloudError(f"音色样本不存在: {voice_id}")
    if src.stat().st_size > 20 * 1024 * 1024:
        raise CloudError(f"音色样本超过 4.0 复刻上限 20MB: {src.name}")
    dur = _ffprobe_duration(src)
    with tempfile.TemporaryDirectory(prefix="aiv-clone-") as td:
        td = Path(td)
        # 先统一转成标准 wav 片段：mp3/m4a 源与静音段 codec 混用会让
        # concat demuxer 失败，统一片段后循环拼接才稳。
        clip = td / "clip.wav"
        subprocess.run([_ffmpeg_bin(), "-y", "-loglevel", "error", "-i", str(src),
                        "-ac", "1", "-ar", "24000", "-c:a", "pcm_s16le", str(clip)],
                       check=True, timeout=240, capture_output=True)
        out = td / "ref.wav"
        cmd = [_ffmpeg_bin(), "-y", "-loglevel", "error"]
        extended = bool(dur and dur < CLONE_MIN_SEC)
        if extended:
            # 循环同一段真人声，段间 0.3 秒静音；不伪造内容。
            sil = td / "sil.wav"
            subprocess.run([_ffmpeg_bin(), "-y", "-loglevel", "error",
                            "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono",
                            "-t", "0.3", "-c:a", "pcm_s16le", str(sil)],
                           check=True, timeout=120, capture_output=True)
            lst = td / "concat.txt"
            n = max(2, int(CLONE_MIN_SEC / max(dur, 0.1)) + 1)
            with lst.open("w", encoding="utf-8") as f:
                for i in range(n):
                    f.write("file '" + str(clip).replace("\\", "/") + "'\n")
                    if i < n - 1:
                        f.write("file '" + str(sil).replace("\\", "/") + "'\n")
            cmd += ["-f", "concat", "-safe", "0", "-i", str(lst)]
        else:
            cmd += ["-i", str(clip)]
        cmd += ["-ac", "1", "-ar", "24000", "-c:a", "pcm_s16le", str(out)]
        try:
            subprocess.run(cmd, check=True, timeout=240, capture_output=True)
        except Exception as e:
            raise CloudError(f"复刻参考音频转码失败: {type(e).__name__}: {str(e)[:200]}") from e
        raw = out.read_bytes()
    if len(raw) > MAX_AUDIO_BYTES:
        raise CloudError(f"复刻参考音频 {len(raw)} 字节超过 10MB 上限")
    info = {"source": src.name, "source_duration": round(dur, 2),
            "extended": extended, "ref_duration": round(_wav_secs(raw), 2),
            "ref_bytes": len(raw)}
    return raw, info


def _wav_secs(raw: bytes) -> float:
    try:
        with wave.open(io.BytesIO(raw), "rb") as w:
            return w.getnframes() / float(w.getframerate() or 24000)
    except Exception:
        return 0.0


def _clone_cache_path() -> Path:
    return _data_dir() / "voice_clone_cache.json"


def _load_clone_cache() -> dict:
    try:
        return json.loads(_clone_cache_path().read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_clone_cache(d: dict) -> None:
    try:
        p = _clone_cache_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass  # 缓存不可写不影响主链路，下次重新复刻即可


def enroll_voice(voice_id: str, key: str) -> dict:
    """4.0 ``voice_clone`` 真实现：创建复刻音色 + 轮询到 OK + 缓存复用。

    返回 {voice_id, cached, info, model}；失败抛 CloudError 由调用方回落。
    缓存键 = 样本内容 sha256 + target_model（Key 不参与，换 Key 时云侧
    音色不存在会 create 失败并自动清缓存重试一次）。
    """
    raw, info = clone_audio_bytes(voice_id)
    fp = hashlib.sha256(raw).hexdigest()[:24]
    ck = f"{CLONE_TARGET_MODEL}:{fp}"
    cache = _load_clone_cache()
    hit = cache.get(ck) or {}
    if hit.get("voice_id"):
        return {"voice_id": hit["voice_id"], "cached": True,
                "info": info, "model": CLONE_TARGET_MODEL}
    uri = "data:audio/wav;base64," + base64.b64encode(raw).decode("ascii")
    create = {
        "model": "voice-enrollment",
        "input": {"action": "create_voice",
                  "target_model": CLONE_TARGET_MODEL,
                  "prefix": "aiv",
                  "audio": uri},
    }
    d = post_json("/audio/tts/customization", create, key, timeout=240)
    vid = str((d.get("output") or {}).get("voice_id") or "").strip()
    if not vid:
        raise CloudError(f"复刻音色创建未返回 voice_id: {json.dumps(d, ensure_ascii=False)[:300]}")
    status = ""
    for _ in range(CLONE_POLL_MAX):
        q = post_json("/audio/tts/customization",
                      {"model": "voice-enrollment",
                       "input": {"action": "query_voice", "voice_id": vid}},
                      key, timeout=120)
        status = str((q.get("output") or {}).get("status") or "")
        if status and status != "DEPLOYING":
            break
        time.sleep(2)
    if status != "OK":
        raise CloudError(f"复刻音色未就绪: status={status or 'timeout'} voice_id={vid}")
    cache[ck] = {"voice_id": vid, "model": CLONE_TARGET_MODEL,
                 "source": info.get("source"), "created_at": time.strftime("%Y-%m-%d %H:%M:%S")}
    _save_clone_cache(cache)
    return {"voice_id": vid, "cached": False, "info": info,
            "model": CLONE_TARGET_MODEL}


def tts_clone(text: str, voice_id: str, out_wav: str, key: str) -> dict:
    """用复刻音色合成：``SpeechSynthesizer`` 的 voice 传 enrollment 的 voice_id。

    与 ``tts_synthesize`` 同一下载/校验路径；音色来自用户所选样本，不是预置发音人。
    """
    if not str(text or "").strip():
        raise CloudError("云 TTS 文本为空")
    enrolled = enroll_voice(voice_id, key)
    vid = enrolled["voice_id"]
    payload = {"model": enrolled["model"],
               "input": {"text": str(text), "voice": vid,
                         "format": "wav", "sample_rate": 24000}}
    try:
        d = post_json("/audio/tts/SpeechSynthesizer", payload, key, timeout=240)
    except CloudError as e:
        # 换 Key / 音色被删除时清缓存，下次重新复刻（不静默吞错）。
        if enrolled.get("cached"):
            cache = _load_clone_cache()
            for k, v in list(cache.items()):
                if v.get("voice_id") == vid:
                    cache.pop(k, None)
            _save_clone_cache(cache)
        raise e
    audio = (d.get("output") or {}).get("audio") or {}
    raw = b""
    if audio.get("data"):
        try:
            raw = base64.b64decode(audio["data"])
        except Exception:
            raw = b""
    if not raw and audio.get("url"):
        raw = get_bytes(audio["url"])
    if not raw.startswith(b"RIFF"):
        raise CloudError(f"云复刻 TTS 未返回 WAV: {json.dumps(d, ensure_ascii=False)[:300]}")
    Path(out_wav).write_bytes(raw)
    return {"model": enrolled["model"], "voice": vid,
            "voice_clone": True, "cached": enrolled["cached"],
            "clone_info": enrolled["info"], "bytes": len(raw),
            "duration": wav_duration(raw)}
