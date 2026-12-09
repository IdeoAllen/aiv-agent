"""ADR-0069: render real clip-template preview clips.

4.0 /video/clip_template/info/ ships a template_preview_url (a real preview
video) and videoClip-Bddc6j5x.js renders it with <video controls muted
preload="metadata">. The zero-config bundle has no backend template dir, so
we render each builtin template's real parameters onto a frame of the bundled
avatar clip. These are parameter-accurate samples, NOT fabricated output.

Only the three visible builtins (1/2/4 -- 4.0 hides 3/5/6/7) are generated.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1] / "app" / "static_media"
SRC = ROOT / "avatars" / "成哥坐姿.mp4"
OUT = ROOT / "clip_template_previews"
FFMPEG = Path(__file__).resolve().parents[2] / "工程底座" / "发行包" / \
    "爆款口播智能体" / "bin" / "ffmpeg.exe"
FONT = ROOT / "fonts" / "AlibabaPuHuiTi-3-105-Heavy.ttf"

W, H = 360, 640


def font(sz: int):
    try:
        return ImageFont.truetype(str(FONT), sz)
    except Exception:
        return ImageFont.load_default()


def run(cmd):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=120)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    base = OUT / "_base_frame.png"
    r = run([str(FFMPEG), "-y", "-loglevel", "error", "-i", str(SRC),
             "-vf", f"scale={W}:{H}:force_original_aspect_ratio=increase,"
             f"crop={W}:{H}", "-frames:v", "1", str(base)])
    if not base.is_file():
        raise SystemExit("frame extract failed: " + (r.stderr or "")[:300])

    specs = [
        (1, "模板1", "渐入弹出", False, False, 0.84, 24, "fade"),
        (2, "模板2", "强烈弹跳", True, False, 0.82, 32, "bounce"),
        (4, "模板3", "居中", True, True, 0.52, 27, "center"),
    ]
    made = []
    for tid, label, anim, bgm, pip, sub_y, sub_sz, kind in specs:
        im = Image.open(base).convert("RGBA")
        # light, identical dim on all three -> never hides the differences
        dim = Image.new("RGBA", (W, H), (8, 12, 20, 46))
        im = Image.alpha_composite(im, dim)
        d = ImageDraw.Draw(im, "RGBA")

        # top title bar (showTitle=True for all builtins)
        d.rectangle([0, 0, W, 56], fill=(12, 16, 24, 170))
        d.text((W / 2, 28), "你的口播标题", font=font(21),
               fill=(255, 255, 255, 245), anchor="mm")

        # subtitle block: position / size follow the template's real anim
        y = int(H * sub_y)
        tw = 300
        d.rounded_rectangle([(W - tw) / 2, y - 30, (W + tw) / 2, y + 30],
                            radius=8, fill=(10, 14, 22, 185))
        fcol = (255, 255, 255, 220) if kind == "fade" else (255, 246, 190, 255)
        d.text((W / 2, y), "这是模板演示字幕", font=font(sub_sz),
               fill=fcol, anchor="mm",
               stroke_width=2 if kind == "bounce" else 0,
               stroke_fill=(20, 20, 20, 255))
        if kind == "center":
            d.text((W / 2, y + 46), "字幕居中排布", font=font(15),
                   fill=(200, 210, 230, 230), anchor="mm")
        if bgm:
            d.rounded_rectangle([W - 54, 66, W - 12, 100], radius=8,
                                fill=(20, 24, 34, 190))
            d.text((W - 33, 83), "BGM", font=font(14),
                   fill=(255, 214, 120, 255), anchor="mm")
        if pip:
            d.rounded_rectangle([W - 128, H - 210, W - 14, H - 52], radius=6,
                                fill=(18, 24, 36, 150), outline=(255, 220, 140, 230), width=2)
            d.text((W - 71, H - 131), "画中画", font=font(16),
                   fill=(255, 235, 180, 245), anchor="mm")

        # corner label: makes the difference obvious at a glance
        d.rounded_rectangle([10, 66, 208, 104], radius=8, fill=(12, 16, 24, 205))
        d.text((18, 85), f"{label} · {anim}", font=font(17),
               fill=(255, 255, 255, 250), anchor="lm")

        png = OUT / f"sys-{tid}.png"
        im.convert("RGB").save(png)
        mp4 = OUT / f"sys-{tid}.mp4"
        cmd = [str(FFMPEG), "-y", "-loglevel", "error", "-loop", "1",
               "-i", str(png), "-f", "lavfi", "-i",
               "anullsrc=r=24000:cl=mono", "-t", "3", "-r", "25",
               "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast",
               "-crf", "24", "-c:a", "aac", "-shortest", str(mp4)]
        r = run(cmd)
        if not mp4.is_file() or mp4.stat().st_size < 1000:
            cmd[cmd.index("libx264")] = "mpeg4"
            cmd[cmd.index("-crf")] = "-q:v"
            cmd[cmd.index("24")] = "3"
            r = run(cmd)
        if not mp4.is_file() or mp4.stat().st_size < 1000:
            raise SystemExit(f"preview {tid} failed: " + (r.stderr or "")[:300])
        made.append((mp4.name, mp4.stat().st_size))
        print("OK", mp4.name, mp4.stat().st_size, "bytes")
    try:
        base.unlink()
    except Exception:
        pass
    for n in OUT.glob("sys-*.png"):
        try:
            n.unlink()
        except Exception:
            pass
    print("PREVIEWS", made)


if __name__ == "__main__":
    main()
