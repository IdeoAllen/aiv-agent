"""ADR-0079 只读取证 2：云 ASR / 云 TTS 真实可用端点形状。

不回显 Key；请求体极小（1 秒 16k mono wav、TTS 2 字）。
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

COMPAT = "https://dashscope.aliyuncs.com/compatible-mode/v1"
NATIVE = "https://dashscope.aliyuncs.com/api/v1/services"


def tiny_wav_b64() -> str:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        frames = [struct.pack("<h", int(12000 * math.sin(2 * math.pi * 440 * i / 16000)))
                  for i in range(16000)]
        w.writeframes(b"".join(frames))
    return base64.b64encode(buf.getvalue()).decode("ascii")


def main() -> int:
    key = keyring.get_api_key("dashscope") or ""
    print("key_configured=", bool(key))
    if not key:
        return 0
    auth = {"Authorization": "Bearer " + key,
            "Content-Type": "application/json"}

    def post(name, url, payload, extra=None, timeout=30):
        h = dict(auth)
        if extra:
            h.update(extra)
        req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                     headers=h, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read(1500)
                ct = r.headers.get("Content-Type", "")
                txt = raw.decode("utf-8", "replace") if "json" in ct or "text" in ct \
                    else f"<binary {len(raw)} bytes>"
                print(f"[{name}] {r.status} {ct} {txt[:380]}")
                return r.status, txt, raw
        except urllib.error.HTTPError as e:
            print(f"[{name}] HTTP {e.code} {e.read(1200).decode('utf-8', 'replace')[:400]}")
            return e.code, "", b""
        except Exception as e:
            print(f"[{name}] ERR {type(e).__name__}: {str(e)[:200]}")
            return -1, "", b""

    # --- cloud TTS: native synthesis endpoint, candidate models ---
    for m in ("qwen-tts", "qwen-tts-latest", "cosyvoice-v2", "cosyvoice-v3-flash",
              "sambert-zhichu-v1", "MiniMax/speech-02-turbo"):
        post("tts_native:" + m, NATIVE + "/aigc/text2speech/synthesis",
             {"model": m, "input": {"text": "你好"},
              "parameters": {"voice": "longxiaochun", "format": "wav"}},
             extra={"X-DashScope-Async": "disable"})

    # --- cloud ASR: OpenAI-compatible audio chat with base64 ---
    b64 = tiny_wav_b64()
    print("audio_b64_len=", len(b64))
    content = [{"type": "input_audio",
                "input_audio": {"data": b64, "format": "wav"}},
               {"type": "text", "text": "把这段音频转写成文字，只输出文字。"}]
    for m in ("qwen-audio-3.0-asr-flash", "fun-asr-flash-2026-06-15",
              "qwen3.5-omni-flash"):
        post("asr_chat:" + m, COMPAT + "/chat/completions",
             {"model": m, "messages": [{"role": "user", "content": content}],
              "max_tokens": 32})

    # --- Paraformer file upload policy (needed for local audio -> oss:// url) ---
    post("asr_upload_policy",
         "https://dashscope.aliyuncs.com/api/v1/uploads?action=getPolicy",
         {"model": "paraformer-v2", "purpose": "asr"})
    return 0


if __name__ == "__main__":
    sys.exit(main())
