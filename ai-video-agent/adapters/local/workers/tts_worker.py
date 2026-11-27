"""TTS worker —— 在引擎 venv（Python 3.11 + edge-tts）里执行。

edge-tts 合成 mp3（免费在线服务，需联网）→ ffmpeg 转 24kHz 单声道 wav。
由 adapters/local/engines.py 以子进程调用；结果以 stdout 最后一行 JSON 返回。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
import time
from pathlib import Path


def _ffprobe_duration(path: Path) -> float:
    try:
        r = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=nw=1:nk=1", str(path)],
            capture_output=True, text=True, timeout=20)
        return round(float(r.stdout.strip()), 2)
    except Exception:
        return 0.0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--payload", required=True)
    p = json.loads(ap.parse_args().payload)

    out_wav = Path(p["out_wav"])
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    mp3 = out_wav.with_suffix(".mp3")
    text = p["text"]
    voice = p["voice"]
    sample_rate = int(p.get("sample_rate", 24000))

    import edge_tts
    t0 = time.time()
    kwargs = {}
    if p.get("rate"):
        kwargs["rate"] = p["rate"]

    async def synth():
        await edge_tts.Communicate(text, voice, **kwargs).save(str(mp3))

    asyncio.run(synth())
    tts_sec = round(time.time() - t0, 2)

    subprocess.run(
        [p.get("ffmpeg", "ffmpeg"), "-y", "-loglevel", "error",
         "-i", str(mp3), "-ar", str(sample_rate), "-ac", "1",
         "-c:a", "pcm_s16le", str(out_wav)],
        check=True, capture_output=True, text=True, timeout=60)
    duration = _ffprobe_duration(out_wav)

    print(f"[tts] voice={voice} synth={tts_sec}s wav={duration}s", file=sys.stderr)
    print(json.dumps({
        "ok": True, "wav": str(out_wav), "mp3": str(mp3),
        "duration": duration, "sample_rate": sample_rate,
        "size": out_wav.stat().st_size, "elapsed_sec": tts_sec,
        "voice": voice, "text_chars": len(text),
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        print(f"[tts] {type(e).__name__}: {e}", file=sys.stderr)
        print(json.dumps({"ok": False, "error": f"{type(e).__name__}: {e}"},
                         ensure_ascii=False))
        sys.exit(0)
