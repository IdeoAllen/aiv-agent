"""ADR-0069 backend byte-level patches (avoid CJK corruption from Edit)."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def patch(rel, pairs):
    p = ROOT / rel
    b = p.read_bytes()
    for old, new in pairs:
        o = old.encode("utf-8")
        n = new.encode("utf-8")
        if b.count(o) != 1:
            raise SystemExit(f"[FAIL] {rel}: anchor count={b.count(o)} :: {old[:60]!r}")
        b = b.replace(o, n, 1)
    p.write_bytes(b)
    print("[OK]", rel, len(b), "bytes")


patch("adapters/local/tts.py", [(
'''    name = _voice_label(vid)
    if any(k in name for k in ("女", "性感", "深夜")):
        return "zh-CN-XiaoxiaoNeural"
    if any(k in name for k in ("男", "中年", "成哥")):
        return "zh-CN-YunjianNeural"
    if any(k in name for k in ("新闻", "气象", "播音")):
        return "zh-CN-YunyangNeural"
    return "zh-CN-YunxiNeural"''',
'''    name = _voice_label(vid)
    # ADR-0069: 8 zh-CN voices ship with the bundled edge-tts. Keep the
    # ADR-0064 base mapping but spread the 11 bundled voice names across
    # distinct speakers so choosing another timbre is actually audible.
    if any(k in name for k in ("新闻", "气象")):
        return "zh-CN-YunyangNeural"        # news / weather anchor
    if any(k in name for k in ("深夜", "电台")):
        return "zh-CN-XiaoyiNeural"         # late-night / radio, bright female
    if any(k in name for k in ("男", "中年", "成哥")):
        return "zh-CN-YunjianNeural"         # ADR-0064 male
    if any(k in name for k in ("女", "性感")):
        return "zh-CN-XiaoxiaoNeural"        # ADR-0064 female
    return "zh-CN-YunxiNeural"               # default young male''')])


patch("app/routers/media.py", [(
'''SYSTEM_TEMPLATES = [
    {"id": f"sys-{i}", "name": f"剪辑模板{i}", "preset": True,
     "anim": "渐入弹出" if i % 2 else "强烈弹跳", "quality": "中档",
     "subtitle": True, "title": True, "pip": i >= 3, "bgm": i >= 2}
    for i in range(1, 8)
]''',
'''def _sys_tpl(i: int) -> Dict[str, Any]:
    """ADR-0069: 4.0 /video/clip_template/info/ carries template_info AND a
    real preview video, and template clips render with the template's own
    subtitle animation. Zero-config bundle has no backend template directory,
    so ship rendered preview clips and pass the template's real parameters.
    Visible builtins are 1/2/4 (4.0 hides 3/5/6/7) and each differs in anim.
    """
    anim = {1: "渐入弹出", 2: "强烈弹跳", 4: "居中"}.get(i, "渐入弹出" if i % 2 else "强烈弹跳")
    return {
        "id": f"sys-{i}", "name": f"剪辑模板{i}", "preset": True,
        "anim": anim, "quality": "中档",
        "subtitle": True, "title": True, "pip": i >= 3, "bgm": i >= 2,
        "previewUrl": f"/media/clip_template_previews/sys-{i}.mp4",
        "extra": {"anim": anim, "quality": "中档",
                  "subtitleOn": True, "showTitle": True,
                  "pip": i >= 3, "bgm": i >= 2},
    }


SYSTEM_TEMPLATES = [_sys_tpl(i) for i in range(1, 8)]''')])


patch("adapters/local/editor.py", [(
'''    fx_params = {
        **params,
        "showTitle": bool(params.get("showTitle", tpl_ov.get("showTitle", False))),''',
'''    # ADR-0069: 4.0 endpointType=template -> the template preset wins over
    # the shared subtitle style; custom mode keeps the user's own anim/title.
    use_template = str(params.get("tab") or "") == "模板剪辑" and bool(tpl_ov)
    fx_params = {
        **params,
        "showTitle": bool(tpl_ov.get("showTitle") if use_template
                          else params.get("showTitle", False)),'''), (
'''        "anim": params.get("anim") or tpl_ov.get("anim") or "",''',
'''        "anim": (tpl_ov.get("anim") if use_template else params.get("anim")) or "",''')])


patch("app/services/m40_contract.py", [(
'''def _template_item(tid: str, name: str, typ: str) -> Dict[str, Any]:''',
'''def _template_item(tid: str, name: str, typ: str,
                    preview_url: str = "") -> Dict[str, Any]:'''), (
'''        "template_preview_url": "", "templatePath": rel,''',
'''        "template_preview_url": preview_url, "templatePath": rel,'''), (
'''    items = [_template_item("aiv.video." + str(t.get("id")),
                            str(t.get("name") or ""), "video")
             for t in templates]''',
'''    items = [_template_item("aiv.video." + str(t.get("id")),
                            str(t.get("name") or ""), "video",
                            str(t.get("previewUrl") or ""))
             for t in templates]''')])

print("ALL BACKEND PATCHES OK")
