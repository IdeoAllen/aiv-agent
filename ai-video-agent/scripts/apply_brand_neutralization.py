#!/usr/bin/env python3
"""一次性品牌中性化（ADR-0019）· 2026-11-26。

只做「原作品/厂商品牌标识 → 中性技术术语」的纯文本替换：
  - 不改动任何逻辑、字段名、环境变量名、端口、8-stage 契约、提示词正文内容
  - 不触碰 data/（历史报告）、_reference/ 与 _archive_canvas/（原始取证）
  - 不触碰 app/static_media/manifest.json（由专用脚本重建）
  - 不触碰二进制资源（由 quarantine_assets.py 隔离）

运行后写出 data/brand_neutralization_report.json 作为完整审计记录。
本文件与 brand_guard.py、盘点文档因「必须包含待清除词表」被 guard 明确排除。
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# 有序：长词 / 完整路径在前，避免短词先替换破坏长词
RULES: list[tuple[str, str]] = [
    # ---- 上游厂商目录与产品名 ----
    ("C:\\qiboshi\\4.0\\MetaHuman-V2\\resources\\backend\\_internal\\template",
     "上游参考实现模板目录（已本地化）"),
    ("C:/qiboshi/4.0/MetaHuman-V2/resources/backend/_internal/template",
     "上游参考实现模板目录（已本地化）"),
    ("C:\\qiboshi\\MetaHuman-2\\MetaHuman4_V2", "上游参考实现目录"),
    ("C:\\qiboshi\\4.0\\MetaHuman-V2", "上游参考实现目录"),
    ("C:/qiboshi/4.0/MetaHuman-V2", "上游参考实现目录"),
    ("C:\\qiboshi", "上游参考实现目录"),
    ("C:/qiboshi", "上游参考实现目录"),
    ("qiboshi", "上游参考实现"),
    # ---- 可执行 / 产品线标识 ----
    ("KrLongAI.exe", "兼容引擎可执行文件"),
    ("KrLongAI", "兼容引擎"),
    ("MetaHuman-V2", "兼容引擎 v2"),
    ("MetaHuman4_V2", "兼容引擎目录"),
    ("MetaHuman-2", "兼容引擎目录"),
    ("MetaHuman", "兼容引擎"),
    ("metahuman4", "compat"),
    (r"D:\\project\\metahuman\\", "（模板内历史路径，未使用）/"),
    (r"D:/project/metahuman/", "（模板内历史路径，未使用）/"),
    ("D:\\project\\metahuman", "（模板内历史路径，未使用）"),
    ("D:/project/metahuman", "（模板内历史路径，未使用）"),
    # ---- 旧产品名 / 宣传语 ----
    ("口播智能体 4.0", "上游参考产品"),
    ("爆款口播视频智能体", "上游参考产品"),
    ("星际控制台", "上游控制台"),
    ("灵感成片，获客有凭", "（原宣传语，已移除）"),
    ("创舰1.png", "原品牌图标.png"),
    ("创舰.png", "原品牌图标.png"),
    ("创舰1", "原品牌图标"),
    ("创舰", "原品牌图标"),
    # ---- 第三方画布工具代号 ----
    ("ChunriCanvas", "画布工具"),
    ("春日画布 v2.0.0", "画布工具 v2.0.0"),
    ("春日画布", "画布工具"),
    ("春日式", "左右分栏式"),
    ("春日", "画布工具"),
    # ---- 旧设计风格名 ----
    ("深空蓝科技", "深色渐变风格"),
    # ---- 随包源码里的「参考实现版本」措辞（保留技术事实，去掉品牌化表述） ----
    ("（4.0 复用）", "（兼容引擎增强）"),
    ("4.0 复用", "兼容引擎增强"),
    ("4.0 桌面端", "兼容引擎服务"),
    ("4.0 宗旨", "参考设计宗旨"),
    ("4.0 后端", "参考实现后端"),
    ("4.0 前端", "参考实现前端"),
    ("4.0 安装包", "参考实现安装包"),
    ("4.0 app.asar", "参考实现 asar"),
    ("未装 4.0", "未装兼容引擎"),
    ("逐字照搬", "对齐"),
]

# 参与替换的文本后缀；目录白名单之外的文件一律跳过
EXTS = {".py", ".md", ".json", ".html", ".ts", ".vue", ".css", ".txt", ".bat"}
SCAN_DIRS = ["adapters", "app", "webapp/src", "scripts", "tests", "docs", "preview"]
SKIP_PARTS = {"__pycache__", "node_modules", ".git"}
SKIP_FILES = {
    "app/static_media/manifest.json",          # 由 rebuild_manifest 单独处理
    "scripts/apply_brand_neutralization.py",   # 自身（含词表）
    "scripts/brand_guard.py",                  # 词表持有者
    "docs/品牌与UI复刻痕迹盘点.md",             # 盘点文档按设计保留原词
}
# 历史报告 / 取证原始件不动
SKIP_DIR_PREFIX = {"data", "_reference", "_archive_canvas", "app/web_dist"}


def eligible(rel: str) -> bool:
    p = Path(rel)
    if p.suffix.lower() not in EXTS:
        return False
    if any(part in SKIP_PARTS for part in p.parts):
        return False
    if rel in SKIP_FILES:
        return False
    if any(rel.startswith(d + "/") or rel == d for d in SKIP_DIR_PREFIX):
        return False
    return True


def main() -> int:
    changed: list[dict] = []
    total_hits = 0
    for d in SCAN_DIRS:
        base = ROOT / d
        if not base.exists():
            continue
        for f in sorted(base.rglob("*")):
            if not f.is_file():
                continue
            rel = f.relative_to(ROOT).as_posix()
            if not eligible(rel):
                continue
            try:
                text = f.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            orig = text
            applied: list[str] = []
            for old, new in RULES:
                n = text.count(old)
                if n:
                    text = text.replace(old, new)
                    applied.append(f"{old} -> {new} x{n}")
                    total_hits += n
            if text != orig:
                f.write_text(text, encoding="utf-8")
                changed.append({"file": rel, "rules": applied})

    report = {
        "version": "ADR-0019 brand neutralization",
        "files_changed": len(changed),
        "replacements": total_hits,
        "skipped_by_design": sorted(SKIP_FILES),
        "excluded_dirs": sorted(SKIP_DIR_PREFIX),
        "changes": changed,
    }
    out = ROOT / "data" / "brand_neutralization_report.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"files_changed={len(changed)} replacements={total_hits}")
    for c in changed:
        print(f"  {c['file']}: {len(c['rules'])} rule(s)")
    print(f"report -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
