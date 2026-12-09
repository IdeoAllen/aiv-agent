# -*- coding: utf-8 -*-
"""ADR-0096: render clip-template previews with REAL burned subtitle motion.

ADR-0069 的旧样片是 `-loop 1 -i png` 的 3 秒静帧，「渐入弹出/强烈弹跳」
只是角标文字，用户看不出特效差别（成哥反馈图②）。

本脚本改为：Pillow 只画静态层（顶部标题条 / BGM / 画中画 / 角标），
字幕动效用 ffmpeg ass 滤镜烧进成片，标签与真实出片同源
（adapters/local/video_fx.py::ass_event_prefix）：
  渐入弹出 = {\\fad(220,110)}
  强烈弹跳 = {\\fscx60\\fscy60\\t(0,120,\\fscx115\\fscy115)\\t(120,250,\\fscx100\\fscy100)}
  居中     = 无逐句标签（仅对齐，样式 Alignment=2）
3 秒 25fps，字幕分 3 句轮播，每句重新触发动效，一眼可辨。

4.0 原文（videoClip-Bddc6j5x.js yl）：
  fade_pop      {\\fad(300,0)\\fscx50\\fscy50\\t(0,300,\\fscx115\\fscy115)\\t(300,500,\\fscx100\\fscy100)}
  strong_bounce {\\fad(100,0)\\fscx30\\fscy30\\t(0,200,\\fscx120\\fscy120)\\t(200,400,\\fscx100\\fscy100)}
我方 editor 按可无损迁移实现为上述简化标签，样片如实用我方真实标签。
"""
from __future__ import annotations

import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1] / "app" / "static_media"
SRC = ROOT / "avatars" / "成哥坐姿.mp4"
OUT = ROOT / "clip_template_previews"
FFMPEG = Path(__file__).resolve().parents[2] / "工程底座" / "发行包" / \
    "一念口播智能体" / "bin" / "ffmpeg.exe"
FONT = ROOT / "fonts" / "AlibabaPuHuiTi-3-105-Heavy.ttf"

W, H = 360, 640

# 与 video_fx.ass_event_prefix 完全一致的逐句动效标签
TAG_FADE = r"{\fad(220,110)}"
TAG_BOUNCE = (r"{\fscx60\fscy60\t(0,120,\fscx115\fscy115)"
              r"\t(120,250,\fscx100\fscy100)}")


def font(sz: int):
    try:
        return ImageFont.truetype(str(FONT), sz)
    except Exception:
        return ImageFont.load_default()


def run(cmd, cwd=None):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=180,
                          encoding="utf-8", errors="replace", cwd=cwd)


def ass_header() -> str:
    # 样式与真实出片口径一致：白字黑边、底部居中（MarginV 按预览分辨率折算）
    return f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Microsoft YaHei,30,&H00FFFFFF,&H000000FF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,2,1,2,20,20,96,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def ts(sec: float) -> str:
    m, s = divmod(sec, 1)
    mm = int(sec // 1)
    return f"0:00:{int(sec):02d}.{int(round((sec % 1) * 100)):02d}"


def build_ass(tag: str, lines: list) -> str:
    ev = []
    for i, txt in enumerate(lines):
        start = 0.10 + i * 0.95
        end = start + 0.85
        ev.append(f"Dialogue: 0,{ts(start)},{ts(end)},Default,,0,0,0,,{tag}{txt}")
    return ass_header() + "\n".join(ev) + "\n"


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    base = OUT / "_base_frame.png"
    r = run([str(FFMPEG), "-y", "-loglevel", "error", "-i", str(SRC),
             "-vf", f"scale={W}:{H}:force_original_aspect_ratio=increase,"
             f"crop={W}:{H}", "-frames:v", "1", str(base)])
    if not base.is_file():
        raise SystemExit("frame extract failed: " + (r.stderr or "")[:300])

    # (模板id, 角标, 动效名, bgm, pip, 逐句动效标签, 字幕轮播行)
    specs = [
        (1, "模板1", "渐入弹出", False, False, TAG_FADE,
         ["字幕渐入弹出", "每句重新触发", "淡入 + 淡出"]),
        (2, "模板2", "强烈弹跳", True, False, TAG_BOUNCE,
         ["字幕强烈弹跳", "缩放弹入 110%", "回弹到 100%"]),
        (4, "模板3", "居中", True, True, "",
         ["字幕居中排布", "底部居中对齐", "无逐句动效"]),
    ]
    made = []
    for tid, label, anim, bgm, pip, tag, lines in specs:
        im = Image.open(base).convert("RGBA")
        # 轻度压暗统一三张，不掩盖差别
        dim = Image.new("RGBA", (W, H), (8, 12, 20, 46))
        im = Image.alpha_composite(im, dim)
        d = ImageDraw.Draw(im, "RGBA")

        # 顶部标题条（三个内置模板 showTitle 均为 True）
        d.rectangle([0, 0, W, 56], fill=(12, 16, 24, 170))
        d.text((W / 2, 28), "你的口播标题", font=font(21),
               fill=(255, 255, 255, 245), anchor="mm")

        if bgm:
            d.rounded_rectangle([W - 54, 66, W - 12, 100], radius=8,
                                fill=(20, 24, 34, 190))
            d.text((W - 33, 83), "BGM", font=font(14),
                   fill=(255, 214, 120, 255), anchor="mm")
        if pip:
            d.rounded_rectangle([W - 128, H - 210, W - 14, H - 52], radius=6,
                                fill=(18, 24, 36, 150),
                                outline=(255, 220, 140, 230), width=2)
            d.text((W - 71, H - 131), "画中画", font=font(16),
                   fill=(255, 235, 180, 245), anchor="mm")

        # 角标：一眼分辨模板参数
        d.rounded_rectangle([10, 66, 208, 104], radius=8, fill=(12, 16, 24, 205))
        d.text((18, 85), f"{label} · {anim}", font=font(17),
               fill=(255, 255, 255, 250), anchor="lm")

        png = OUT / f"sys-{tid}.png"
        im.convert("RGB").save(png)

        # 字幕动效烧录：与真实成片同源标签
        ass = OUT / f"sys-{tid}.ass"
        ass.write_text(build_ass(tag, lines), encoding="utf-8")

        mp4 = OUT / f"sys-{tid}.mp4"
        # ass 滤镜用相对文件名 + cwd=OUT：ass 路径含中文目录时部分
        # ffmpeg 构建读不到，cwd 固定在样片目录最稳。
        vf = f"ass={ass.name}"
        cmd = [str(FFMPEG), "-y", "-loglevel", "error", "-loop", "1",
               "-i", str(png), "-f", "lavfi", "-i",
               "anullsrc=r=24000:cl=mono", "-t", "3", "-r", "25",
               "-vf", vf, "-c:v", "libx264", "-pix_fmt", "yuv420p",
               "-preset", "ultrafast", "-crf", "24",
               "-c:a", "aac", "-shortest", str(mp4)]
        r = run(cmd, cwd=str(OUT))
        if r.stderr.strip():
            print("ffmpeg stderr:", r.stderr[:400])
        if not mp4.is_file() or mp4.stat().st_size < 1000:
            raise SystemExit(f"preview {tid} failed: " + (r.stderr or "")[:400])
        made.append((mp4.name, mp4.stat().st_size))
        print("OK", mp4.name, mp4.stat().st_size, "bytes")

    for pat in ("_base_frame.png", "sys-*.png", "sys-*.ass"):
        for n in OUT.glob(pat):
            try:
                n.unlink()
            except Exception:
                pass
    print("PREVIEWS", made)


if __name__ == "__main__":
    main()
