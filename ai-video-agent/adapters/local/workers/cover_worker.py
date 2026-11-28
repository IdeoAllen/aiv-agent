"""封面 worker：Pillow 渲染 1080x1920 竖版封面（ADR-0008）。

复用本机 3.11 venv（Pillow 12）。底图优先取成片首帧（ffmpeg 抽帧），
没有视频时用墨色渐变纯排版（设计语言「留白叙事」）。标题两行：主标题大字 + 副标题。
字体仅取「明确可商用」来源（阿里普惠体 / 阿里妈妈数黑体 / 得意黑 OFL-1.1），
授权不明的字体一律不进入候选；回退系统微软雅黑。详见 docs/素材与字体授权清单.md。

用法：
    python cover_worker.py --payload '{...}'
输出：stdout 最后一行 JSON {"ok":true, "png":..., "elapsed_sec":...}
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

W, H = 1080, 1920


# ADR-0036：4.0 coverMake 的「二字/四字/短句/长句标题」是封面
# drawTextSettings 排版预设，不是 LLM 生成类型（取证：4.0
# dist/assets/coverMake-*.js 的 templateOptions）。字号/行数/y 坐标逐字照抄。
TITLE_KIND_LAYOUT = {
    "二字标题": {"size": 250, "lines": 1, "y": [800], "x": [0]},
    "四字标题": {"size": 250, "lines": 2, "y": [645, 944], "x": [-14, 0]},
    "短句短标题": {"size": 130, "lines": 2, "y": [748, 920], "x": [-14, 0]},
    "长句长标题": {"size": 115, "lines": 2, "y": [748, 896], "x": [-14, 0]},
}


def _font(size: int, fonts_dir: str):
    from PIL import ImageFont
    candidates = [
        # 仅明确可商用：阿里普惠体 / 阿里妈妈数黑体 / 得意黑(OFL-1.1)
        Path(fonts_dir) / "AlibabaPuHuiTi-3-105-Heavy.ttf",
        Path(fonts_dir) / "AlimamaShuHeiTi-Bold.ttf",
        Path(fonts_dir) / "得意黑.otf",
        Path("C:/Windows/Fonts/msyhbd.ttc"),
        Path("C:/Windows/Fonts/msyh.ttc"),
    ]
    for c in candidates:
        if c.is_file():
            try:
                return ImageFont.truetype(str(c), size)
            except Exception:
                continue
    return ImageFont.load_default()


def _grab_frame(video: str, out_jpg: str, ffmpeg: str) -> bool:
    """抽第 1 秒处一帧（视频短于 1 秒时抽首帧）。"""
    for t in ("1", "0"):
        r = subprocess.run(
            [ffmpeg, "-y", "-ss", t, "-i", video, "-frames:v", "1",
             "-q:v", "2", out_jpg],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=60)
        if r.returncode == 0 and Path(out_jpg).is_file():
            return True
    return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--payload", required=True)
    args = ap.parse_args()
    try:
        p = json.loads(args.payload)
    except json.JSONDecodeError as e:
        print(json.dumps({"ok": False, "error": f"payload JSON 无效: {e}"}, ensure_ascii=False))
        return 2

    out_png = p.get("out_png") or ""
    if not out_png:
        print(json.dumps({"ok": False, "error": "缺少 out_png"}, ensure_ascii=False))
        return 2
    title1 = (p.get("title1") or "").strip()
    title2 = (p.get("title2") or "").strip()
    video = p.get("video") or ""
    ffmpeg = p.get("ffmpeg") or "ffmpeg"
    fonts_dir = p.get("fonts_dir") or ""
    # ADR-0036：4.0 coverMake 页模板底图 / 自定义背景 / 文字样式
    bg_image = p.get("bg_image") or ""
    style = p.get("style") or {}
    title_kind = str(p.get("title_kind") or "").strip()

    t0 = time.time()
    try:
        from PIL import Image, ImageDraw, ImageFilter

        frame = None
        # 4.0 封面：用户选了模板/自定义背景就用它，否则回落成片首帧
        if bg_image and Path(bg_image).is_file():
            try:
                frame = Image.open(bg_image).convert("RGB")
            except Exception:
                frame = None
        if frame is None and video and Path(video).is_file():
            tmp = str(Path(out_png).with_suffix(".frame.jpg"))
            if _grab_frame(video, tmp, ffmpeg):
                try:
                    frame = Image.open(tmp).convert("RGB")
                except Exception:
                    frame = None

        if frame is not None:
            # cover 裁切到 1080x1920
            sw, sh = frame.size
            scale = max(W / sw, H / sh)
            frame = frame.resize((int(sw * scale + 0.5), int(sh * scale + 0.5)))
            sw, sh = frame.size
            x, y = (sw - W) // 2, (sh - H) // 2
            bg = frame.crop((x, y, x + W, y + H))
        else:
            bg = Image.new("RGB", (W, H), (33, 31, 28))
            d = ImageDraw.Draw(bg)
            top, bottom = (33, 31, 28), (62, 56, 47)
            for yy in range(H):
                k = yy / H
                d.line([(0, yy), (W, yy)],
                       fill=tuple(int(top[i] + (bottom[i] - top[i]) * k) for i in range(3)))

        # 底部压暗渐变，保证文字可读
        grad = Image.new("L", (1, H), 0)
        for yy in range(H):
            k = max(0.0, (yy - H * 0.45) / (H * 0.55))   # 下 55% 渐显
            grad.putpixel((0, yy), int(200 * k))
        shade = Image.new("RGB", (W, H), (0, 0, 0))
        bg = Image.composite(shade, bg, grad.resize((W, H)))

        draw = ImageDraw.Draw(bg)
        # 主标题：默认黄 + 黑描边（历史一致）；用户改过 style 则套用
        def _rgb(key, default):
            v = str(style.get(key) or "").lstrip("#")
            if len(v) == 6 and all(c in "0123456789abcdefABCDEF" for c in v):
                return (int(v[0:2], 16), int(v[2:4], 16), int(v[4:6], 16))
            return default
        c1 = _rgb("color", (255, 210, 76))
        c2 = (255, 255, 255)
        # ADR-0036：命中 4.0 封面标题类型预设时，用复刻对象的字号/行数/
        # 坐标（白字 + 黑阴影 8/10 + 无描边）；未命中保持历史黄字排版，
        # 保证「不改动任何控件」时产物逐字不变。
        layout = TITLE_KIND_LAYOUT.get(title_kind)
        if layout:
            fs1 = layout["size"]
            f1 = _font(fs1, fonts_dir)
            f2 = _font(fs1, fonts_dir)
            y1 = layout["y"][0]
            y2 = layout["y"][1] if len(layout["y"]) > 1 else y1
            x1 = layout["x"][0]
            x2 = layout["x"][1] if len(layout["x"]) > 1 else 0
            c1 = _rgb("color", (255, 255, 255))
            c2 = c1
            ow = 0
            single = layout["lines"] == 1
        else:
            try:
                fs1 = max(24, min(int(style.get("size") or 104), 200))
            except (TypeError, ValueError):
                fs1 = 104
            f1 = _font(fs1, fonts_dir)
            f2 = _font(max(20, int(fs1 * 0.62)), fonts_dir)
            y1, y2 = int(H * 0.60), int(H * 0.78)
            x1, x2 = 0, 0
            single = False

        def _text_center(y, text, font, fill, stroke_w, xoff=0, shadow=False):
            if not text:
                return
            bbox = draw.textbbox((0, 0), text, font=font,
                                 stroke_width=stroke_w)
            tw = bbox[2] - bbox[0]
            x = max(24, (W - tw) // 2 + xoff)
            if shadow:
                draw.text((x + 8, y + 10), text, font=font, fill=(0, 0, 0))
            draw.text((x, y), text, font=font, fill=fill,
                      stroke_width=stroke_w, stroke_fill=(0, 0, 0))

        if not layout:
            try:
                ow = max(0, min(int(style.get("outlineW") if style else 8), 20))
            except (TypeError, ValueError):
                ow = 8
        _text_center(y1, title1[:16], f1, c1, ow, x1, bool(layout))
        if not single:
            _text_center(y2, title2[:22], f2, c2,
                         max(0, ow - 3), x2, bool(layout))

        Path(out_png).parent.mkdir(parents=True, exist_ok=True)
        bg.save(out_png, "PNG")
        print(json.dumps({"ok": True, "png": out_png,
                          "w": W, "h": H, "used_frame": frame is not None,
                          "title_kind": title_kind,
                          "title_kind_layout": layout or None,
                          "elapsed_sec": round(time.time() - t0, 1)},
                         ensure_ascii=False))
        return 0
    except Exception as e:
        print(json.dumps({"ok": False, "error": str(e)[:600]}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
