# -*- coding: utf-8 -*-
"""ADR-0076 封面修复验证：四档排版 + 视频首帧底图 + 修复前 A/B 对照。"""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "工程底座" / "本次会话产物" / "tpl_frames"
PKG = ROOT / "工程底座" / "发行包" / "爆款口播智能体"
PY = PKG / "runtime" / "python.exe"
WORKER = PKG / "server" / "adapters" / "local" / "workers" / "cover_worker.py"
VIDEO = PKG / "data" / "artifacts" / "0ca0952e-3618-4b6f-b2a7-5dddc8f9eb10" / "editor" / "final.mp4"
FONTS = PKG / "server" / "app" / "static_media" / "fonts"
FFMPEG = json.loads((OUT / "cover_payload.json").read_text(encoding="utf-8"))["ffmpeg"]

KINDS = ["二字标题", "四字标题", "短句短标题", "长句长标题"]
TITLE1 = "祖传三色梅干菜"
TITLE2 = "现剁梅干菜+七揉面皮，饼香到路人驻足"


def run(worker: Path, out_png: Path, kind: str, bg_image: str = "") -> dict:
    payload = {
        "out_png": str(out_png), "title1": TITLE1, "title2": TITLE2,
        "video": str(VIDEO), "ffmpeg": FFMPEG, "fonts_dir": str(FONTS),
        "bg_image": bg_image, "style": {}, "title_kind": kind,
    }
    r = subprocess.run([str(PY), str(worker), "--payload",
                        json.dumps(payload, ensure_ascii=False)],
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=90)
    lines = [x for x in (r.stdout or "").strip().splitlines() if x.startswith("{")]
    if not lines:
        return {"ok": False, "error": (r.stdout or "")[-300:] + (r.stderr or "")[-300:]}
    return json.loads(lines[-1])


def main():
    print("video:", VIDEO.name, VIDEO.exists())
    print("=== 修复后：四档模板排版（底图=视频第一帧）===")
    results = {}
    for k in KINDS:
        out = OUT / f"cover_{k}.png"
        d = run(WORKER, out, k)
        results[k] = d
        print(f"  {k:<8} ok={d.get('ok')} used_frame={d.get('used_frame')} "
              f"layout={d.get('title_kind_layout')} bytes={out.stat().st_size if out.exists() else 0}")
        assert d.get("ok") and d.get("used_frame"), f"{k} failed: {d}"

    # A/B：备份的旧 worker，同样参数 + 模板样张当底图（复现用户截图的叠字）
    bk = (ROOT / Path((ROOT / "ai-video-agent" / "scripts" / "_adr0076_backup_path.txt")
                      .read_text(encoding="utf-8").strip())
          if (ROOT / "ai-video-agent" / "scripts" / "_adr0076_backup_path.txt").exists()
          else None)
    if bk is None:
        import glob
        cands = sorted(glob.glob(str(ROOT / "工程底座" / "ADR0076*备份_*")))
        bk = Path(cands[-1]) if cands else None
    if bk:
        old = bk / "dev_workers" / "cover_worker.py"
        tpl = PKG / "server" / "app" / "static_media" / "cover_templates" / "封面模板1.png"
        if old.exists() and tpl.exists():
            out = OUT / "cover_before_AB.png"
            d = run(old, out, "四字标题", str(tpl))
            print("=== 修复前 A/B（旧 worker + 模板样张底图）===")
            print("  ok=", d.get("ok"), "bytes=", out.stat().st_size if out.exists() else 0,
                  "png=", out.name)

    (OUT / "cover_verify.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print("VERIFY OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
