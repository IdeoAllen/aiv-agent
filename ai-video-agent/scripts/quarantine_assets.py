#!/usr/bin/env python3
"""隔离原品牌标识资源（ADR-0019）· 只移动、不删除、可一键还原。

背景：`/media` 挂载整个 app/static_media，原品牌 logo 即使前端不引用，
仍可通过 /media/icons/xxx 直接访问。必须移出公开目录才算真正剔除。

目标隔离目录：data/_quarantine_brand/
  - 不在 /media 挂载范围内（对外不可访问）
  - 不在 green 包 BUNDLE 内（不随包）
  - 已在 .gitignore（data/）中

用法：
  python scripts/quarantine_assets.py              # dry-run，只列清单，不动文件
  python scripts/quarantine_assets.py --apply      # 执行隔离并写审计 manifest
  python scripts/quarantine_assets.py --restore    # 按 manifest 完整还原
  python scripts/quarantine_assets.py --status     # 查看当前状态
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ICONS = ROOT / "app" / "static_media" / "icons"
QUAR = ROOT / "data" / "_quarantine_brand"
RECORD = ROOT / "data" / "quarantine_manifest.json"

# 原品牌深蓝六边形标识的多份拷贝（已逐个目视确认为同一图形）
TARGETS = ["app.ico", "app.png", "source.png", "创舰.png", "创舰1.png"]


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def status() -> dict:
    present = [n for n in TARGETS if (ICONS / n).is_file()]
    quarantined = [n for n in TARGETS if (QUAR / n).is_file()]
    return {"still_public": present, "quarantined": quarantined,
            "record_exists": RECORD.is_file()}


def apply() -> int:
    QUAR.mkdir(parents=True, exist_ok=True)
    moved = []
    for n in TARGETS:
        src = ICONS / n
        if not src.is_file():
            continue
        dst = QUAR / n
        if dst.exists():
            print(f"SKIP 目标已存在: {dst}")
            continue
        info = {"name": n, "from": src.relative_to(ROOT).as_posix(),
                "to": dst.relative_to(ROOT).as_posix(),
                "size": src.stat().st_size, "sha256": sha256(src),
                "reason": "原品牌标识，禁止对外可见 / 禁止随包"}
        shutil.move(str(src), str(dst))
        moved.append(info)
        print(f"MOVED {info['from']} -> {info['to']} ({info['size']} B)")
    RECORD.write_text(json.dumps({"items": moved}, ensure_ascii=False, indent=2),
                      encoding="utf-8")
    print(f"quarantined={len(moved)}  record={RECORD}")
    return 0


def restore() -> int:
    if not RECORD.is_file():
        print("无隔离记录，无需还原")
        return 1
    items = json.loads(RECORD.read_text(encoding="utf-8")).get("items", [])
    n = 0
    for it in items:
        src, dst = ROOT / it["to"], ROOT / it["from"]
        if not src.is_file():
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))
        print(f"RESTORED {it['to']} -> {it['from']}")
        n += 1
    print(f"restored={n}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--restore", action="store_true")
    ap.add_argument("--status", action="store_true")
    a = ap.parse_args()
    if a.restore:
        return restore()
    if a.apply:
        return apply()
    s = status()
    if a.status:
        print(json.dumps(s, ensure_ascii=False, indent=2))
        return 0
    print("=== DRY RUN（不修改任何文件）===")
    for n in TARGETS:
        p = ICONS / n
        print(f"  {'[存在]' if p.is_file() else '[已移走]'} {p.relative_to(ROOT).as_posix()}"
              + (f"  {p.stat().st_size} B" if p.is_file() else ""))
    print(f"将隔离到: {(QUAR).relative_to(ROOT).as_posix()}")
    print("确认后执行: python scripts/quarantine_assets.py --apply")
    print("还原命令  : python scripts/quarantine_assets.py --restore")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
