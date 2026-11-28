"""逐帧复刻 · 4.0 videoClip 页的真实出片效果层（ADR-0036）。

4.0 的「顶部标题 / 画中画 / 字幕动效 / 剪辑模板 / 自定义剪辑 / 上传视频 /
剪辑方式」都是真实参与 ffmpeg 出片的（见 videoClip-Bddc6j5x.js 逐帧取证）。
本模块用**本产品自带的 ffmpeg + libass** 复刻这些效果，不依赖商业引擎、
不新增任何界面元素：只把 flow.ts 已有的控件值装配成 ffmpeg 滤镜链。

设计约束：
- 纯函数：输入 params dict，输出 (额外输入文件, filter_complex 片段, 标注 dict)。
  不跑子进程、不读写文件（路径校验除外），便于离线逐帧断言。
- 默认值与历史行为逐字一致：所有效果默认关闭，未启用时返回空滤镜，
  editor 的既有命令一字不改。
- 参数限幅防注入：坐标/尺寸/时长/字号一律 clamp；文本经 _esc() 转义。
- URL→本机路径：/media-uploads/、/media/、/artifacts/ 三类静态挂载统一解析，
  与 editor._bgm_path 同口径，读不到就跳过该效果（不伪造、不报错出片失败）。
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import engines

STATIC_MEDIA = engines.STATIC_MEDIA_DIR


# ---------- URL → 本机路径（4.0 素材是本地绝对路径，本产品是自包含静态挂载）----------

def resolve_media(url: Any, data_dir: Optional[Path] = None,
                  artifacts_dir: Optional[Path] = None) -> Optional[str]:
    """把前端素材 URL 解析成本机真实文件路径；找不到返回 None。

    挂载口径（app/main.py）：
      /media-uploads/xxx → DATA_DIR/uploads/xxx
      /media/xxx         → app/static_media/xxx
      /artifacts/xxx     → DATA_DIR/artifacts/xxx
    也接受已是本机绝对路径的情形（兼容 4.0 语义）。
    """
    u = str(url or "").strip()
    if not u:
        return None
    # 已是绝对路径
    p = Path(u)
    if p.is_absolute() and p.is_file():
        return str(p)
    # 去掉查询串
    u = u.split("?", 1)[0].split("#", 1)[0]
    import os
    dd = data_dir or Path(os.environ.get("AIV_DATA_DIR") or "")
    ad = artifacts_dir or (dd / "artifacts")
    table = (
        ("/media-uploads/", dd / "uploads"),
        ("/media/", STATIC_MEDIA),
        ("/artifacts/", ad),
    )
    for prefix, base in table:
        if u.startswith(prefix):
            rel = u[len(prefix):]
            try:
                from urllib.parse import unquote
                rel = unquote(rel)
            except Exception:
                pass
            cand = base / rel
            if cand.is_file():
                return str(cand)
    return None


# ---------- 参数限幅 ----------

def _num(v: Any, default: float, lo: float, hi: float) -> float:
    try:
        return max(lo, min(float(v), hi))
    except (TypeError, ValueError):
        return default


def _int(v: Any, default: int, lo: int, hi: int) -> int:
    return int(_num(v, default, lo, hi))


def _esc(text: str) -> str:
    """ffmpeg drawtext 文本转义：反斜杠、冒号、百分号、单引号、换行。"""
    s = str(text or "").replace("\\", r"\\").replace(":", r"\:")
    s = s.replace("%", r"\%").replace("'", r"\'")
    s = s.replace("\r", " ").replace("\n", r"\N")
    return s


def _is_video(path: str) -> bool:
    return bool(re.search(r"\.(mp4|mov|mkv|avi|webm|flv|wmv)$", path, re.I))


def _is_image(path: str) -> bool:
    return bool(re.search(r"\.(jpg|jpeg|png|gif|webp|bmp)$", path, re.I))


# ---------- 字幕动效（4.0「渐入弹出 / 强烈弹跳 / 左对齐 / 居中 / 右对齐」）----------

ANIM_FADE = "渐入弹出"
ANIM_BOUNCE = "强烈弹跳"
ANIM_ALIGN = {"左对齐": 1, "居中": 2, "右对齐": 3}


def ass_anim_override(anim: Any) -> Optional[Dict[str, Any]]:
    """把 4.0 字幕动效映射成 ASS 可无损实现的覆盖效果。

    返回 dict（供 editor._srt_to_ass 使用）：
      align     : 对齐类动效覆盖 ASS alignment（1/2/3 底部）
      fade_ms   : 渐入弹出 → {\fad(a,b)} 每句淡入淡出
      bounce    : 强烈弹跳 → {\t(...\fscx..\fscy..)} 缩放弹跳
    说明：4.0 用自研渲染器做像素级弹跳，ASS 只能近似（缩放变换），
    这里如实按可无损/可近似迁移实现，不做假承诺。默认空动效返回 None。
    """
    a = str(anim or "").strip()
    if not a:
        return None
    out: Dict[str, Any] = {}
    if a in ANIM_ALIGN:
        out["align"] = ANIM_ALIGN[a]
    elif a == ANIM_FADE:
        out["fade_ms"] = 220
    elif a == ANIM_BOUNCE:
        out["bounce"] = True
    return out or None


def ass_event_prefix(anim_override: Optional[Dict[str, Any]]) -> str:
    """ASS Dialogue 的 Text 前缀标签（逐句生效的动效）。"""
    if not anim_override:
        return ""
    if anim_override.get("fade_ms"):
        f = int(anim_override["fade_ms"])
        return r"{\fad(" + str(f) + "," + str(f // 2) + r")}"
    if anim_override.get("bounce"):
        # 起手缩小 60% → 0.25s 弹到 110% → 回落到 100%（近似 4.0 强烈弹跳）
        return (r"{\fscx60\fscy60\t(0,120,\fscx115\fscy115)"
                r"\t(120,250,\fscx100\fscy100)}")
    return ""


# ---------- 顶部标题（4.0「显示顶部标题 / 两行 / 开始时间 / 显示时长 / 居中」）----------

def title_drawtext(params: Dict[str, Any], out_dir: Path) -> List[str]:
    """构造顶部标题的 ffmpeg drawtext 滤镜列表（逐字复刻 4.0 参数语义）。

    4.0 真值：显示时长为 0 时全程显示；勾选居中后只调上下位置。
    字体取自随包可商用字体目录（cover_worker 同口径），不硬编码系统绝对路径。
    """
    if not bool(params.get("showTitle")):
        return []
    t1 = str(params.get("title1") or "").strip()
    t2 = str(params.get("title2") or "").strip()
    if not t1 and not t2:
        return []
    start = _num(params.get("titleStart"), 0, 0, 86400)
    duration = _num(params.get("titleDuration"), 0, 0, 86400)
    # 显示时长为 0 → 全程（enable between(t,start,1e9)）
    enable = (f"between(t,{start:.2f},{start + duration:.2f})"
              if duration > 0 else f"gte(t,{start:.2f})")
    style = params.get("style") or {}
    size = _int(style.get("size"), 64, 12, 200)
    color = str(style.get("color") or "#FFFFFF").lstrip("#")
    if not re.fullmatch(r"[0-9a-fA-F]{6}", color):
        color = "FFFFFF"
    # ffmpeg 颜色用 0xRRGGBB；描边/阴影同理
    outline = str(style.get("outline") or "#000000").lstrip("#")
    if not re.fullmatch(r"[0-9a-fA-F]{6}", outline):
        outline = "000000"
    ow = _int(style.get("outlineW"), 2, 0, 20)
    # fontfile 只带「文件名」：字体文件由 editor._post_fx 复制到产物目录，
    # 配合 cwd 运行（与 _ass_vf 用 Path(ass).name 同款），彻底绕开
    # Windows 盘符冒号在 drawtext 滤镜里被当成选项分隔符的转义坑。
    src = font_path_for(params)
    fontname = Path(src).name if src else ""
    font_opt = f"fontfile='{fontname}':" if fontname else ""
    center = bool(params.get("titleCenter", True))
    lines = [(t1, size), (t2, max(12, int(size * 0.62)))] if t2 else [(t1, size)]
    vfs: List[str] = []
    for i, (text, fs) in enumerate(lines):
        if not text:
            continue
        # 居中：x=(w-text_w)/2；否则 4.0 允许自由 X（本产品保留居中大框）
        x = "(w-text_w)/2" if center else "60"
        # 两行上下排布：y 从 120 起，行高按字号
        y = f"{120 + i * int(fs * 1.4)}"
        draw = (f"drawtext={font_opt}text='{_esc(text)}'"
                f":fontsize={fs}:fontcolor=0x{color}"
                f":borderw={ow}:bordercolor=0x{outline}"
                f":x={x}:y={y}:enable='{enable}'")
        vfs.append(draw)
    return vfs


def font_path_for(params: Dict[str, Any]) -> Optional[str]:
    """返回顶部标题用字体的本机绝对路径（供 editor 复制到产物目录）。

    优先级：前端 style.font（文件名/绝对路径）→ 随包可商用字体 → 系统字体。
    找不到返回 None（drawtext 回落 ffmpeg 默认字库，不报错）。
    """
    fonts_dir = STATIC_MEDIA / "fonts"
    name = str((params.get("style") or {}).get("font") or "").strip()
    candidates: List[Path] = []
    if name:
        if Path(name).is_absolute():
            candidates.append(Path(name))
        else:
            candidates.append(fonts_dir / name)
            if not Path(name).suffix:
                candidates += [fonts_dir / (name + ext)
                               for ext in (".ttf", ".otf", ".ttc")]
    candidates += [
        fonts_dir / "AlibabaPuHuiTi-3-105-Heavy.ttf",
        fonts_dir / "AlimamaShuHeiTi-Bold.ttf",
        fonts_dir / "得意黑.otf",
        Path("C:/Windows/Fonts/msyhbd.ttc"),
    ]
    for c in candidates:
        if c.is_file():
            return str(c)
    return None


# ---------- 画中画（4.0「画中画 / 位置 X/Y / 尺寸 W/H」）----------

def pip_overlay(params: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """返回画中画规格 dict，或 None（未启用/素材读不到）。

    editor 据此追加一路输入 + [pip]scale + overlay 滤镜。
    4.0 逐帧：素材可以是图片或视频；位置/尺寸可拖动调整。
    """
    url = params.get("pipUrl")
    path = resolve_media(url)
    if not path or not (_is_image(path) or _is_video(path)):
        return None
    x = _int(params.get("pipX"), 60, 0, 3840)
    y = _int(params.get("pipY"), 60, 0, 3840)
    w = _int(params.get("pipW"), 240, 16, 3840)
    h = _int(params.get("pipH"), 135, 16, 3840)
    return {"path": path, "is_video": _is_video(path),
            "x": x, "y": y, "w": w, "h": h}


# ---------- 剪辑方式 / 剪辑模板 / 上传视频 ----------

def clip_preset(mode: Any) -> str:
    """剪辑方式 → ffmpeg -preset（4.0「普通剪辑 / 快速剪辑」）。"""
    return "ultrafast" if str(mode or "") == "快速剪辑" else "medium"


def editor_video_override(params: Dict[str, Any]) -> Optional[str]:
    """用户上传的视频（4.0「点击上传视频」）→ editor 的主视频输入路径。

    仅「自定义剪辑」tab 且上传视频存在时生效；读不到返回 None（回落数字人成片）。
    """
    if str(params.get("tab") or "") != "自定义剪辑":
        return None
    path = resolve_media(params.get("videoUrl") or params.get("videoFile"))
    if path and _is_video(path):
        return path
    return None


def template_style(params: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """剪辑模板（4.0 7 套系统模板 + 自定义模板）→ 预设参数覆盖。

    模板 id 由 media store 保存（anim/quality/subtitle/title/pip/bgm 组合），
    本函数把已选模板的 extra 映射成 style/字幕动效预设；未选返回 None。
    """
    tpl = params.get("templateExtra")
    if not isinstance(tpl, dict) or not tpl:
        return None
    out: Dict[str, Any] = {}
    if tpl.get("anim"):
        out["anim"] = tpl["anim"]
    if tpl.get("quality"):
        out["quality"] = tpl["quality"]
    if tpl.get("subtitleOn") is not None:
        out["subtitleOn"] = bool(tpl["subtitleOn"])
    if tpl.get("showTitle") is not None:
        out["showTitle"] = bool(tpl["showTitle"])
    return out or None
