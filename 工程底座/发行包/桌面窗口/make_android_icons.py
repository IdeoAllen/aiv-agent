"""把当前品牌图标同步到手机端（Android）启动图标。

背景（2026-12-18）：桌面 exe 的图标停留在构建那天的旧 logo，手机端的
mipmap 更是 11-26 的旧图。品牌换过之后，必须由同一份 SVG 重新生成，
否则客户在手机和应用列表里看到的还是老标志。

用法：python make_android_icons.py
输出：ai-video-agent/mobile-shell/android/app/src/main/res/mipmap-*/ic_launcher*.png
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image

from make_brand import render, svg_icon

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
RES = ROOT / "ai-video-agent" / "mobile-shell" / "android" / "app" / "src" / "main" / "res"

# 传统图标边长（mdpi 为基准 48dp）
DENSITIES = {
    "mipmap-mdpi": 48,
    "mipmap-hdpi": 72,
    "mipmap-xhdpi": 96,
    "mipmap-xxhdpi": 144,
    "mipmap-xxxhdpi": 192,
}
# 自适应图标前景：108dp，图形占安全区约 66%，否则会被系统裁掉边缘
ADAPTIVE = {
    "mipmap-mdpi": 108,
    "mipmap-hdpi": 162,
    "mipmap-xhdpi": 216,
    "mipmap-xxhdpi": 324,
    "mipmap-xxxhdpi": 432,
}


def main() -> None:
    icon_svg = svg_icon()
    if not RES.is_dir():
        raise SystemExit(f"找不到 Android 资源目录：{RES}")
    for folder, size in DENSITIES.items():
        d = RES / folder
        d.mkdir(parents=True, exist_ok=True)
        render(icon_svg, size, icon=True).save(d / "ic_launcher.png")
    for folder, size in ADAPTIVE.items():
        d = RES / folder
        d.mkdir(parents=True, exist_ok=True)
        glyph = render(icon_svg, int(size * 0.66), icon=True)
        bg = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        bg.paste(glyph, ((size - glyph.width) // 2, (size - glyph.height) // 2), glyph)
        bg.save(d / "ic_launcher_foreground.png")
    print("[手机端] 已按当前品牌重生成", len(DENSITIES) + len(ADAPTIVE), "个图标文件")


if __name__ == "__main__":
    main()
