"""ASR worker —— 在引擎 venv（Python 3.11 + faster-whisper）里执行。

由 adapters/local/engines.py 以子进程调用；payload 通过 --payload JSON 传入，
结果以 stdout 最后一行 JSON 返回。日志走 stderr。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path


def _ts(t: float) -> str:
    h = int(t // 3600)
    m = int((t % 3600) // 60)
    s = t % 60
    return f"{h:02d}:{m:02d}:{s:06.3f}".replace(".", ",")


def _to_srt(segments) -> str:
    out = []
    for i, s in enumerate(segments, 1):
        out.extend([str(i), f"{_ts(s.start)} --> {_ts(s.end)}",
                    _simplify(s.text.strip()), ""])
    return "\n".join(out)


def _simplify(text: str) -> str:
    """标点归一 + 简繁归一：只用本机已装的库，不手写易错字表。"""
    # whisper 中文偶发输出 Unicode 小标点，先归一成标准中文标点（零依赖）
    normalized = (text.replace("﹐", "，").replace("﹑", "、")
                      .replace("﹒", "。").replace("﹖", "？")
                      .replace("﹔", "；").replace("﹕", "："))
    # 中文之间残留的半角逗号 → 中文逗号（不影响数字/英文里的逗号）
    normalized = re.sub(r"(?<=[\u4e00-\u9fff])\s*,\s*(?=[\u4e00-\u9fff])",
                        "，", normalized)
    for mod, call in (("zhconv", lambda m, s=normalized: m.convert(s, "zh-cn")),
                      ("opencc", lambda m, s=normalized: m.OpenCC("t2s").convert(s))):
        try:
            return call(__import__(mod))
        except Exception:
            continue
    return normalized


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--payload", required=True)
    p = json.loads(ap.parse_args().payload)

    audio = p["audio"]
    out_srt = Path(p["out_srt"])
    out_txt = Path(p["out_txt"]) if p.get("out_txt") else None
    out_srt.parent.mkdir(parents=True, exist_ok=True)

    from faster_whisper import WhisperModel
    t0 = time.time()
    model = WhisperModel(p.get("model", "small"),
                         device=p.get("device", "cpu"),
                         compute_type=p.get("compute_type", "int8"))
    load_sec = round(time.time() - t0, 2)

    t1 = time.time()
    kwargs = {"language": p.get("language", "zh"),
              "beam_size": p.get("beam_size", 5),
              "vad_filter": p.get("vad", True)}
    if p.get("initial_prompt"):
        kwargs["initial_prompt"] = p["initial_prompt"]
    segments, info = model.transcribe(audio, **kwargs)
    segments = list(segments)
    asr_sec = round(time.time() - t1, 2)

    raw = "".join(s.text for s in segments).strip()
    text = _simplify(raw)
    out_srt.write_text(_to_srt(segments), encoding="utf-8")
    if out_txt:
        out_txt.write_text(text, encoding="utf-8")

    print(f"[asr] model={p.get('model')} load={load_sec}s transcribe={asr_sec}s "
          f"segments={len(segments)} lang={info.language}", file=sys.stderr)
    print(json.dumps({
        "ok": True, "text": text, "raw_text": raw,
        "language": info.language, "duration": round(info.duration, 2),
        "segments": len(segments), "load_sec": load_sec, "asr_sec": asr_sec,
        "elapsed_sec": round(load_sec + asr_sec, 2),
        "model": p.get("model", "small"), "srt": str(out_srt),
        "txt": str(out_txt) if out_txt else None,
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        print(f"[asr] {type(e).__name__}: {e}", file=sys.stderr)
        print(json.dumps({"ok": False, "error": f"{type(e).__name__}: {e}"},
                         ensure_ascii=False))
        sys.exit(0)   # 由 engines._call 解析 ok:false 后抛可读错误
