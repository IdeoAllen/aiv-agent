"""TTS worker -- edge-tts (online multi-voice) in the engine venv.

edge-tts synthesizes mp3 -> ffmpeg -> 24kHz mono wav.
Called by adapters/local/engines.py as a subprocess; last stdout line is JSON.

ADR-0069: 4.0 generateAudio() passes pause.pause1 / pause.pause2 / tts_type=pro
to the synthesis service. The SAPI fallback worker already implemented those via
SSML <silence>, but this online (auto/default) branch silently dropped them and
still reported them as applied in payload.params_applied -- a false positive.
Now: when pauses or per-sentence mode are requested, split the text, synthesize
each segment separately, insert real silence with ffmpeg anullsrc, and stitch.
Default direct mode with no pauses stays a single request (no latency regression).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import subprocess
import sys
import time
from pathlib import Path

IN_SENTENCE = set("，,、")
END_SENTENCE = set("。！？；.!?;")
SPLIT_RE = re.compile(r"([，。！？；、,.!?;])")


def _ffprobe_duration(path: Path, ffprobe: str = "ffprobe") -> float:
    try:
        r = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries", "format=duration",
             "-of", "default=nw=1:nk=1", str(path)],
            capture_output=True, text=True, timeout=20)
        return round(float(r.stdout.strip()), 2)
    except Exception:
        return 0.0


def _segments(text: str, ms1: int, ms2: int, tts_type: str):
    """Return [(kind, value)] where kind is 'speech' or 'silence' (seconds).

    Mirrors the 4.0 / SAPI semantics: pause1 after in-sentence punctuation,
    pause2 after end-of-sentence punctuation; tts_type=pro forces per-sentence
    split with a 300ms gap even when no explicit pause was configured.
    """
    pro = tts_type == "pro"
    gap_end = ms2 / 1000.0
    if pro and gap_end <= 0:
        gap_end = 0.3
    gap_in = ms1 / 1000.0
    out = []
    buf = []
    for tok in SPLIT_RE.split(text):
        if not tok:
            continue
        if tok in IN_SENTENCE or tok in END_SENTENCE:
            buf.append(tok)
            dur = gap_in if tok in IN_SENTENCE else gap_end
            if dur > 0:
                speech = "".join(buf).strip()
                if speech:
                    out.append(("speech", speech))
                out.append(("silence", dur))
                buf = []
            elif pro and tok in END_SENTENCE:
                speech = "".join(buf).strip()
                if speech:
                    out.append(("speech", speech))
                out.append(("silence", gap_end))
                buf = []
        else:
            buf.append(tok)
    tail = "".join(buf).strip()
    if tail:
        out.append(("speech", tail))
    while out and out[-1][0] == "silence":
        out.pop()
    return out


def _to_wav(ffmpeg: str, src: Path, dst: Path, sample_rate: int) -> None:
    subprocess.run(
        [ffmpeg, "-y", "-loglevel", "error", "-i", str(src),
         "-ar", str(sample_rate), "-ac", "1", "-c:a", "pcm_s16le", str(dst)],
        check=True, capture_output=True, text=True, timeout=60)


def _silence(ffmpeg: str, dst: Path, seconds: float, sample_rate: int) -> None:
    subprocess.run(
        [ffmpeg, "-y", "-loglevel", "error", "-f", "lavfi",
         "-i", f"anullsrc=r={sample_rate}:cl=mono", "-t", f"{seconds:.3f}",
         "-c:a", "pcm_s16le", str(dst)],
        check=True, capture_output=True, text=True, timeout=30)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--payload", required=True)
    p = json.loads(ap.parse_args().payload)

    out_wav = Path(p["out_wav"])
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg = p.get("ffmpeg", "ffmpeg")
    ffprobe = p.get("ffprobe") or "ffprobe"
    sample_rate = int(p.get("sample_rate", 24000))
    text = p["text"]
    voice = p["voice"]

    kwargs = {}
    if p.get("rate"):
        kwargs["rate"] = p["rate"]
    if p.get("volume") is not None:
        try:
            kwargs["volume"] = f"{(float(p['volume']) - 1.0) * 100:+.0f}%"
        except Exception:
            pass

    ms1 = int(float(p.get("pause_in") or 0) * 1000)
    ms2 = int(float(p.get("pause_between") or 0) * 1000)
    tts_type = str(p.get("tts_type") or "direct")
    # 4.0 / SAPI worker: tts_type=pro forces a 300ms sentence gap even when
    # the user did not set an explicit pause_between. Report that real value.
    ms2_effective = 300 if (tts_type == "pro" and ms2 <= 0) else ms2
    segs = _segments(text, ms1, ms2_effective, tts_type)
    need_stitch = any(k == "silence" for k, _ in segs) or len(
        [1 for k, _ in segs if k == "speech"]) > 1

    import edge_tts
    t0 = time.time()

    async def synth_one(seg: str, dst: Path):
        await edge_tts.Communicate(seg, voice, **kwargs).save(str(dst))

    if not need_stitch:
        mp3 = out_wav.with_suffix(".mp3")
        asyncio.run(synth_one(text, mp3))
        _to_wav(ffmpeg, mp3, out_wav, sample_rate)
        n_speech, n_sil, stitched = 1, 0, False
    else:
        work = out_wav.parent / (out_wav.stem + ".segments")
        work.mkdir(parents=True, exist_ok=True)
        parts, si = [], 0
        for kind, val in segs:
            dst = work / f"p{si:03d}.wav"
            si += 1
            if kind == "speech":
                mp3 = work / f"p{si:03d}.mp3"
                asyncio.run(synth_one(val, mp3))
                _to_wav(ffmpeg, mp3, dst, sample_rate)
            else:
                _silence(ffmpeg, dst, float(val), sample_rate)
            parts.append(dst)
        listfile = work / "concat.txt"
        listfile.write_text(
            "".join("file '" + q.name + "'\n" for q in parts), encoding="utf-8")
        subprocess.run(
            [ffmpeg, "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
             "-i", str(listfile), "-ar", str(sample_rate), "-ac", "1",
             "-c:a", "pcm_s16le", str(out_wav)],
            check=True, capture_output=True, text=True, timeout=120, cwd=str(work))
        n_speech = len([1 for k, _ in segs if k == "speech"])
        n_sil = len([1 for k, _ in segs if k == "silence"])
        stitched = True

    tts_sec = round(time.time() - t0, 2)
    duration = _ffprobe_duration(out_wav, ffprobe)

    print(f"[tts] voice={voice} synth={tts_sec}s wav={duration}s "
          f"speech={n_speech} silence={n_sil} stitched={stitched}", file=sys.stderr)
    print(json.dumps({
        "ok": True, "wav": str(out_wav),
        "duration": duration, "sample_rate": sample_rate,
        "size": out_wav.stat().st_size, "elapsed_sec": tts_sec,
        "voice": voice, "text_chars": len(text),
        # ADR-0069: report the ACTUALLY applied values, never echo user input.
        "applied": {"voice": voice, "rate": p.get("rate") or "",
                    "volume": kwargs.get("volume", ""),
                    "tts_type": tts_type,
                    "pause_in_sentence": (ms1 / 1000.0) if stitched else 0,
                    "pause_between_sentences": (ms2_effective / 1000.0) if stitched else 0,
                    "pause_in_ms": ms1 if stitched else 0,
                    "pause_between_ms": ms2_effective if stitched else 0,
                    "speech_segments": n_speech,
                    "silence_segments": n_sil,
                    "stitched": stitched},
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
