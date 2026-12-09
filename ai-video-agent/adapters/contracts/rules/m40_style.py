"""4.0 字幕样式模板 → 本产品 ASS Style（ADR-0014 规则资产复用，可选启用）。

来源：`上游参考实现模板目录（已本地化）/`
明文 26 个 json 已落盘到 `m40_templates/`。

**为什么不默认启用**：
- 4.0 的 `FontUrl` 指向其本地 `127.0.0.1:35005/files/fonts/` 服务，
  字体文件不随本产品分发，libass 找不到时会回退系统字体；
- 4.0 用 0~1 相对坐标 + 自己的图层渲染器，ASS 只有 MarginV/Alignment，
  精细布局（Y、TextWidth、advanced_layout_patterns）无法无损映射。

因此只映射**可无损迁移的字段**：字体名 / 字号 / 颜色 / 描边 / 阴影 / 对齐，
由 `editor` 在 `params.subtitle_template` 显式指定时启用，默认仍是原有样式。

用法：
    from adapters.contracts.rules import m40_style
    s = m40_style.ass_style("template3/subtitle.json")
    line = m40_style.style_line(s)
"""
from __future__ import annotations

import json
import re
import urllib.parse
from pathlib import Path
from typing import Any, Dict, Optional

RULES = Path(__file__).resolve().parent / "m40_templates"

# 4.0 Alignment → ASS numpad alignment（1-9）
ALIGN = {
    "TopLeft": 7, "TopCenter": 8, "TopRight": 9,
    "MiddleLeft": 4, "MiddleCenter": 5, "MiddleRight": 6,
    "BottomLeft": 1, "BottomCenter": 2, "BottomRight": 3,
}

DEFAULT_STYLE_LINE = (
    "Style: Default,Microsoft YaHei,64,&H00FFFFFF,&H000000FF,&H00000000,"
    "&H80000000,-1,0,0,0,100,100,0,0,1,3,1,2,60,60,180,1")

# 前端共用 style 的对齐取值 → ASS numpad（本产品字幕统一底部）
UI_ALIGN = {"左对齐": 1, "居中": 2, "右对齐": 3}


def _num(v: Any, default: int, lo: int, hi: int) -> int:
    try:
        return max(lo, min(int(v), hi))
    except (TypeError, ValueError):
        return default


def ass_style_from_ui(ui: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """前端共用 style 对象（webapp/src/stores/flow.ts）→ ASS Style dict。

    ADR-0018：Step4 的字幕样式控件此前只写 localStorage、后端零接收。
    前端只在用户显式改过样式时才提交本对象，因此这里不做「是否默认」
    判定 —— 未提交时 editor 仍走 DEFAULT_STYLE_LINE，行为逐字不变。
    """
    if not isinstance(ui, dict) or not ui:
        return None
    font = str(ui.get("font") or "").strip()
    return {
        "fontname": _font_name(font) if font else "Microsoft YaHei",
        "fontsize": _num(ui.get("size"), 64, 8, 200),
        "primary": _bgr(str(ui.get("color") or "#FFFFFF")),
        "outline_colour": _bgr(str(ui.get("outline") or "#000000")),
        # 保留 ASS 默认的 0x80 半透明 alpha，避免用户只改字号时阴影变实心块
        "back": "&H80" + _bgr(str(ui.get("shadow") or "#000000"))[4:],
        "bold": -1,
        "border_style": 1,
        "outline": _num(ui.get("outlineW"), 2, 0, 20),
        "shadow": max(_num(ui.get("shadowX"), 0, 0, 20),
                      _num(ui.get("shadowY"), 0, 0, 20)),
        "alignment": UI_ALIGN.get(str(ui.get("align") or "居中"), 2),
        # ADR-0096：界面「字幕左右边距」此前误映射为 margin_v（垂直），
        # 导致「左右边距 40」把字幕顶到距底 40px、与所见设定不一致。
        # 改为 MarginL/MarginR；垂直 MarginV 固定 180（与 DEFAULT_STYLE_LINE
        # 同口径，成片字幕默认仍距底 180px）。
        "margin_lr": _num(ui.get("margin"), 60, 0, 600),
        "margin_v": 180,
        "source": "ui/style",
    }


def _bgr(hex_color: str) -> str:
    """#RRGGBB → ASS &H00BBGGRR（ASS 通道顺序是 BGR）。"""
    s = (hex_color or "#FFFFFF").lstrip("#")
    if len(s) != 6 or not re.fullmatch(r"[0-9a-fA-F]{6}", s):
        return "&H00FFFFFF"
    return "&H00" + s[4:6] + s[2:4] + s[0:2]


def _font_name(url: str) -> str:
    name = urllib.parse.unquote((url or "").rsplit("/", 1)[-1])
    return re.sub(r"\.(ttf|otf|ttc)$", "", name, flags=re.I) or "Microsoft YaHei"


def ass_style(rel: str) -> Optional[Dict[str, Any]]:
    """读 4.0 subtitle.json（相对 m40_templates 的路径）→ ASS Style 字段 dict。

    路径做白名单校验，防止传入绝对路径读到规则目录之外。
    """
    p = (RULES / (rel or "")).resolve()
    if not p.is_file() or RULES.resolve() not in p.parents:
        return None
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None
    if not isinstance(d, list) or not d:
        return None
    info = (d[0].get("template_info") or [{}])[0]
    if not isinstance(info, dict) or not info:
        return None
    effects = info.get("SubtitleEffects") or []
    bord = 3.0
    for e in effects:
        if isinstance(e, dict) and e.get("Type") == "Shadow" \
                and isinstance(e.get("Bord"), (int, float)):
            bord = float(e["Bord"])
            break
    return {
        "fontname": _font_name(str(info.get("FontUrl") or "")),
        "fontsize": int(info.get("FontSize") or 64),
        "primary": _bgr(str(info.get("FontColor") or "#FFFFFF")),
        "outline_colour": _bgr(str(info.get("BackColour") or "#000000")),
        "back": "&H80000000",
        "bold": -1,
        "border_style": int(info.get("BorderStyle") or 1),
        "outline": max(0, round(bord)),
        "shadow": int(info.get("Shadow") or 0),
        "alignment": ALIGN.get(str(info.get("Alignment") or "BottomCenter"), 2),
        "margin_lr": 60,
        "margin_v": 180,
        "source": "compat/" + (rel or "subtitle.json"),
    }


def style_line(s: Dict[str, Any]) -> str:
    return (
        "Style: Default,{fontname},{fontsize},{primary},&H000000FF,"
        "{outline_colour},{back},{bold},0,0,0,100,100,0,0,"
        "{border_style},{outline},{shadow},{alignment},"
        "{margin_lr},{margin_lr},{margin_v},1"
    ).format(**s)
