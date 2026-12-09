"""模板插件发现层（ADR-0093）：剪辑模板 / 封面模板的「唯一真源」。

设计要点
--------
* **目录即插件**：``app/static_media/templates/clip/<id>/plugin.json`` 与
  ``.../cover/<id>/plugin.json``。增删一个目录即增减一套模板，
  不需要改代码、不需要重新构建前端、不需要改打包脚本（static_media 全量进包）。
* **单一事实源**：所有消费方（media state / catalog / 4.0 契约 / 调度器 /
  出图 worker / 前端）都从这里读，杜绝历史那种「4 处常量靠数组下标对齐」。
* **全链回落**：目录缺失、为空或 plugin.json 损坏时，回落到内置历史真值
  （7 套剪辑模板 + 4 档封面版式），保证零配置包、三包缺文件时不白屏。
* **外形兼容**：``clip`` 输出形状与旧 ``SYSTEM_TEMPLATES`` 一致（含 extra），
  ``cover`` 输出形状与旧 catalog ``cover_templates`` 的 Asset 一致，
  老前端 / 老接口无需改动即可消费。

封面模板的定位：**用户口播视频发布用的成品封面排版预设**。样张卡只用
中性占位标题演示版式，出图时叠的是用户真实标题；不含品牌名、产品名、
人物肖像或任何宣传语。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from .. import config

TEMPLATES_DIR = config.APP_DIR / "static_media" / "templates"
MEDIA_BASE = "/media/templates"
_IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp")

# ---------------------------------------------------------------- 回落真值
# 与改造前逐字一致：media.py::_sys_tpl(1..7)、cover_worker.py::TITLE_KIND_LAYOUT、
# Step5Cover.vue::TPL_PREVIEW。仅在插件目录不可用时启用。
_FB_ANIM = {1: "渐入弹出", 2: "强烈弹跳", 4: "居中"}


def _fallback_clip() -> List[Dict[str, Any]]:
    out = []
    for i in range(1, 8):
        anim = _FB_ANIM.get(i, "渐入弹出" if i % 2 else "强烈弹跳")
        # ADR-0103（按 4.0 口径回改）：模板只管字幕动效与顶部标题排版，
        # 不带画中画预设（4.0 取证「证据里没有任何模板自带 pip 字段」）。
        # 逐句画中画完全由用户在「编辑字幕及画中画」里自备素材决定。
        pip, bgm = False, i >= 2
        visible = i in (1, 2, 4)
        label = {1: "模板1", 2: "模板2", 4: "模板3"}.get(i, f"模板{i}")
        bits = ["字幕", "顶部标题"] + (["背景音乐"] if bgm else []) \
            + (["画中画"] if pip else [])
        out.append({
            "id": f"sys-{i}", "name": f"剪辑模板{i}", "label": label,
            "desc": " + ".join(bits) + " · " + anim,
            "preset": True, "enabled": True, "visible": visible, "order": i,
            "anim": anim, "quality": "中档",
            "subtitle": True, "title": True, "pip": pip, "bgm": bgm,
            "previewUrl": (f"/media/clip_template_previews/sys-{i}.mp4"
                           if i in (1, 2, 4) else ""),
            "extra": {"anim": anim, "quality": "中档", "subtitleOn": True,
                      "showTitle": True, "pip": pip, "bgm": bgm},
        })
    return out


_FB_LAYOUTS: Dict[str, Dict[str, Any]] = {
    "二字标题": {"size": 250, "lines": 1, "y": [800], "x": [0],
             "split": "single2", "color": "#FFFFFF", "stroke": 0, "shadow": True},
    "四字标题": {"size": 250, "lines": 2, "y": [645, 944], "x": [-14, 0],
             "split": "four2x2", "color": "#FFFFFF", "stroke": 0, "shadow": True},
    "短句短标题": {"size": 130, "lines": 2, "y": [748, 920], "x": [-14, 0],
              "split": "twoLine", "color": "#FFFFFF", "stroke": 0, "shadow": True},
    "长句长标题": {"size": 115, "lines": 2, "y": [748, 896], "x": [-14, 0],
              "split": "twoLine", "color": "#FFFFFF", "stroke": 0, "shadow": True},
}
_FB_PREVIEWS: Dict[str, Dict[str, Any]] = {
    k: {"fs": v["size"], "ys": list(v["y"])} for k, v in _FB_LAYOUTS.items()
}
_FB_COVER_NAMES = {
    "二字标题": "二字标题", "四字标题": "四字标题",
    "短句短标题": "短句短标题", "长句长标题": "长句长标题",
}


# ---------------------------------------------------------------- 读取工具
def _read_json(p: Path) -> Optional[Dict[str, Any]]:
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else None
    except (OSError, ValueError, UnicodeError):
        return None


def _registry() -> Dict[str, Any]:
    d = _read_json(TEMPLATES_DIR / "registry.json") or {}
    defaults = d.get("defaults") or {}
    canvas = d.get("canvas") or {}
    return {
        "schema": int(d.get("schema") or 1),
        "fallback": bool(d.get("fallback", True)),
        "defaults": {
            "clipId": str(defaults.get("clipId") or "sys-1"),
            "titleKind": str(defaults.get("titleKind") or "四字标题"),
        },
        "canvas": {"w": int(canvas.get("w") or 1080),
                   "h": int(canvas.get("h") or 1920)},
    }


def _plugin_dirs(kind: str) -> List[Path]:
    d = TEMPLATES_DIR / kind
    if not d.is_dir():
        return []
    return sorted(p for p in d.iterdir() if p.is_dir()
                  and (p / "plugin.json").is_file())


def _file_url(p: Path, filename: str) -> str:
    """插件内相对文件名 → /media URL；文件不存在返回空串。"""
    if not filename:
        return ""
    cand = p / filename
    if not cand.is_file():
        return ""
    return "%s/%s/%s/%s" % (MEDIA_BASE, p.parent.name, p.name, filename)


def _load_clip(p: Path) -> Optional[Dict[str, Any]]:
    j = _read_json(p / "plugin.json")
    if not j or j.get("kind") != "clip" or j.get("enabled") is False:
        return None
    pid = str(j.get("id") or p.name)
    params = j.get("params") or {}
    anim = str(params.get("anim") or "渐入弹出")
    quality = str(params.get("quality") or "中档")
    pip = bool(params.get("pip", False))
    bgm = bool(params.get("bgm", False))
    sub_on = bool(params.get("subtitleOn", True))
    show_title = bool(params.get("showTitle", True))
    visible = bool(j.get("visible", True))
    bits = (["字幕"] if sub_on else []) + (["顶部标题"] if show_title else []) \
        + (["背景音乐"] if bgm else []) + (["画中画"] if pip else [])
    desc = str(j.get("desc") or (" + ".join(bits) + " · " + anim))
    return {
        "id": pid, "name": str(j.get("name") or pid),
        "label": str(j.get("label") or j.get("name") or pid),
        "desc": desc, "preset": bool(j.get("preset", True)),
        "enabled": True, "visible": visible,
        "order": int(j.get("order") or 999),
        "anim": anim, "quality": quality,
        "subtitle": sub_on, "title": show_title, "pip": pip, "bgm": bgm,
        "previewUrl": str(j.get("previewUrl") or _file_url(p, j.get("preview", ""))),
        "extra": {"anim": anim, "quality": quality, "subtitleOn": sub_on,
                  "showTitle": show_title, "pip": pip, "bgm": bgm},
    }


def _load_cover(p: Path) -> Optional[Dict[str, Any]]:
    j = _read_json(p / "plugin.json")
    if not j or j.get("kind") != "cover" or j.get("enabled") is False:
        return None
    pid = str(j.get("id") or p.name)
    tk = str(j.get("titleKind") or j.get("name") or pid)
    layout = j.get("layout") or {}
    preview = j.get("preview") or {}
    card_url = _file_url(p, j.get("card") or "card.png")
    bg_url = _file_url(p, j.get("bg") or "bg.png")
    # 出图 worker 用本机路径；统一在契约里给出，避免各层重复拼路径
    bg_path = str((p / (j.get("bg") or "bg.png")).resolve())
    return {
        # --- catalog Asset 外形（保持 /api/media/catalog 兼容）---
        "id": "cover_templates:" + pid, "group": "cover_templates",
        "name": str(j.get("name") or pid), "file": j.get("card") or "card.png",
        "ext": "png", "size": (p / (j.get("card") or "card.png")).stat().st_size
        if (p / (j.get("card") or "card.png")).is_file() else 0,
        "url": card_url, "orientation": "portrait", "license": "self-owned",
        # --- 插件扩展字段 ---
        "titleKind": tk, "desc": str(j.get("desc") or ""),
        "order": int(j.get("order") or 999),
        "cardUrl": card_url, "bgUrl": bg_url, "bgPath": bg_path,
        "layout": {
            "size": int(layout.get("size") or 250),
            "lines": int(layout.get("lines") or 1),
            "y": [int(v) for v in (layout.get("y") or [800])],
            "x": [int(v) for v in (layout.get("x") or [0])],
            "split": str(layout.get("split") or "twoLine"),
            # design = 用插件自带纯设计底图；frame = 回落 4.0 成片首帧
            "bgMode": str(layout.get("bgMode") or "frame"),
            "color": str(layout.get("color") or "#FFFFFF"),
            "stroke": int(layout.get("stroke") or 0),
            "strokeColor": str(layout.get("strokeColor") or "#000000"),
            "shadow": bool(layout.get("shadow", True)),
        },
        "preview": {
            "fs": int(preview.get("fs") or layout.get("size") or 250),
            "ys": [int(v) for v in (preview.get("ys") or layout.get("y") or [800])],
        },
    }


# ---------------------------------------------------------------- 契约
def contract() -> Dict[str, Any]:
    """统一契约：前端 / 调度器 / 出图链路的唯一入参来源。"""
    reg = _registry()
    clip, cover = [], []
    try:
        for p in _plugin_dirs("clip"):
            it = _load_clip(p)
            if it:
                clip.append(it)
        for p in _plugin_dirs("cover"):
            it = _load_cover(p)
            if it:
                cover.append(it)
    except OSError:
        clip, cover = [], []
    clip.sort(key=lambda x: x["order"])
    cover.sort(key=lambda x: x["order"])

    source = "plugins"
    # 任一类别为空 → 整体回落，避免「一半插件一半内置」造成下标错位
    if not clip or not cover:
        if reg["fallback"]:
            source = "fallback"
            clip = _fallback_clip()
            cover = []
            for tk, lay in _FB_LAYOUTS.items():
                cover.append({
                    "id": "cover_templates:fb-" + tk, "group": "cover_templates",
                    "name": _FB_COVER_NAMES[tk], "file": "", "ext": "png",
                    "size": 0, "url": "", "orientation": "portrait",
                    "license": "built-in", "titleKind": tk, "desc": "",
                    "order": list(_FB_LAYOUTS).index(tk) + 1,
                    "cardUrl": "", "bgUrl": "", "bgPath": "",
                    "layout": dict(lay), "preview": dict(_FB_PREVIEWS[tk]),
                })
        else:
            source = "empty"

    title_kinds = [c["titleKind"] for c in cover]
    layouts = {c["titleKind"]: c["layout"] for c in cover}
    previews = {c["titleKind"]: c["preview"] for c in cover}
    design_bgs = {c["titleKind"]: c["bgPath"] for c in cover if c["bgPath"]}
    # 默认 titleKind 若已不在插件列表里（用户删掉了该模板），自动取第一项
    default_tk = reg["defaults"]["titleKind"]
    if title_kinds and default_tk not in title_kinds:
        default_tk = title_kinds[0]
    default_clip = reg["defaults"]["clipId"]
    clip_visible = [c for c in clip if c.get("visible") is not False]
    if clip_visible and default_clip not in [c["id"] for c in clip_visible]:
        default_clip = clip_visible[0]["id"]

    return {
        "schema": reg["schema"], "source": source,
        "defaults": {"clipId": default_clip, "titleKind": default_tk},
        "canvas": reg["canvas"],
        "clip": clip, "clipVisible": clip_visible, "cover": cover,
        "titleKinds": title_kinds, "layouts": layouts,
        "previews": previews, "designBgs": design_bgs,
        "count": {"clip": len(clip), "clipVisible": len(clip_visible),
                  "cover": len(cover)},
    }


# ------------------------------------------------------- 供老接口直接调用的窄口
def clip_state_templates() -> List[Dict[str, Any]]:
    """/api/media/state 的 preset 模板（形状与旧 SYSTEM_TEMPLATES 一致）。"""
    return [dict(x) for x in contract()["clip"]]


def cover_assets() -> List[Dict[str, Any]]:
    """/api/media/catalog 的 cover_templates（Asset 形状，去掉插件内部字段）。"""
    keys = ("id", "group", "name", "file", "ext", "size", "url",
            "orientation", "license")
    return [{k: c.get(k) for k in keys} for c in contract()["cover"]]


def layout_for(title_kind: str) -> Optional[Dict[str, Any]]:
    return contract()["layouts"].get(title_kind)


def design_bg_for(title_kind: str) -> str:
    return contract()["designBgs"].get(title_kind, "")
