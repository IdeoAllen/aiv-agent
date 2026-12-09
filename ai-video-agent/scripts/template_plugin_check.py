# -*- coding: utf-8 -*-
"""模板插件校验（ADR-0093 / 《模板插件规范 V1.0》）。

用法： cd ai-video-agent && python scripts/template_plugin_check.py
输出逐项 PASS/WARN/FAIL；存在 FAIL 时退出码 1，可直接作为交付前门禁。
只读，不修改任何文件。
"""
from __future__ import annotations
import io, json, sys, hashlib
from pathlib import Path
from collections import Counter

ROOT = Path(__file__).resolve().parent.parent
TPL = ROOT / "app" / "static_media" / "templates"
REG = TPL / "registry.json"
SPLITS = {"single2", "four2x2", "twoLine"}
BGMODES = {"design", "frame"}
PACKAGES = [
    ROOT.parent / "工程底座" / "发行包" / "一念口播智能体" / "server" / "app" / "static_media" / "templates",
    ROOT.parent / "工程底座" / "发行包" / "一念口播智能体_云端服务包" / "server" / "app" / "static_media" / "templates",
    ROOT.parent / "工程底座" / "发行包" / "一念口播智能体_本地算力版" / "server" / "app" / "static_media" / "templates",
]

fails, warns, oks = [], [], []


def ok(msg):
    oks.append(msg)


def warn(msg):
    warns.append(msg)


def fail(msg):
    fails.append(msg)


def jload(p: Path):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:
        fail(f"{p.relative_to(ROOT)} 解析失败：{e}")
        return None


def is_hex(v):
    return isinstance(v, str) and len(v) == 7 and v[0] == "#" and all(
        c in "0123456789abcdefABCDEF" for c in v[1:])


# ---- 1. registry ----
reg = jload(REG) if REG.is_file() else None
if reg is None:
    fail("缺少 registry.json")
    reg = {}
else:
    ok("registry.json 存在")
    if reg.get("schema") != 1:
        fail("registry.schema 必须为 1")
    else:
        ok("registry.schema = 1")
    if not isinstance(reg.get("fallback"), bool):
        fail("registry.fallback 必须为布尔")
    else:
        ok(f"registry.fallback = {reg['fallback']}")
    d = reg.get("defaults") or {}
    if not isinstance(d.get("clipId"), str) or not isinstance(d.get("titleKind"), str):
        fail("registry.defaults 缺少 clipId / titleKind")
    else:
        ok("registry.defaults 字段完整")
    c = reg.get("canvas") or {}
    if c.get("w") != 1080 or c.get("h") != 1920:
        warn(f"canvas 非 1080×1920（当前 {c.get('w')}×{c.get('h')}），出图规格需同步确认")
    else:
        ok("canvas = 1080×1920（9:16）")

# ---- 2. 目录 ----
for sub in ("clip", "cover"):
    if not (TPL / sub).is_dir():
        fail(f"缺少 templates/{sub}/ 目录")
    else:
        ok(f"templates/{sub}/ 存在")

# ---- 3. 插件逐项 ----
ids, kinds, orders = [], [], {}
for kind in ("clip", "cover"):
    base = TPL / kind
    if not base.is_dir():
        continue
    dirs = sorted(p for p in base.iterdir() if p.is_dir())
    if not dirs:
        warn(f"{kind} 无插件目录，将依赖回落配置")
    for p in dirs:
        f = p / "plugin.json"
        if not f.is_file():
            fail(f"{kind}/{p.name} 缺少 plugin.json")
            continue
        d = jload(f)
        if d is None:
            continue
        tag = f"{kind}/{p.name}"
        # 公共必填
        for k in ("id", "kind", "name", "enabled", "order"):
            if k not in d:
                fail(f"{tag} 缺少必填字段 {k}")
        if d.get("kind") != kind:
            fail(f"{tag} kind 应为 {kind}，实际 {d.get('kind')}")
        if not isinstance(d.get("enabled"), bool):
            fail(f"{tag} enabled 必须为布尔")
        if not isinstance(d.get("order"), int):
            fail(f"{tag} order 必须为整数")
        pid = str(d.get("id") or "")
        if not pid:
            fail(f"{tag} id 为空")
        ids.append((kind, pid))
        orders.setdefault(kind, []).append((d.get("order", 999), p.name))
        if not d.get("enabled"):
            warn(f"{tag} 已停用（enabled=false）")
            continue

        if kind == "clip":
            for k in ("visible", "preset"):
                if not isinstance(d.get(k), bool):
                    fail(f"{tag} {k} 必须为布尔")
            if not isinstance(d.get("params"), dict):
                fail(f"{tag} params 必须为对象")
            pv = str(d.get("previewUrl") or "")
            if pv:
                fn = ROOT / "app" / "static_media" / pv.split("/media/", 1)[-1]
                if not fn.is_file():
                    warn(f"{tag} 预览样片不存在：{pv}")
            ok(f"{tag} 字段完整（id={pid}, visible={d.get('visible')}）")
        else:
            tk = str(d.get("titleKind") or "")
            if not tk:
                fail(f"{tag} 缺少 titleKind")
            kinds.append(tk)
            for key in ("card", "bg"):
                fn = p / str(d.get(key) or "")
                if not fn.is_file():
                    fail(f"{tag} 缺少素材 {key}：{d.get(key)}")
                else:
                    try:
                        from PIL import Image
                        w, h = Image.open(fn).size
                        expect = (810, 1080) if key == "card" else (1080, 1920)
                        if (w, h) != expect:
                            warn(f"{tag} {key} 尺寸 {w}×{h}，建议 {expect[0]}×{expect[1]}")
                    except Exception:
                        warn(f"{tag} {key} 无法读取尺寸（Pillow 不可用）")
            lay = d.get("layout") or {}
            pre = d.get("preview") or {}
            if not isinstance(lay, dict) or not isinstance(pre, dict):
                fail(f"{tag} layout / preview 必须为对象")
            else:
                if lay.get("split") not in SPLITS:
                    fail(f"{tag} layout.split 非法：{lay.get('split')}")
                if lay.get("bgMode") not in BGMODES:
                    fail(f"{tag} layout.bgMode 非法：{lay.get('bgMode')}")
                if not is_hex(lay.get("color")):
                    fail(f"{tag} layout.color 必须为 #RRGGBB")
                ys, xs = lay.get("y") or [], lay.get("x") or []
                if not isinstance(ys, list) or not isinstance(xs, list) or not ys:
                    fail(f"{tag} layout.y / x 必须为非空数组")
                elif not isinstance(lay.get("lines"), int) or lay["lines"] != len(ys):
                    fail(f"{tag} layout.lines 与 y 行数不一致")
                elif len(xs) < len(ys):
                    warn(f"{tag} layout.x 少于行数，缺省按 0 处理")
                if pre.get("fs") != lay.get("size"):
                    fail(f"{tag} preview.fs 应与 layout.size 一致")
                if pre.get("ys") != ys:
                    fail(f"{tag} preview.ys 应与 layout.y 一致（预览与出图同源）")
            ok(f"{tag} 字段完整（titleKind={tk}）")

# ---- 4. 唯一性与默认项 ----
for k, v in Counter(x[1] for x in ids).items():
    if v > 1:
        fail(f"插件 id 重复：{k}（{v} 次）")
else:
    ok(f"插件 id 唯一（{len(ids)} 项）")
for k, v in Counter(kinds).items():
    if v > 1:
        fail(f"titleKind 重复：{k}（{v} 次）")
else:
    ok(f"titleKind 唯一（{len(kinds)} 项）")
for kind, arr in orders.items():
    vals = [a for a, _ in arr]
    if len(vals) != len(set(vals)):
        warn(f"{kind} 存在重复 order，界面顺序按目录名兜底")
if reg.get("defaults"):
    did, dtk = reg["defaults"].get("clipId"), reg["defaults"].get("titleKind")
    visible = [x[1] for x in ids if x[0] == "clip"]
    if did not in visible:
        warn(f"defaults.clipId={did} 不在当前插件中，运行时将自动取第一项")
    else:
        ok("defaults.clipId 有效")
    if dtk not in kinds:
        warn(f"defaults.titleKind={dtk} 不在当前插件中，运行时将自动取第一项")
    else:
        ok("defaults.titleKind 有效")

# ---- 5. 三包同步 ----
def tree(p: Path):
    return {str(f.relative_to(p)): hashlib.sha256(f.read_bytes()).hexdigest()
            for f in p.rglob("*") if f.is_file()} if p.is_dir() else {}
src = tree(TPL)
for q in PACKAGES:
    if not q.is_dir():
        fail(f"发行包缺少 templates/：{q.parent.parent.parent.name}")
        continue
    t = tree(q)
    diff = [k for k in set(src) | set(t) if src.get(k) != t.get(k)]
    if diff:
        fail(f"发行包 {q.parent.parent.parent.name} 与源仓不一致：{len(diff)} 项，如 {diff[:3]}")
    else:
        ok(f"发行包 {q.parent.parent.parent.name} templates 与源仓一致（{len(t)} 文件）")

# ---- 输出 ----
print("=" * 60)
print("模板插件校验 · ADR-0093 / 规范 V1.0")
print("=" * 60)
for m in oks:
    print("  PASS ", m)
for m in warns:
    print("  WARN ", m)
for m in fails:
    print("  FAIL ", m)
print("-" * 60)
print(f"结果：PASS {len(oks)} / WARN {len(warns)} / FAIL {len(fails)}")
print("校验结论：", "PASS" if not fails else "FAIL")
sys.exit(1 if fails else 0)
