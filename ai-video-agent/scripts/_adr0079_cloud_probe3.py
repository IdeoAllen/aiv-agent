"""ADR-0079 只读取证 3：按官方文档端点形状实测云 ASR / 云 TTS。

ASR: POST /api/v1/services/aigc/multimodal-generation/generation
     model=qwen-audio-3.0-asr-flash, data URI, parameters.format=wav
TTS: POST /api/v1/services/audio/tts/SpeechSynthesizer
     model=qwen-audio-3.1-tts-flash / cosyvoice-v3-flash
"""
from __future__ import annotations

import base64
import io
import json
import math
import os
import struct
import sys
import urllib.error
import urllib.request
import wave

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from license import keyring  # noqa: E402

ROOT = "https://dashscope.aliyuncs.com/api/v1/services"


def tiny_wav_uri() -> str:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"".join(
            struct.pack("<h", int(12000 * math.sin(2 * math.pi * 440 * i / 16000)))
            for i in range(16000)))
    return "data:audio/wav;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def main() -> int:
    key = keyring.get_api_key("dashscope") or ""
    print("key_configured=", bool(key))
    if not key:
        return 0
    auth = {"Authorization": "Bearer " + key,
            "Content-Type": "application/json"}

    def post(name, url, payload, extra=None, timeout=45):
        h = dict(auth)
        if extra:
            h.update(extra)
        req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                     headers=h, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read(3000)
                ct = r.headers.get("Content-Type", "")
                txt = raw.decode("utf-8", "replace") if "json" in ct or "text" in ct \
                    else f"<binary {len(raw)} bytes>"
                print(f"[{name}] {r.status} ct={ct} len={len(raw)} body={txt[:420]}")
                return r.status, raw, ct
        except urllib.error.HTTPError as e:
            print(f"[{name}] HTTP {e.code} {e.read(1500).decode('utf-8','replace')[:420]}")
            return e.code, b"", ""
        except Exception as e:
            print(f"[{name}] ERR {type(e).__name__}: {str(e)[:200]}")
            return -1, b"", ""

    uri = tiny_wav_uri()
    print("wav_data_uri_len=", len(uri))

    # cloud ASR (DashScope native generation endpoint)
    post("asr_native", ROOT + "/aigc/multimodal-generation/generation",
         {"model": "qwen-audio-3.0-asr-flash",
          "input": {"messages": [{"role": "user", "content": [
              {"type": "input_audio", "input_audio": {"data": uri}}]}]},
          "parameters": {"format": "wav", "sample_rate": 16000}})

    # cloud TTS (new SpeechSynthesizer endpoint)
    for model, voice in (("qwen-audio-3.1-tts-flash", "longanhuan_v3.1"),
                         ("qwen-audio-3.0-tts-flash", "longanhuan_v3.6"),
                         ("cosyvoice-v3-flash", "longanyang")):
        post("tts:" + model, ROOT + "/audio/tts/SpeechSynthesizer",
             {"model": model,
              "input": {"text": "你好", "voice": voice,
                        "format": "wav", "sample_rate": 24000}})
    return 0


if __name__ == "__main__":
    sys.exit(main())
