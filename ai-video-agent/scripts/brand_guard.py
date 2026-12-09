#!/usr/bin/env python3
"""发布前品牌门禁（ADR-0019）· 防止原参考软件品牌信息回潮。

检查分两层：
  Tier 1（--strict 硬阻断）：随交付包分发的目录 —— adapters/、app/（不含构建产物）、
      webapp/src/、webapp/index.html、app/static_media/manifest.json；
      另外检查公开目录里的原品牌 logo 文件名、manifest 结构与隔离状态。
  Tier 2（告警）：docs/、scripts/、preview/、tests/ —— 历史溯源，
      白名单文件（词表持有者 / 盘点文档）按设计排除。

设计边界（重要，避免误伤协议字段）：
  - `metahuman_name` / `AIV_METAHUMAN_URL` / `meta_human_video` 等是兼容引擎的
    **接口字段名与环境变量名**，属协议事实，不是品牌展示，允许保留。
    门禁只禁 `metahuman4` 这类原产品线标识。
  - 版本号 `4.0` 单独出现不作为品牌词（技术代号），仅禁产品全名组合。
  - 平台名（抖音 / instagram）与第三方服务名（配置选项）属描述性使用，不禁。

用法：python scripts/brand_guard.py [--strict] [--json]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# 精确禁用词：原作品/厂商品牌标识（大小写不敏感匹配时用小写形式）
BANNED = [
    "krlongai", "krlong", "qiboshi", "创舰",
    "metahuman-v2", "metahuman4_v2", "metahuman-2", "metahuman4",
    "口播智能体", "爆款口播视频智能体", "星际控制台",
    "灵感成片", "获客有凭", "chunricanvas", "春日画布", "春日式",
    "深空蓝科技",
]

# 原品牌 logo 文件名（曾为同一深蓝六边形图形的多份拷贝）
BRAND_LOGO_FILES = ["app.ico", "app.png", "source.png", "创舰.png", "创舰1.png"]

TIER1_DIRS = ["adapters", "app", "webapp/src"]
TIER1_FILES = ["webapp/index.html", "app/static_media/manifest.json"]
TIER2_DIRS = ["docs", "scripts", "preview", "tests"]

# 按设计必须保留待清除词表 / 盘点原词的文件
WHITELIST = {
    "scripts/brand_guard.py",
    "scripts/apply_brand_neutralization.py",
    "scripts/quarantine_assets.py",
    "scripts/rebuild_media_manifest.py",
    "docs/品牌与UI复刻痕迹盘点.md",
    "docs/素材与字体授权清单.md",
    "tests/unit/test_brand_guard.py",  # 单测必须注入原词才能验证拦截
}
# 从不扫描（运行期产物 / 构建产物 / 原始取证）
EXCLUDE_PREFIX = {"data", "_reference", "_archive_canvas", "app/web_dist",
                  "node_modules", ".git", "__pycache__"}
TEXT_EXTS = {".py", ".md", ".json", ".html", ".ts", ".vue", ".css", ".txt", ".bat"}


def _excluded(rel: str) -> bool:
    p = Path(rel)
    if rel in WHITELIST or any(part in EXCLUDE_PREFIX for part in p.parts):
        return True
    if "__pycache__" in p.parts or p.suffix.lower() not in TEXT_EXTS:
        return True
    return False


# ADR-0085：owner 拍板的自有产品全名「一念口播智能体」天然含禁用子串「口播智能体」。
# 匹配前先剥掉自有全名再比对：上游裸名「口播智能体」等其余写法仍会被拦截，不放松门禁。
OWNED_NAMES = ["一念口播智能体"]


def hits_in(text: str) -> list[dict]:
    """返回文本中命中的禁用词（大小写不敏感）。抽成函数便于单测与复用。

    做最长匹配去重：如 `KrLongAI` 同时含 `krlong`，只报更长的一条，避免重复计数。
    """
    for owned in OWNED_NAMES:
        text = text.replace(owned, "")
    low = text.lower()
    found = [(w, low.count(w.lower())) for w in BANNED if w.lower() in low]
    kept = [(w, c) for (w, c) in found
            if not any(w != other and w in other for other, _ in found)]
    return [{"word": w, "count": c} for w, c in kept]


def scan(dirs: list[str], extra_files: list[str] | None = None) -> list[dict]:
    hits: list[dict] = []
    seen: set[str] = set()
    paths: list[Path] = []
    for d in dirs:
        base = ROOT / d
        if base.exists():
            paths += [p for p in base.rglob("*") if p.is_file()]
    for f in extra_files or []:
        p = ROOT / f
        if p.is_file():
            paths.append(p)
    for p in paths:
        rel = p.relative_to(ROOT).as_posix()
        if rel in seen or _excluded(rel):
            continue
        seen.add(rel)
        try:
            text = p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for h in hits_in(text):
            hits.append({"file": rel, **h})
    return hits


def filename_check() -> list[dict]:
    """公开静态目录里不允许再出现原品牌 logo 文件。"""
    icons = ROOT / "app" / "static_media" / "icons"
    out = []
    if icons.is_dir():
        for name in BRAND_LOGO_FILES:
            p = icons / name
            if p.is_file():
                out.append({"file": p.relative_to(ROOT).as_posix(),
                            "reason": "原品牌 logo 仍在 /media 公开目录"})
    return out


def manifest_check() -> dict:
    p = ROOT / "app" / "static_media" / "manifest.json"
    if not p.is_file():
        return {"ok": False, "reason": "manifest 不存在"}
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:
        return {"ok": False, "reason": f"manifest 解析失败: {e}"}
    items = d.get("items", [])
    brand_items = [it.get("file") for it in items
                   if it.get("group") == "icons" and it.get("file") in BRAND_LOGO_FILES]
    has_license = all("license" in it for it in items)
    src = str(d.get("source", ""))
    src_clean = not any(w in src.lower() for w in ("qiboshi", "krlong", "创舰"))
    return {
        "ok": not brand_items and has_license and src_clean,
        "brand_icon_items": brand_items,
        "all_items_have_license": has_license,
        "source_neutral": src_clean,
        "license_summary": d.get("license_summary", {}),
        "count": d.get("count"),
    }


def quarantine_check() -> dict:
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        import quarantine_assets as qa  # type: ignore
        s = qa.status()
        return {"ok": not s["still_public"], **s}
    except Exception as e:
        return {"ok": False, "reason": str(e)}


def audit() -> dict:
    t1 = scan(TIER1_DIRS, TIER1_FILES)
    t2 = scan(TIER2_DIRS)
    fn = filename_check()
    mf = manifest_check()
    qu = quarantine_check()
    violations = t1 + fn
    if not mf["ok"]:
        violations.append({"file": "app/static_media/manifest.json",
                           "word": "manifest 结构/来源不合格", "count": 1})
    if not qu.get("ok"):
        violations.append({"file": "data/_quarantine_brand",
                           "word": "原品牌 logo 未完成隔离", "count": 1})
    return {
        "ok": not violations,
        "tier1_text_hits": t1,
        "tier2_text_hits": t2,
        "filename_hits": fn,
        "manifest": mf,
        "quarantine": qu,
        "banned_words": BANNED,
        "whitelist": sorted(WHITELIST),
        "excluded_dirs": sorted(EXCLUDE_PREFIX),
        "violations": violations,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--strict", action="store_true")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    rep = audit()
    out = ROOT / "data" / "brand_guard_report.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
    if a.json:
        print(json.dumps(rep, ensure_ascii=False, indent=2))
    else:
        print(f"品牌门禁: {'PASS' if rep['ok'] else 'BLOCKED'}")
        print(f"  Tier1 文本命中 : {len(rep['tier1_text_hits'])}")
        print(f"  Tier2 告警命中 : {len(rep['tier2_text_hits'])}")
        print(f"  公开目录 logo  : {len(rep['filename_hits'])}")
        print(f"  manifest       : {'OK' if rep['manifest']['ok'] else 'FAIL'} "
              f"(license={rep['manifest'].get('license_summary')})")
        print(f"  隔离状态       : {'OK' if rep['quarantine'].get('ok') else 'FAIL'}")
        for v in rep["violations"][:10]:
            print(f"  ! {v['file']} :: {v['word']}")
        print(f"  报告 -> {out}")
    if a.strict and not rep["ok"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
