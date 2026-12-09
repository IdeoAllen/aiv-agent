"""ADR-0079 只读取证 4：真实人声端到端验证云 ASR / 云 TTS 可出产物。

- ASR: 取随包示例人声前 3 秒 -> 16k mono wav -> data URI -> DashScope generation
- TTS: 取返回 audio.url 下载 wav，校验 RIFF 头与字节数
"""
from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from license import keyring  # noqa: E402

ROOT = "https://dashscope.aliyuncs.com/api/v1/services"
SAMPLE = Path(__file__).resolve().parents[1] / "app" / "static_media" / "voices" / "中年3.wav"


def main() -> int:
    key = keyring.get_api_key("dashscope") or ""
    if not key:
        print("no key")
        return 0
    auth = {"Authorization": "Bearer " + key,
            "Content-Type": "application/json"}

    tmp = Path(tempfile.mkdtemp(prefix="aiv-cloud-probe-"))
    wav16 = tmp / "sample16.wav"
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", str(SAMPLE),
           "-t", "3", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(wav16)]
    try:
        subprocess.run(cmd, check=True, timeout=60)
    except Exception as e:
        print("ffmpeg_convert_failed", type(e).__name__, str(e)[:200])
        return 0
    uri = "data:audio/wav;base64," + base64.b64encode(wav16.read_bytes()).decode("ascii")
    print("sample_wav_bytes=", wav16.stat().st_size, "uri_len=", len(uri))

    def post(name, url, payload, timeout=60):
        req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                     headers=auth, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read()
                print(f"[{name}] {r.status} ct={r.headers.get('Content-Type','')} "
                      f"len={len(raw)} body={raw.decode('utf-8','replace')[:520]}")
                return json.loads(raw.decode("utf-8", "replace"))
        except Exception as e:
            print(f"[{name}] ERR {type(e).__name__}: {str(e)[:260]}")
            return {}

    asr = post("asr_native_realvoice", ROOT + "/aigc/multimodal-generation/generation",
               {"model": "qwen-audio-3.0-asr-flash",
                "input": {"messages": [{"role": "user", "content": [
                    {"type": "input_audio", "input_audio": {"data": uri}}]}]},
                "parameters": {"format": "wav", "sample_rate": 16000}})
    text = ((asr.get("output") or {}).get("text") or "").strip()
    if not text:
        try:
            text = asr["output"]["choices"][0]["message"]["content"]
        except Exception:
            pass
    print("ASR_TEXT=", repr(text[:200]))

    tts = post("tts_real", ROOT + "/audio/tts/SpeechSynthesizer",
               {"model": "qwen-audio-3.1-tts-flash",
                "input": {"text": "大家好，这是一条云端配音测试。",
                          "voice": "longanhuan_v3.1",
                          "format": "wav", "sample_rate": 24000}})
    url = (((tts.get("output") or {}).get("audio") or {}).get("url") or "")
    if url:
        try:
            with urllib.request.urlopen(url, timeout=60) as r:
                data = r.read()
            out = tmp / "cloud_tts.wav"
            out.write_bytes(data)
            print("TTS_DOWNLOAD bytes=", len(data), "head=", data[:12],
                  "saved=", out)
        except Exception as e:
            print("TTS_DOWNLOAD_ERR", type(e).__name__, str(e)[:200])
    print("tmp=", tmp)
    return 0


if __name__ == "__main__":
    sys.exit(main())
