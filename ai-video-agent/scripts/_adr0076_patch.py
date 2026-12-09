# -*- coding: utf-8 -*-
"""ADR-0076 字节级补丁：封面底图/排版 + 选中态边框。
只改 3 类文件的目标片段，每个锚点 count==1 校验，避免中文源码被编辑器搅乱。
"""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
PKG = ROOT / "工程底座" / "发行包" / "爆款口播智能体" / "server"

TARGETS = {
    "steps.css": [ROOT / "ai-video-agent" / "webapp" / "src" / "styles" / "steps.css"],
    "editor.py": [ROOT / "ai-video-agent" / "adapters" / "local" / "editor.py",
                  PKG / "adapters" / "local" / "editor.py"],
    "cover_worker.py": [ROOT / "ai-video-agent" / "adapters" / "local" / "workers" / "cover_worker.py",
                        PKG / "adapters" / "local" / "workers" / "cover_worker.py"],
}


def sub(src: bytes, old: str, new: str, tag: str, path: Path) -> bytes:
    o, n = old.encode("utf-8"), new.encode("utf-8")
    cnt = src.count(o)
    assert cnt == 1, f"{path.name} :: {tag} anchor count={cnt} (expect 1)"
    return src.replace(o, n)


def patch_steps_css(p: Path):
    s = p.read_bytes()
    s = sub(s,
        ".u-thumb.on{border-color:var(--seal);box-shadow:inset 0 0 0 1px var(--seal)}",
        "/* ADR-0076：选中态只切 border-color，不再叠 inset 1px（border 1px + inset 1px = 2px，\n"
        "   卡片底边看起来「多一像素」）。零新增元素。 */\n"
        ".u-thumb.on{border-color:var(--seal)}",
        "thumb.on", p)
    p.write_bytes(s)
    print("patched", p.relative_to(ROOT))


OLD_EDITOR = '''        video = _pick_mp4(ctx)
        out_png = str(out / "cover.png")
        # ADR-0036：4.0 coverMake 页——模板底图 / 自定义背景 / 形象封面
        # 都是真实参与出片的。读取用户选择的底图 URL → 本机路径，
        # 读不到时回落成片首帧（既有行为），不伪造、不报错。
        bg_override = ""
        cover_meta = params.get("cover_meta") or {}
        src_key = ("customBg" if str(cover_meta.get("bgSource") or "") == "自定义"
                   else "template")
        cand = video_fx.resolve_media(cover_meta.get(src_key))
        if cand and re.search(r"\\.(jpg|jpeg|png|gif|webp|bmp)$", cand, re.I):
            bg_override = cand
        try:
            r = engines.cover(out_png=out_png, title1=t1, title2=t2,
                             video=video, bg_image=bg_override,
'''

NEW_EDITOR = '''        video = _pick_mp4(ctx)
        # ADR-0076 / 4.0 coverMake: generateCoverByTemplate 的 source_image_path
        # 是形象 / 成片视频的封面帧，template_info 只决定 drawTextSettings 排版。
        # 模板样张自带示例标题字，拿它当底图会与真实标题叠成一团（用户实测）。
        # 故默认取成片（editor）首帧、回落口播视频（avatar）首帧；
        # 仅「自定义背景」且用户确实上传了图片时才覆盖底图。
        inputs = ctx.get("inputs") or {}
        editor_files = inputs.get("editor") or {}
        cover_video = editor_files.get("mp4") or video or ""
        out_png = str(out / "cover.png")
        bg_override = ""
        cover_meta = params.get("cover_meta") or {}
        if str(cover_meta.get("bgSource") or "") == "自定义":
            cand = video_fx.resolve_media(cover_meta.get("customBg"))
            if cand and re.search(r"\\.(jpg|jpeg|png|gif|webp|bmp)$", cand, re.I):
                bg_override = cand
        try:
            r = engines.cover(out_png=out_png, title1=t1, title2=t2,
                             video=cover_video, bg_image=bg_override,
'''


def patch_editor(p: Path):
    s = p.read_bytes()
    s = sub(s, OLD_EDITOR, NEW_EDITOR, "cover branch", p)
    p.write_bytes(s)
    print("patched", p.relative_to(ROOT))


OLD_GRAB = '''    """抽第 1 秒处一帧（视频短于 1 秒时抽首帧）。"""
    for t in ("1", "0"):
'''
NEW_GRAB = '''    """ADR-0076：抽视频第一帧（用户要求封面底图 = 视频第一帧）；首帧不可读时回落第 1 秒。"""
    for t in ("0", "1"):
'''

OLD_PLATE = '''        # ADR-0063: 4.0 template thumbnails carry sample caption text in the
        # middle of the image. Using them directly as a background makes the
        # sample text collide with the real title. Add a soft centre plate so
        # the artwork stays visible while the sample caption is suppressed.
        is_tpl = "cover_templates" in str(bg_image).replace("\\\\", "/")
        if is_tpl:
            plate = Image.new("L", (1, H), 0)
            for yy in range(H):
                k = yy / H
                if k < 0.32 or k > 0.72:
                    a = 0
                elif k < 0.42:
                    a = int(205 * (k - 0.32) / 0.10)
                elif k < 0.62:
                    a = 205
                else:
                    a = int(205 * (0.72 - k) / 0.10)
                plate.putpixel((0, yy), a)
            bg = Image.composite(Image.new("RGB", (W, H), (0, 0, 0)),
                                 bg, plate.resize((W, H)))

'''
NEW_PLATE = '''        # ADR-0076：模板样张不再作为底图（4.0 里模板 = 排版预设，底图 = 视频
        # 封面帧）。底图来自成片首帧，本身不含示例字，无需再压暗遮盖。
        # 保留原有 bottom gradient，只为保证标题可读性。

'''

OLD_LAYOUT = '''        layout = TITLE_KIND_LAYOUT.get(title_kind)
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
'''
NEW_LAYOUT = '''        layout = TITLE_KIND_LAYOUT.get(title_kind)
        if layout:
            fs1 = layout["size"]
            y1 = layout["y"][0]
            y2 = layout["y"][1] if len(layout["y"]) > 1 else y1
            x1 = layout["x"][0]
            x2 = layout["x"][1] if len(layout["x"]) > 1 else 0
            c1 = _rgb("color", (255, 255, 255))
            c2 = c1
            ow = 0
            single = layout["lines"] == 1
            # ADR-0076：4.0 drawTextSettings 的 font_size(250) 面向二字/四字
            # 短标题；用户标题常是长句，逐行缩字号到画布宽度内，避免大字溢出
            # 裁切。两行模板在只填第一行时按 4.0 两行排版自动对半拆行。
            max_w = W - 48
            if single:
                txt1 = title1[:4]
                txt2 = ""
            else:
                txt1 = title1[:16]
                txt2 = title2[:22]
                if not txt2 and len(txt1) > 4:
                    cut = (len(txt1) + 1) // 2
                    txt1, txt2 = txt1[:cut], txt1[cut:]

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
'''

OLD_DRAW = '''        _text_center(y1, title1[:16], f1, c1, ow, x1, bool(layout))
        if not single:
            _text_center(y2, title2[:22], f2, c2,
                         max(0, ow - 3), x2, bool(layout))
'''
NEW_DRAW = '''        if layout:
            _text_center(y1, txt1, f1, c1, ow, x1, True)
            if not single and txt2:
                _text_center(y2, txt2, f2, c2, 0, x2, True)
        else:
            _text_center(y1, title1[:16], f1, c1, ow, x1, False)
            if not single:
                _text_center(y2, title2[:22], f2, c2,
                             max(0, ow - 3), x2, False)
'''


def patch_cover_worker(p: Path):
    s = p.read_bytes()
    s = sub(s, OLD_GRAB, NEW_GRAB, "grab frame order", p)
    s = sub(s, OLD_PLATE, NEW_PLATE, "template plate", p)
    s = sub(s, OLD_LAYOUT, NEW_LAYOUT, "title layout", p)
    s = sub(s, OLD_DRAW, NEW_DRAW, "draw text", p)
    p.write_bytes(s)
    print("patched", p.relative_to(ROOT))


def main():
    patch_steps_css(TARGETS["steps.css"][0])
    for p in TARGETS["editor.py"]:
        patch_editor(p)
    for p in TARGETS["cover_worker.py"]:
        patch_cover_worker(p)
    # 两态一致性
    for key in ("editor.py", "cover_worker.py"):
        a, b = TARGETS[key]
        assert a.read_bytes() == b.read_bytes(), f"{key} dev/pkg differ after patch"
        print("identical:", key)
    print("ADR0076 PATCH OK")


if __name__ == "__main__":
    try:
        main()
    except AssertionError as e:
        print("PATCH FAILED:", e)
        sys.exit(1)
