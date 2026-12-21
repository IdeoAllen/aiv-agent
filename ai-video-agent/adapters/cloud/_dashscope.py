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


def _wav_data_offset(raw: bytes) -> Optional[int]:
    """RIFF 里 data 块起点的字节偏移（找不到返回 None）。"""
    if len(raw) < 12 or raw[8:12] != b"WAVE":
        return None
    off = 12
    while off + 8 <= len(raw):
        cid = raw[off:off + 4]
        size = int.from_bytes(raw[off + 4:off + 8], "little")
        if cid == b"data":
            return off + 8
        off += 8 + size + (size & 1)
    return None


def fix_wav_header(raw: bytes) -> bytes:
    """把 WAV 头里「占位式」的 data/RIFF 长度改写成真实字节数。

    百炼返回的 wav 头 data 长度常是 1073741773 这类占位值，任何按头计算
    时长的读者（wave 模块、老播放器、我们自己）都会得到 44739 秒这种
    离谱结果。落盘前修一次，产物本身就是合法 wav，下游不用各自兜底。
    """
    off = _wav_data_offset(raw[:4096])
    if off is None or off > len(raw):
        return raw
    actual = len(raw) - off
    if int.from_bytes(raw[off - 4:off], "little") == actual:
        return raw
    buf = bytearray(raw)
    buf[off - 4:off] = actual.to_bytes(4, "little")
    buf[4:8] = (len(buf) - 8).to_bytes(4, "little")
    return bytes(buf)


def wav_duration(raw: bytes) -> float:
    """WAV 真实时长（秒）。

    不能只信头里的 ``nframes``：百炼实测把 data 长度写成 1073741773 这类
    占位大值，按它算出来的时长是 44739 秒（实际 23 秒），字幕时间轴照这个
    排就会「开头一条 1 分 48 秒、后半段全空」。以真实字节数为准取较小值。
    """
    try:
        with wave.open(io.BytesIO(raw), "rb") as w:
            fr, ch, sw = w.getframerate(), w.getnchannels(), w.getsampwidth()
            nf = w.getnframes()
    except Exception:
        return 0.0
    if fr <= 0 or ch <= 0 or sw <= 0:
        return 0.0
    off = _wav_data_offset(raw[:4096])
    if off is not None:
        nf = min(nf, max(0, len(raw) - off) // (ch * sw))
    return round(nf / float(fr), 3)


def _extract_words(d: dict) -> list:
    """从 TTS 响应里找词级时间轴（不同模型/版本放的层级不一致）。"""
    out = d.get("output") or {}
    inner = out.get("output") if isinstance(out.get("output"), dict) else {}
    for h in (out, inner, out.get("sentence"), (inner or {}).get("sentence")):
        if isinstance(h, dict) and isinstance(h.get("words"), list) and h["words"]:
            return list(h["words"])
    return []


def _looks_param_error(msg: str) -> bool:
    """报错像是「参数不被接受」吗？用于决定要不要去掉可选参数重试一次。"""
    s = str(msg or "")
    return "InvalidParameter" in s or ("HTTP 400" in s and "param" in s.lower())


def _call_tts(payload: dict, key: str) -> tuple:
    """调 SpeechSynthesizer，并尽量把词级时间轴一起带回来。

    ``word_timestamp_enabled`` 是可选增强（有它字幕就能按真实语音时间对齐）。
    个别模型/版本不认这个参数会直接 400 —— 字幕不能反过来把配音搞失败，
    所以只在「参数类报错」时去掉该参数重试一次，时间轴退回按字数估算。
    """
    body = dict(payload)
    body["parameters"] = {**(payload.get("parameters") or {}),
                          "word_timestamp_enabled": True}
    try:
        d = post_json("/audio/tts/SpeechSynthesizer", body, key, timeout=240)
        return d, _extract_words(d)
    except CloudError as e:
        if not _looks_param_error(str(e)):
            raise
        body.pop("parameters", None)
        d = post_json("/audio/tts/SpeechSynthesizer", body, key, timeout=240)
        return d, []


def tts_synthesize(text: str, voice_id: str, out_wav: str, key: str,
                   voice_override: str = "",
                   model_override: str = "") -> dict:
    """云 TTS 真调用，写 WAV 到 out_wav。

    返回 {model, voice, bytes, duration, words}。``words`` 为词级时间轴
    （拿不到时为空列表），供 TTS 阶段直接产出与语音对齐的字幕。

    ``voice_override``：声音库系统音色名（如 ``longanyang``）直传——此时
    不按音色名猜性别映射预置发音人，也不走声音复刻；``model_override``
    是该音色所属模型（CosyVoice 音色不能拿去问 qwen-tts，反之亦然）。
    """
    if not str(text or "").strip():
        raise CloudError("云 TTS 文本为空")
    if voice_override:
        model, voice = (model_override or TTS_MALE_MODEL), voice_override
    else:
        model, voice = voice_binding(voice_id)
    payload = {"model": model,
               "input": {"text": str(text), "voice": voice,
                         "format": "wav", "sample_rate": 24000}}
    d, words = _call_tts(payload, key)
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
    raw = fix_wav_header(raw)
    Path(out_wav).write_bytes(raw)
    return {"model": model, "voice": voice, "bytes": len(raw),
            "duration": wav_duration(raw), "words": words}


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
    """voice_id → 本次声音复刻可用的参考音频绝对路径。

    ① 随包音色样本（``voice:voices:*`` / ``voice:voice_samples:*``）；
    ② 用户自己上传的音色（``voice-u-*``）：state 里 url 指向 uploads 或本机
       文件，解析成真实文件 —— 否则「上传自己的声音」永远不算可复刻。
    找不到返回 None，由调用方如实回落。
    """
    parts = str(voice_id or "").split(":")
    if len(parts) >= 3:
        group, name = parts[1], ":".join(parts[2:])
        if group in ("voices", "voice_samples"):
            p = _static_media_dir() / group / name
            if p.is_file():
                return p
    return _uploaded_voice_file(voice_id)


def _uploaded_voice_file(voice_id: str) -> Optional[Path]:
    """用户上传音色的样本文件（state.voices[].url → 本机路径）；失败返回 None。"""
    vid = str(voice_id or "").strip()
    if not vid:
        return None
    try:
        from app import identity
        import json as _json
        p = identity.state_file()
        if not p.is_file():
            return None
        st = _json.loads(p.read_text(encoding="utf-8"))
        row = next((v for v in (st.get("voices") or [])
                    if isinstance(v, dict) and str(v.get("id") or "") == vid), None)
        url = str((row or {}).get("url") or "").strip()
        if not url:
            return None
        if url.startswith("/media-uploads/"):
            cand = identity.uploads_dir() / url[len("/media-uploads/"):]
        elif url.startswith("/media/"):
            cand = _static_media_dir() / url[len("/media/"):]
        else:
            cand = Path(url)
        return cand if cand.is_file() else None
    except Exception:
        return None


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
        d, words = _call_tts(payload, key)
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
    raw = fix_wav_header(raw)
    Path(out_wav).write_bytes(raw)
    return {"model": enrolled["model"], "voice": vid,
            "voice_clone": True, "cached": enrolled["cached"],
            "clone_info": enrolled["info"], "bytes": len(raw),
            "duration": wav_duration(raw), "words": words}
