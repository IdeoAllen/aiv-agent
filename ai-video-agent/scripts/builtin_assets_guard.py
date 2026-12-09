# -*- coding: utf-8 -*-
"""ADR-0119 第 6 门禁 · 内置默认资产共享可见契约（只读静态断言）。

需求（成哥 2026-12-05）：系统内置示例音色 / BGM / 形象必须保留；
多用户态下每个账号都能看到这些系统默认项；在此基础上各自自定义扩展。

本门禁把这条契约**固化成机器断言**，防止未来回归（ADR-0109 曾把默认值清空，
ADR-0110 拍板「动态≠空库、以后别清到没默认值」）。
只读检查源仓代码 + 四处 manifest，不改任何产品代码、不写任何文件。

判据（对应实现真值）：
  G1 内置资产在共享静态层 static_media/manifest.json，且四类默认组非空
  G2 内置项不含 owner_user_id（不归属任何账号 → 天然全员可见）
  G3 catalog = manifest + uploads + 插件，且 _catalog() 内无 pred_where/pred_and
     （即内置项不经过 SQL owner 过滤）
  G4 /media/{path} 静态托管走 identity.static_media_dir()（共享只读，只验登录）
  G5 _seed_entities() 从 catalog 播种 voices/avatars 默认值（新账号自动有默认库）
  G6 用户上传走 identity.uploads_dir()（按 uid 分片 → 自定义扩展天然隔离）
  G7 四处 manifest 逐字节一致（源仓 + 三包），默认值没被某处单独清掉
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(r"C:\Users\43594\Desktop\5.产品\5.8爆款口播智能体")
SRC = ROOT / "ai-video-agent" / "app"
PKG = ROOT / "工程底座" / "发行包"
MANIFEST = SRC / "static_media" / "manifest.json"
MEDIA_PY = SRC / "routers" / "media.py"
MAIN_PY = SRC / "main.py"
IDENTITY_PY = SRC / "identity.py"

FOUR_MANIFESTS = [
    MANIFEST,
    PKG / "一念口播智能体" / "server" / "app" / "static_media" / "manifest.json",
    PKG / "一念口播智能体_本地算力版" / "server" / "app" / "static_media" / "manifest.json",
    PKG / "一念口播智能体_云端服务包" / "server" / "app" / "static_media" / "manifest.json",
]

R = []


def ck(name, ok, detail=""):
    R.append((name, bool(ok)))
    print(("  PASS " if ok else "  FAIL ") + name + (" :: " + str(detail) if detail else ""))


def md5(p: Path) -> str:
    return hashlib.md5(p.read_bytes()).hexdigest()


def main() -> int:
    print("=" * 78)
    print("ADR-0119 第 6 门禁 · 内置默认资产共享可见契约")
    print("=" * 78)

    # ── G1 静态真值存在且四类默认组非空 ──────────────────────────
    print("\n[G1] 内置默认资产真值（静态共享层）")
    ck("[G1] manifest.json 存在", MANIFEST.is_file())
    m = json.loads(MANIFEST.read_text("utf-8")) if MANIFEST.is_file() else {"items": []}
    items = m.get("items", [])
    by_group = {}
    for it in items:
        by_group.setdefault(it.get("group", "?"), []).append(it)
    ck("[G1] 内置 items 非空", len(items) > 0, "count=%d" % len(items))
    for g in ("voices", "voice_samples", "bgm", "avatars", "fonts"):
        ck("[G1] 默认组 %s 非空（保留示例资产）" % g,
           len(by_group.get(g, [])) > 0, "%d 项" % len(by_group.get(g, [])))
    # 实体文件也在
    sm = MANIFEST.parent
    for g in ("voices", "bgm", "avatars"):
        d = sm / g
        n = len([p for p in d.glob("*") if p.is_file()]) if d.is_dir() else 0
        ck("[G1] 实体目录 %s/ 有文件" % g, n > 0, "%d 文件" % n)

    # ── G2 内置项不归属任何账号 ──────────────────────────────────
    print("\n[G2] 内置项无 owner_user_id（全员可见，不按账号过滤）")
    owned = [it for it in items if "owner_user_id" in it or it.get("owner")]
    ck("[G2] 29 项内置资产均未打 owner 标记", not owned, "owned=%d" % len(owned))
    ids_builtin = [it["id"] for it in items]
    ck("[G2] 内置项 id 无 upload: 前缀",
       not any(str(i).startswith("upload:") for i in ids_builtin))

    # ── G3 catalog 不经过 SQL owner 过滤 ──────────────────────────
    print("\n[G3] catalog 组装链路（内置项不过 owner SQL）")
    mp = MEDIA_PY.read_text("utf-8")
    ck("[G3] _catalog() = manifest + 上传 + 插件",
       "raw = _read_manifest().get(\"items\", []) + _scan_uploads()" in mp
       and "template_plugins.cover_assets()" in mp)
    ck("[G3] media.py 全文无 pred_where/pred_and（内置项不经 SQL 过滤）",
       "pred_where" not in mp and "pred_and" not in mp
       and "owner_user_id" not in mp)
    ck("[G3] _read_manifest() 读共享 static_media/manifest.json",
       "MEDIA_DIR / \"manifest.json\"" in mp and "config.APP_DIR / \"static_media\"" in mp)
    ck("[G3] 上传项 id 用 upload: 前缀区分", "\"upload:\" + rel" in mp)

    # ── G4 /media 共享托管 ────────────────────────────────────────
    print("\n[G4] /media 静态托管：共享只读，只验登录不按 owner 分片")
    mainp = MAIN_PY.read_text("utf-8")
    ck("[G4] _media_dir = identity.static_media_dir()（共享）",
       "_media_dir = identity.static_media_dir()" in mainp)
    ck("[G4] /media/{path:path} 存在且调 _static_uid（验登录）",
       "\"/media/{path:path}\"" in mainp and "_static_uid(request)" in mainp)
    idp = IDENTITY_PY.read_text("utf-8")
    ck("[G4] static_media_dir() 明确注释「多用户下共享、不分片」",
       "多用户下共享、不分片" in idp and "config.APP_DIR / \"static_media\"" in idp)

    # ── G5 新账号自动播种默认库 ──────────────────────────────────
    print("\n[G5] _seed_entities 从共享 catalog 播种默认值（每个账号都有）")
    ck("[G5] _seed_entities 存在且被 get_state 调用",
       "def _seed_entities(" in mp and "_seed_entities(_load_state(), _catalog())" in mp)
    ck("[G5] 播种 voices（默认音色非空才不覆盖用户编辑）",
       "if not st[\"voices\"]:" in mp and "kind\": \"默认音色\"" in mp)
    ck("[G5] 播种 avatars（默认形象）",
       "if not st[\"avatars\"]:" in mp and "免训练数字人" in mp)
    ck("[G5] state.json 按 uid 分片（各自保留自己的编辑）",
       "def state_file(" in idp and "\"users\" / (u or uid())" in idp)

    # ── G6 自定义扩展按 uid 隔离 ─────────────────────────────────
    print("\n[G6] 用户自定义扩展天然隔离（上传/state 按 uid 分片）")
    ck("[G6] uploads_dir() 多用户态按 _scoped_root 分片",
       "config.UPLOADS_DIR if not MULTI else _scoped_root(u) / \"uploads\"" in idp)
    ck("[G6] media.py 用 identity.uploads_dir() / state_file()",
       "identity.uploads_dir()" in mp and "identity.state_file()" in mp)
    ck("[G6] 单机态 helper no-op（零回归）",
       "if not MULTI:" in idp and "return config.DATA_DIR" in idp)

    # ── G7 四处 manifest 一致（默认值没被单独清掉）────────────────
    print("\n[G7] 源仓 + 三包 manifest 逐字节一致")
    exist = [p for p in FOUR_MANIFESTS if p.is_file()]
    ck("[G7] 四处 manifest 均存在", len(exist) == 4, "%d/4" % len(exist))
    hs = {str(p.relative_to(ROOT)): md5(p) for p in exist}
    ck("[G7] 四处 md5 全等", len(set(hs.values())) == 1, str(list(set(hs.values()))))
    for p in exist:
        d = json.loads(p.read_text("utf-8"))
        ck("[G7] %s items=%d" % (p.parent.parent.parent.name, len(d.get("items", []))),
           len(d.get("items", [])) == len(items))

    passed = sum(1 for _, o in R if o)
    print("\n" + "=" * 78)
    print("BUILTIN_ASSETS_GUARD %d / %d FAILED=%d" % (passed, len(R), len(R) - passed))
    return 0 if passed == len(R) else 1


if __name__ == "__main__":
    sys.exit(main())
