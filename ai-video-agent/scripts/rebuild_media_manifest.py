#!/usr/bin/env python3
"""重建 app/static_media/manifest.json（ADR-0019 品牌去耦合 + 授权标注）。

- source 改中性说明，不再出现上游厂商/安装路径
- 删除 5 个原品牌 logo 条目（文件由 quarantine_assets.py 移出公开目录）
- 每个 item 标注 license：self-owned / free-commercial / unverified
- 顶层给出 license_summary，供 release_gate 与 brand_guard 读取

可重复运行（幂等）。用法：python scripts/rebuild_media_manifest.py
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "app" / "static_media" / "manifest.json"

# 原品牌标识（同一深蓝六边形图形的多份拷贝），不进入公开素材清单
BRAND_ICONS = {"app.ico", "app.png", "source.png", "创舰.png", "创舰1.png"}
FREE_FONTS = ("AlibabaPuHuiTi", "AlimamaShuHeiTi", "得意黑")


def license_of(item: dict) -> str:
    name = str(item.get("name", ""))
    file = str(item.get("file", ""))
    if "成哥" in name or "成哥" in file:
        return "self-owned"
    if item.get("group") == "fonts" and any(k in file for k in FREE_FONTS):
        return "free-commercial"
    return "unverified"


def main() -> int:
    data = json.loads(MANIFEST.read_text(encoding="utf-8"))
    before = len(data.get("items", []))
    kept = [it for it in data.get("items", [])
            if not (it.get("group") == "icons" and it.get("file") in BRAND_ICONS)]
    removed = [it.get("file") for it in data.get("items", []) if it not in kept]

    for it in kept:
        it["license"] = license_of(it)

    groups = sorted({it.get("group") for it in kept if it.get("group")})
    summary: dict[str, int] = {}
    for it in kept:
        k = it["license"]
        summary[k] = summary.get(k, 0) + 1

    out = {
        "source": "本地素材库（逐项来源与授权状态见 docs/素材与字体授权清单.md）",
        "groups": groups,
        "count": len(kept),
        "license_summary": summary,
        "license_note": {
            "self-owned": "用户自有素材，可随包",
            "free-commercial": "明确免费商用许可（阿里系字体 / 得意黑 OFL-1.1），可随包",
            "unverified": "外部导入、授权未核实：默认不得随商业包分发，须替换或取得授权",
        },
        "items": kept,
    }
    MANIFEST.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"items: {before} -> {len(kept)}; removed brand icons: {removed}")
    print(f"license_summary: {summary}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
