"""ADR-0069 probe: verify TTS params actually reach the WAV.

Usage:
  python _adr0069_tts_probe.py <backend_root> <out_dir>

<backend_root> is the directory that contains `adapters/` (e.g. the release
bundle's `server/`). We import adapters.local.tts straight from there so the
probe reflects the exact code that a real /api/jobs tts stage executes.

Three runs with identical text, different params:
  A default          speed=1.0 volume=1.0 pause=0/0 direct
  B rate+volume      speed=1.5 volume=1.5 pause=0/0 direct
  C pause+pro        speed=1.0 volume=1.0 pause=0.3/0.6 pro

Emits a JSON report plus a PNG envelope comparison (silence gaps visible).
"""
from __future__ import annotations

import json
import os
import sys
import wave
from pathlib import Path

TEXT = "各位老板好，今天讲一个特别实用的方法。第一，先把文案写好。第二，再配上合适的声音。第三，就能自动出片了。"


def envelope_png(wavs, labels, out_png):
    try:
        from PIL import Image, ImageDraw
    except Exception as e:
        print("  [png] Pillow unavailable:", e)
        return None
    W, H, PAD = 900, 420, 30
    img = Image.new("RGB", (W, H), (250, 250, 252))
    d = ImageDraw.Draw(img)
    rows = len(wavs)
    rh = (H - PAD * 2) // max(rows, 1)
    for idx, (p, label) in enumerate(zip(wavs, labels)):
        y0 = PAD + idx * rh
        vals = []
        try:
            with wave.open(str(p), "rb") as w:
                n, sw, ch = w.getnframes(), w.getsampwidth(), w.getnchannels()
                raw = w.readframes(n)
            step = max(1, n // 600)
            for s in range(0, n, step):
                i = s * sw * ch
                chunk = raw[i:i + sw * ch * max(1, step // 40)]
                if not chunk:
                    vals.append(0.0)
                    continue
                amp = 0
                for j in range(0, len(chunk) - 1, 2):
                    amp = max(amp, abs(int.from_bytes(chunk[j:j + 2], "little", signed=True)))
                vals.append(amp / 32768.0)
        except Exception as e:
            print("  [png] read fail", p, e)
            vals = [0.0]
        base = y0 + rh - 12
        d.line([(PAD, base), (W - PAD, base)], fill=(210, 214, 222), width=1)
        bw = (W - PAD * 2) / max(len(vals), 1)
        col = [(220, 60, 60), (40, 120, 200), (40, 160, 110)][idx % 3]
        for k, v in enumerate(vals):
            h = int(v * (rh - 30))
            x = PAD + k * bw
            d.line([(x, base), (x, base - h)], fill=col, width=max(1, int(bw)))
        d.text((PAD, y0 + 2), label, fill=(30, 35, 45))
    img.save(str(out_png))
    return out_png


def main():
    root = Path(sys.argv[1]).resolve()
    out = Path(sys.argv[2]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(root))
    os.environ.setdefault("AIV_TTS_ENGINE", "auto")
    ffmpeg = root.parent / "bin" / "ffmpeg.exe"
    if ffmpeg.is_file():
        os.environ.setdefault("AIV_FFMPEG", str(ffmpeg))
    from adapters.local import tts as tts_adapter

    cases = [
        ("A_default", dict(tts_speed=1.0, tts_volume=1.0,
                           pause_in_sentence=0, pause_between_sentences=0,
                           tts_generate_type="direct")),
        ("B_rate_vol", dict(tts_speed=1.5, tts_volume=1.5,
                            pause_in_sentence=0, pause_between_sentences=0,
                            tts_generate_type="direct")),
        ("C_pause_pro", dict(tts_speed=1.0, tts_volume=1.0,
                            pause_in_sentence=0.3, pause_between_sentences=0.6,
                            tts_generate_type="pro")),
    ]
    report = {"backend_root": str(root), "text": TEXT, "cases": []}
    wavs, labels = [], []
    voice = "voice:voices:专业播音男1.mp3"
    for name, prm in cases:
        art_dir = out / name
        art_dir.mkdir(parents=True, exist_ok=True)
        ctx = {
            "job_id": "probe-" + name, "stage": "tts",
            "params": {"text": TEXT, "voice_id": voice, **prm},
            "artifacts_dir": str(art_dir),
            "inputs": {},
        }
        r = tts_adapter.run(ctx)
        p = r.payload or {}
        wav = (r.files.wav if r.files else "") or ""
        wavp = Path(wav) if wav else None
        dur = 0.0
        size = 0
        if wavp and wavp.is_file():
            size = wavp.stat().st_size
            try:
                with wave.open(str(wavp), "rb") as w:
                    dur = round(w.getnframes() / w.getframerate(), 2)
            except Exception:
                dur = p.get("duration") or 0
            wavs.append(wavp)
            labels.append(name + "  dur=%.2fs" % dur)
        entry = {
            "case": name, "params_sent": prm,
            "engine": p.get("engine"), "engine_source": p.get("engine_source"),
            "network": p.get("network"),
            "voice_selected": p.get("voice_selected"),
            "voice_applied": p.get("voice_applied"),
            "params_applied": p.get("params_applied"),
            "wav_duration_sec": dur, "wav_bytes": size,
            "error": (r.error.message if r.error else ""),
        }
        report["cases"].append(entry)
        print(json.dumps(entry, ensure_ascii=False))
    png = envelope_png(wavs, labels, out / "tts_envelope.png")
    report["png"] = str(png) if png else ""
    (out / "tts_probe.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("REPORT", out / "tts_probe.json")
    print("PNG", png)


if __name__ == "__main__":
    main()
