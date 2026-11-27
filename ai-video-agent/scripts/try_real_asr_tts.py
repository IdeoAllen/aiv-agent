"""真实 ASR → TTS 一次性实测（ADR-0006）。

不经过调度器、不经过服务、不改项目数据：直接调用产品代码里的
adapters/local/asr.py 与 tts.py 的 run(ctx)，验证真实引擎链路。

用法：
    python scripts/try_real_asr_tts.py
    python scripts/try_real_asr_tts.py --audio <path> [--seconds 12] [--text "..."]
    AIV_DATA_DIR=<tmp> python scripts/try_real_asr_tts.py   # 隔离产物目录

产物：data/artifacts/real_try/{asr.srt, asr.txt, tts.wav, tts.mp3, report.json}
成本：ASR 本机离线 ¥0；TTS edge-tts 免费在线 ¥0。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import config                      # noqa: E402
from adapters.local import asr, tts, engines  # noqa: E402

DEFAULT_AUDIO = config.APP_DIR / "static_media" / "voice_samples" / "成哥音频.m4a"


def _audio_info(path: Path) -> float:
    import subprocess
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
    ap.add_argument("--audio", default=str(DEFAULT_AUDIO))
    ap.add_argument("--seconds", type=float, default=0,
                    help="裁剪前 N 秒（0=完整音频）")
    ap.add_argument("--text", default=None,
                    help="覆盖 TTS 文本（默认用 ASR 识别结果）")
    ap.add_argument("--voice", default=None, help="edge-tts 音色名")
    a = ap.parse_args()

    audio = Path(a.audio)
    if not audio.is_file():
        print(f"[FAIL] 音频不存在：{audio}")
        return 1

    out = config.ARTIFACTS_DIR / "real_try"
    out.mkdir(parents=True, exist_ok=True)
    if a.seconds > 0:
        import subprocess
        clipped = out / "input_clip.wav"
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-i", str(audio),
             "-t", str(a.seconds), "-ac", "1", "-ar", "16000", str(clipped)],
            check=True, timeout=120)
        audio = clipped

    eng = engines.detect()
    dur_in = _audio_info(audio)
    print("=== 真实 ASR / TTS 实测 ===")
    print(f"引擎   : {eng.python}")
    print(f"         asr={eng.asr_model} (offline)  tts={eng.tts_voice}")
    print(f"音频   : {audio}  ({dur_in}s)")
    print(f"产物   : {out}\n")

    report = {"engine": eng.as_dict(), "audio": str(audio),
              "audio_duration": dur_in, "out_dir": str(out)}
    t_all = time.time()

    # ---- ASR ----
    ctx1 = {
        "job_id": "real-try-asr", "stage": "asr", "adapter": "asr",
        "params": {"audio_path": str(audio), "language": "zh"},
        "inputs": {}, "artifacts_dir": out,
    }
    r1 = asr.run(ctx1).to_dict()
    if r1.get("error"):
        print(f"[ASR FAIL] {r1['error']['code']}: {r1['error']['message']}")
        return 1
    p1 = r1.get("payload", {})
    text = a.text or p1.get("source_text", "")
    print(f"[ASR OK] engine={p1.get('engine')}")
    print(f"         load={p1.get('elapsed_sec')}s（含模型加载）  "
          f"segments={p1.get('segments')}  lang={p1.get('language')}  "
          f"duration={r1['metadata'].get('duration')}s")
    print(f"         识别文本：{text}")
    print(f"         SRT：{r1['files'].get('srt')}\n")
    report["asr"] = r1

    if not text.strip():
        print("[FAIL] ASR 未产出文本，无法继续 TTS")
        return 1

    # ---- TTS ----
    ctx2 = {
        "job_id": "real-try-tts", "stage": "tts", "adapter": "tts",
        "params": {"text": text, **({"tts_voice": a.voice} if a.voice else {})},
        # 同时给出 scheduler 形态的 inputs，验证 SRT 兜底路径存在
        "inputs": {"asr": {"srt": r1["files"].get("srt")}},
        "artifacts_dir": out,
    }
    r2 = tts.run(ctx2).to_dict()
    if r2.get("error"):
        print(f"[TTS FAIL] {r2['error']['code']}: {r2['error']['message']}")
        return 1
    p2 = r2.get("payload", {})
    print(f"[TTS OK] engine={p2.get('engine')}  voice={p2.get('voice_id')}")
    print(f"         synth={p2.get('elapsed_sec')}s  "
          f"chars={p2.get('text_chars')}  "
          f"wav={p2.get('duration')}s / {r2['metadata'].get('sample_rate')}Hz")
    print(f"         WAV：{r2['files'].get('wav')}")
    print(f"         大小：{Path(r2['files']['wav']).stat().st_size // 1024} KB\n")
    report["tts"] = r2

    report["cost_cny"] = 0.0
    report["cost_note"] = "ASR 本机离线 0 + TTS edge-tts 免费在线 0"
    report["total_sec"] = round(time.time() - t_all, 2)
    (out / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"成本   : ¥0（{report['cost_note']}）")
    print(f"总耗时 : {report['total_sec']}s")
    print(f"报告   : {out / 'report.json'}")
    print("\n=== 真实链路跑通：ASR 出文案 → TTS 出音频 ===")
    return 0


if __name__ == "__main__":
    sys.exit(main())
