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
#
# ADR-0093：此表降级为「内置回落真值」。正常路径由模板插件契约下发
# `payload.layout`（含 size/lines/y/x/split/color/stroke…），增删封面模板
# 只改插件目录，不再改本文件。契约不可达时才回落到下表，保证零配置包
# 与三包缺文件时产物逐字不变。
TITLE_KIND_LAYOUT = {
    "二字标题": {"size": 250, "lines": 1, "y": [800], "x": [0]},
    "四字标题": {"size": 250, "lines": 2, "y": [645, 944], "x": [-14, 0]},
    "短句短标题": {"size": 130, "lines": 2, "y": [748, 920], "x": [-14, 0]},
    "长句长标题": {"size": 115, "lines": 2, "y": [748, 896], "x": [-14, 0]},
}


def _hex_rgb(v, default=(255, 255, 255)):
    s = str(v or "").lstrip("#")
    if len(s) == 6 and all(c in "0123456789abcdefABCDEF" for c in s):
        return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))
    return default


def _split_lines(split: str, title_kind: str, l1: str, l2: str, single: bool):
    """ADR-0093：字数规则由插件 layout.split 驱动，替代按 title_kind 分支。"""
    if split == "single2" or (not split and single):
        return l1[:2], ""
    if split == "four2x2" or (not split and title_kind == "四字标题"):
        if l2:
            return l1[:2], l2[:2]
        s = l1[:4]
        return s[:2], s[2:4]
    # twoLine（含历史短句/长句）：有第二行用之，否则按 4.0 Ne() 拆行
    if l2:
        return l1, l2
    a, b = _split_two(l1)
    return a, b


# ADR-0083：4.0 coverMake 原文的标题字数权重规则，逐字复刻、不新造。
#   ee(e) = codePoint <= 127 ? 2 : 5；$ = 50 权重上限
#   X(e)  单行按权重截断；Ne(e) 按权重拆成两行
def _cw(ch: str) -> int:
    return 2 if ord(ch) <= 127 else 5


def _limit(text: str, cap: int = 50) -> str:
    out, w = "", 0
    for ch in str(text or ""):
        c = _cw(ch)
        if w + c > cap:
            break
        out += ch
        w += c
    return out


def _split_two(text: str):
    lines, i, w = ["", ""], 0, 0
    for ch in str(text or ""):
        c = _cw(ch)
        if w + c > 50:
            i += 1
            w = 0
            if i >= len(lines):
                break
        lines[i] += ch
        w += c
    return lines


def _font(size: int, fonts_dir: str):
    from PIL import ImageFont
    candidates = [
        # 仅明确可商用：阿里普惠体 / 阿里妈妈数黑体 / 得意黑(OFL-1.1)
        Path(fonts_dir) / "AlibabaPuHuiTi-3-105-Heavy.ttf",
        Path(fonts_dir) / "AlimamaShuHeiTi-Bold.ttf",
        Path(fonts_dir) / "得意黑.otf",
        Path("C:/Windows/Fonts/msyhbd.ttc"),
        Path("C:/Windows/Fonts/msyh.ttc"),
        # Linux 服务器（线上 Web 版）没有 Windows 字体，用发行版自带中文字体兜底
        Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"),
        Path("/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc"),
        Path("/usr/share/fonts/google-noto-cjk/NotoSansCJK-Bold.ttc"),
        Path("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"),
        Path("/usr/share/fonts/wqy-zenhei/wqy-zenhei.ttc"),
    ]
    for c in candidates:
        if c.is_file():
            try:
                return ImageFont.truetype(str(c), size)
            except Exception:
                continue
    return ImageFont.load_default()


def _grab_frame(video: str, out_jpg: str, ffmpeg: str) -> bool:
    """ADR-0076：抽视频第一帧（用户要求封面底图 = 视频第一帧）；首帧不可读时回落第 1 秒。"""
    for t in ("0", "1"):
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
    # ADR-0093：插件契约下发的版式；None 表示「契约不可达」→ 回落内置表。
    plug_layout = p.get("layout")
    if not isinstance(plug_layout, dict) or not plug_layout:
        plug_layout = None
    # 无视频首帧时使用的纯设计底图（插件自带，不含人物/品牌字样）
    design_bg = p.get("design_bg") or ""

    t0 = time.time()
    try:
        from PIL import Image, ImageDraw, ImageFilter

        # ADR-0093：底图优先级 = 用户自定义 > 插件纯设计底图(bgMode=design)
        # > 成片首帧 > 墨色渐变。插件 template.json 里把 bgMode 改成 "frame"
        # 即可回落 4.0 的「视频首帧」行为，无需改代码。
        use_design_bg = False
        frame = None
        if bg_image and Path(bg_image).is_file():
            try:
                frame = Image.open(bg_image).convert("RGB")
            except Exception:
                frame = None
        if (frame is None and plug_layout
                and str(plug_layout.get("bgMode") or "") == "design"
                and design_bg and Path(design_bg).is_file()):
            try:
                frame = Image.open(design_bg).convert("RGB")
                use_design_bg = True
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

        # ADR-0076：底图来自成片首帧时，保留 bottom gradient 保证标题可读。
        # ADR-0093：插件自带的纯设计底图已经排好色块/线框/文字区，不再压暗
        # 覆盖设计（浅色纸白底尤其会被压脏），仅视频首帧/自定义背景才压暗。
        if not use_design_bg:
            grad = Image.new("L", (1, H), 0)
            for yy in range(H):
                k = max(0.0, (yy - H * 0.45) / (H * 0.55))   # lower 55% fades in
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
        # ADR-0093：版式优先取插件契约，缺失才回落 4.0 内置 4 档。
        # 命中契约时用插件声明的字色/描边/阴影/字数规则；未命中保持历史
        # 黄字排版，保证「不改动任何控件」时产物逐字不变。
        layout = plug_layout or TITLE_KIND_LAYOUT.get(title_kind)
        stroke_col = (0, 0, 0)
        shadow_on = True
        if layout:
            fs1 = layout["size"]
            y1 = layout["y"][0]
            y2 = layout["y"][1] if len(layout["y"]) > 1 else y1
            x1 = layout["x"][0]
            x2 = layout["x"][1] if len(layout["x"]) > 1 else 0
            if plug_layout:
                c1 = _rgb("color", _hex_rgb(layout.get("color")))
                ow = max(0, min(int(layout.get("stroke") or 0), 20))
                stroke_col = _hex_rgb(layout.get("strokeColor"), (0, 0, 0))
                shadow_on = bool(layout.get("shadow", True))
            else:
                c1 = _rgb("color", (255, 255, 255))
                ow = 0
            c2 = c1
            single = layout["lines"] == 1
            # ADR-0093：字数规则由 layout.split 驱动，替代按 title_kind 分支。
            max_w = W - 48
            l1, l2 = _limit(title1), _limit(title2)
            txt1, txt2 = _split_lines(str(layout.get("split") or ""),
                                      title_kind, l1, l2, single)
            cover_lines = [txt1, txt2]

            def _fit(text, size):
                s = size
                while s > 20:
                    fo = _font(s, fonts_dir)
                    bb = draw.textbbox((0, 0), text, font=fo, stroke_width=0)
                    if bb[2] - bb[0] <= max_w:
                        return fo
                    s = int(s * 0.88)
                return _font(20, fonts_dir)

            f1 = _fit(txt1, fs1) if txt1 else _font(fs1, fonts_dir)
            f2 = _fit(txt2, fs1) if txt2 else f1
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
            cover_lines = [title1[:16], title2[:22]]

        def _text_center(y, text, font, fill, stroke_w, xoff=0, shadow=False,
                         stroke_fill=(0, 0, 0)):
            if not text:
                return
            bbox = draw.textbbox((0, 0), text, font=font,
                                 stroke_width=stroke_w)
            tw = bbox[2] - bbox[0]
            x = max(24, (W - tw) // 2 + xoff)
            if shadow:
                draw.text((x + 8, y + 10), text, font=font, fill=(0, 0, 0))
            draw.text((x, y), text, font=font, fill=fill,
                      stroke_width=stroke_w, stroke_fill=stroke_fill)

        if not layout:
            try:
                ow = max(0, min(int(style.get("outlineW") if style else 8), 20))
            except (TypeError, ValueError):
                ow = 8
        if layout:
            _text_center(y1, txt1, f1, c1, ow, x1, shadow_on, stroke_col)
            if not single and txt2:
                _text_center(y2, txt2, f2, c2, ow, x2, shadow_on, stroke_col)
        else:
            _text_center(y1, title1[:16], f1, c1, ow, x1, False)
            if not single:
                _text_center(y2, title2[:22], f2, c2,
                             max(0, ow - 3), x2, False)

        Path(out_png).parent.mkdir(parents=True, exist_ok=True)
        bg.save(out_png, "PNG")
        print(json.dumps({"ok": True, "png": out_png,
                          "w": W, "h": H, "used_frame": frame is not None,
                          "title_kind": title_kind,
                          "title_kind_layout": layout or None,
                          "cover_lines": cover_lines,
                          "elapsed_sec": round(time.time() - t0, 1)},
                         ensure_ascii=False))
        return 0
    except Exception as e:
        print(json.dumps({"ok": False, "error": str(e)[:600]}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
