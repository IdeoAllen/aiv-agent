# -*- coding: utf-8 -*-
"""
叙影 · 品牌标识唯一真源（ADR-0026）。

设计内核：
  取景框（两段旋转对称 L 形）= 帧 / 影
  朱砂声波折线（由左下破框、起伏上升、收于右上）= 叙 / 口播 / 被讲出来的故事
  终点朱砂落点 = 成片
  合起来正好是主张「把想法，讲成一条片子」。

本脚本是唯一几何真源：所有 SVG 的 path 与所有位图（ICO/PNG）都由
下面同一组 48x48 整数坐标点生成，因此前端 logo、favicon、窗口图标、
exe 图标、启动过渡页图标 100% 一致，不再各画各的。

用法（构建机 hermes venv python）：
    python 工程底座/发行包/桌面窗口/make_brand.py

产物：
  ai-video-agent/webapp/public/brand/  logo.svg / favicon.svg / logo-lockup.svg
  工程底座/发行包/桌面窗口/brand/      上述 SVG + app-icon.svg + app.ico + logo.png
  工程底座/发行包/brand-preview.png     品牌规范预览图（仅交付展示，不进产品包）
"""
from __future__ import annotations

import io
import shutil
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent            # 工程底座/发行包/桌面窗口
ROOT = HERE.parent.parent.parent                  # 项目根
FRONT_BRAND = ROOT / "ai-video-agent" / "webapp" / "public" / "brand"
SHARE_BRAND = HERE / "brand"                      # 随桌面窗口一起打进发行包
PREVIEW = HERE.parent / "brand-preview.png"

# ---- 唯一几何真源：48x48 网格上的整数坐标 ----
FRAME_A = [(8, 8), (40, 8), (40, 31)]           # 上边 + 右半边（取景框 L1）
FRAME_B = [(40, 40), (16, 40), (16, 8)]         # 下边 + 左半边（取景框 L2）
WAVE = [(13, 33), (22, 24), (27, 28), (35, 15)]  # 朱砂声波叙事线
DOT = (35, 15, 2.4)                              # 落帧点
FRAME_W, WAVE_W = 3.0, 3.4

INK = "#211F1C"      # 墨
SEAL = "#B23A2E"     # 朱砂
PAPER = "#F6F3EC"    # 纸白
INK3 = "#8C8578"
RULE = "#DCD6C9"


def _d(pts: list[tuple[int, int]]) -> str:
    return "M" + " L".join(f"{x} {y}" for x, y in pts)


def _paths(ink: str) -> str:
    """图形主体：取景框用 ink（单色版传 currentColor），声波/落点固定朱砂。"""
    return (
        f'  <path d="{_d(FRAME_A)}" fill="none" stroke="{ink}" '
        f'stroke-width="{FRAME_W}" stroke-linecap="square" stroke-linejoin="miter"/>\n'
        f'  <path d="{_d(FRAME_B)}" fill="none" stroke="{ink}" '
        f'stroke-width="{FRAME_W}" stroke-linecap="square" stroke-linejoin="miter"/>\n'
        f'  <path d="{_d(WAVE)}" fill="none" stroke="{SEAL}" '
        f'stroke-width="{WAVE_W}" stroke-linecap="round" stroke-linejoin="round"/>\n'
        f'  <circle cx="{DOT[0]}" cy="{DOT[1]}" r="{DOT[2]}" fill="{SEAL}"/>\n'
    )


def svg_mono() -> str:
    """单色透明主标：前端侧栏 / 登录页 / 过渡页，currentColor 适配 6 主题。"""
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 48 48" '
        'role="img" aria-label="叙影">\n'
        "  <!-- 取景框（帧/影）+ 朱砂声波叙事线（叙/口播）+ 落帧点（成片） -->\n"
        + _paths("currentColor") + "</svg>\n"
    )


def svg_icon() -> str:
    """带底应用图标：favicon / 窗口 ico / exe ico / 启动过渡页，自带纸白底不挑背景。"""
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 48 48" '
        'role="img" aria-label="叙影">\n'
        f'  <rect width="48" height="48" rx="11" fill="{PAPER}"/>\n'
        f'  <rect x="1" y="1" width="46" height="46" rx="10" fill="none" '
        f'stroke="{SEAL}" stroke-width="1.6" opacity=".65"/>\n'
        + _paths(INK) + "</svg>\n"
    )


def svg_lockup() -> str:
    """标准组合：图形 + 中文字标 + 拉丁字标（用于说明文档 / 品牌物料）。"""
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 64" '
        'role="img" aria-label="叙影 XUYING">\n'
        '  <g transform="translate(2 8)">' + _paths(INK) + "  </g>\n"
        f'  <text x="66" y="31" fill="{INK}" font-size="25" font-weight="600" '
        'letter-spacing="5" font-family="Songti SC,Noto Serif SC,SimSun,serif">叙影</text>\n'
        f'  <text x="68" y="49" fill="{INK3}" font-size="9" letter-spacing="5" '
        'font-family="Georgia,serif">XUYING</text>\n'
        "</svg>\n"
    )


# ---- 位图渲染：优先 cairosvg（矢量直出，最锐）；缺 libcairo 时按同一坐标 Pillow 兜底 ----
def _pillow_render(size: int, icon: bool) -> Image.Image:
    s = size / 48.0
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    if icon:
        d.rounded_rectangle((0, 0, size - 1, size - 1), radius=int(11 * s), fill=PAPER)
        d.rounded_rectangle((int(1 * s), int(1 * s), size - 1 - int(1 * s),
                             size - 1 - int(1 * s)), radius=int(10 * s),
                            outline=SEAL, width=max(1, int(1.6 * s)))

    def poly(pts, color, width, round_cap=False):
        p = [(int(x * s), int(y * s)) for x, y in pts]
        w = max(1, int(width * s))
        d.line(p, fill=color, width=w, joint="curve")
        if round_cap:
            r = w / 2
            for x, y in p:
                d.ellipse((x - r, y - r, x + r, y + r), fill=color)

    ink = INK if icon else INK
    poly(FRAME_A, ink, FRAME_W)
    poly(FRAME_B, ink, FRAME_W)
    poly(WAVE, SEAL, WAVE_W, round_cap=True)
    cx, cy, r = DOT
    rr = r * s
    d.ellipse((cx * s - rr, cy * s - rr, cx * s + rr, cy * s + rr), fill=SEAL)
    return img


# cairosvg 依赖本机 libcairo；只探测一次，缺则全程用同一坐标的 Pillow 兜底，
# 避免每个尺寸都重复抛错、也保证所有位图与 SVG 严格同源。
_CAIRO_OK = None


def render(svg_text: str, size: int, icon: bool) -> Image.Image:
    global _CAIRO_OK
    if _CAIRO_OK is None:
        try:
            import cairosvg
            cairosvg.svg2png(
                bytestring=b'<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1"/>',
                output_width=1, output_height=1)
            _CAIRO_OK = True
        except Exception as e:
            _CAIRO_OK = False
            print("  [提示] cairosvg 不可用，位图由同一坐标 Pillow 兜底：", type(e).__name__)
    if _CAIRO_OK:
        import cairosvg
        png = cairosvg.svg2png(bytestring=svg_text.encode("utf-8"),
                               output_width=size, output_height=size)
        return Image.open(io.BytesIO(png)).convert("RGBA")
    return _pillow_render(size, icon)


def make_ico(dst: Path, icon_svg: str) -> None:
    # 从 512 矢量直出再 LANCZOS 收到 256，ICO 各尺寸由 Pillow 一次生成
    big = render(icon_svg, 512, icon=True).resize((256, 256), Image.LANCZOS)
    big.save(dst, format="ICO",
             sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])


# ---- 品牌规范预览图（仅交付展示，不进产品包） ----
def _font(size: int, bold: bool = False, serif: bool = False) -> ImageFont.FreeTypeFont:
    cands = []
    if serif:
        cands = ["C:/Windows/Fonts/simsun.ttc", "C:/Windows/Fonts/msyh.ttc"]
    elif bold:
        cands = ["C:/Windows/Fonts/msyhbd.ttc", "C:/Windows/Fonts/msyh.ttc"]
    else:
        cands = ["C:/Windows/Fonts/msyh.ttc"]
    for c in cands:
        if Path(c).exists():
            return ImageFont.truetype(c, size)
    return ImageFont.load_default()


def make_preview(icon_svg: str, mono_svg: str, lockup_svg: str, dst: Path) -> None:
    W, H = 1200, 760
    img = Image.new("RGB", (W, H), PAPER)
    d = ImageDraw.Draw(img)
    f_title, f_sub, f_h, f_s, f_num = (
        _font(32, bold=True), _font(13), _font(15, bold=True), _font(12), _font(11))

    d.text((48, 36), "叙影 · 品牌标识", font=f_title, fill=INK)
    d.text((50, 82), "XUYING   |   把想法，讲成一条片子", font=f_sub, fill=INK3)
    d.line((48, 116, W - 48, 116), fill=RULE, width=1)

    def card(x, y, w, h, title, note):
        d.rounded_rectangle((x, y, x + w, y + h), radius=10, fill="#FFFDF8",
                            outline=RULE, width=1)
        d.text((x + 20, y + 16), title, font=f_h, fill=INK)
        d.text((x + 20, y + 40), note, font=f_s, fill=INK3)

    # 卡片 1：应用图标
    card(48, 140, 336, 320, "应用图标 / App Icon", "窗口 · 任务栏 · exe · favicon")
    ico = render(icon_svg, 200, icon=True)
    img.paste(ico, (48 + 68, 140 + 82), ico)

    # 卡片 2：单色主标（currentColor 在位图里按墨色呈现）
    card(404, 140, 336, 320, "主标 / Monogram", "currentColor，适配 6 套主题")
    mono_p = _pillow_render(168, icon=False)
    img.paste(mono_p, (404 + 84, 140 + 82), mono_p)

    # 卡片 3：标准组合 —— Pillow 直接排版，避免 SVG <text> 在兜底渲染里丢失
    card(760, 140, 392, 320, "标准组合 / Lockup", "图形 + 字标，用于文档与物料")
    lock_mark = _pillow_render(104, icon=False)
    img.paste(lock_mark, (760 + 34, 140 + 96), lock_mark)
    d.text((760 + 152, 140 + 110), "叙影", font=_font(36, bold=True, serif=True), fill=INK)
    d.text((760 + 154, 140 + 164), "X U Y I N G", font=_font(13), fill=INK3)
    d.text((760 + 34, 140 + 232), "把想法，讲成一条片子", font=_font(14), fill=INK3)

    # 缩放一致性矩阵
    d.text((48, 490), "缩放一致性 / Scalability", font=f_h, fill=INK)
    d.text((48, 514), "同一组矢量坐标直出，16px 起仍可辨", font=f_s, fill=INK3)
    x = 48
    for sz, label in [(16, "16"), (32, "32"), (48, "48"), (64, "64"), (128, "128")]:
        d.rounded_rectangle((x, 542, x + 118, 542 + 128), radius=8,
                            fill="#FFFDF8", outline=RULE, width=1)
        small = render(icon_svg, sz, icon=True)
        img.paste(small, (x + (118 - sz) // 2, 542 + (100 - sz) // 2 + 12), small)
        d.text((x, 678), label + " px", font=f_num, fill=INK3)
        x += 130

    # 色卡
    d.text((760, 500), "品牌色 / Palette", font=f_h, fill=INK)
    cx = 760
    for name, hexv, col in [("纸白", PAPER, PAPER), ("墨", INK, INK), ("朱砂", SEAL, SEAL)]:
        d.rectangle((cx, 532, cx + 110, 578), fill=col, outline=RULE, width=1)
        d.text((cx, 586), name, font=f_s, fill=INK)
        d.text((cx, 604), hexv, font=f_num, fill=INK3)
        cx += 122

    d.line((48, 700, W - 48, 700), fill=RULE, width=1)
    d.text((48, 714), "帧（影）× 声波（叙）× 落帧点（成片）   ·   叙影 本地视频工作台",
           font=f_s, fill=INK3)
    img.save(dst)
    print("  预览图:", dst)


def main() -> None:
    FRONT_BRAND.mkdir(parents=True, exist_ok=True)
    SHARE_BRAND.mkdir(parents=True, exist_ok=True)

    mono, icon, lockup = svg_mono(), svg_icon(), svg_lockup()

    (FRONT_BRAND / "logo.svg").write_text(mono, encoding="utf-8")
    (FRONT_BRAND / "favicon.svg").write_text(icon, encoding="utf-8")
    (FRONT_BRAND / "logo-lockup.svg").write_text(lockup, encoding="utf-8")

    for name, text in [("logo.svg", mono), ("favicon.svg", icon),
                       ("app-icon.svg", icon), ("logo-lockup.svg", lockup)]:
        (SHARE_BRAND / name).write_text(text, encoding="utf-8")

    make_ico(SHARE_BRAND / "app.ico", icon)
    render(icon, 512, icon=True).save(SHARE_BRAND / "logo.png")
    make_preview(icon, mono, lockup, PREVIEW)

    print("[品牌资产] 前端:", FRONT_BRAND)
    print("[品牌资产] 共享:", SHARE_BRAND)
    for p in sorted(SHARE_BRAND.iterdir()):
        print("   ", p.name, p.stat().st_size, "bytes")


if __name__ == "__main__":
    main()
