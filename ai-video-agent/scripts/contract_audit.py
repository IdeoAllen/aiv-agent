"""能力真值表校验（ADR-0018）。

前端控件空转是这个项目反复出现的问题（personaInfo、声音参数、画质修复、
字幕样式、封面标题、SRT 编辑…每次都是「控件在、后端零接收」）。
本脚本把 `adapters/contracts/capabilities.json` 作为唯一真值表，
自动校验每个 status=wired 的项：

  - frontend_key 必须真的出现在 webapp/src/stores/flow.ts（确实提交了）
  - backend_key  必须真的出现在后端消费代码里（确实有人读）

任一条不成立即为 broken，发布门禁会硬阻断 —— 杜绝「说接了其实没接」。
ui_only 项要求在 UI 上出现「暂不生效」标注，避免默默留着伪功能。

用法：
  python scripts/contract_audit.py                 # 摘要
  python scripts/contract_audit.py --json         # 完整 JSON
  python scripts/contract_audit.py --strict       # 校验不通过则 exit 1
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

CAP = ROOT / "adapters" / "contracts" / "capabilities.json"
FLOW = ROOT / "webapp" / "src" / "stores" / "flow.ts"
BACKEND_FILES = [ROOT / "app" / "services" / "scheduler.py",
                 ROOT / "adapters" / "contracts" / "rules" / "m40_style.py"]
BACKEND_FILES += sorted((ROOT / "adapters" / "local").glob("*.py"))
# ADR-0032：项目字段的真实写入点在 app/routers/（如 projects.douyin_url），
# 以及 4.0 原路径文案提取路由；此前漏扫会让 wired 项被误判为「后端没人读」。
BACKEND_FILES += sorted((ROOT / "app" / "routers").glob("*.py"))
BACKEND_FILES += [ROOT / "app" / "services" / "douyin_extract.py"]
STEP_VUES = sorted((ROOT / "webapp" / "src" / "steps").glob("*.vue"))


def _read(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8")
    except OSError:
        return ""


def audit() -> dict:
    try:
        cap = json.loads(CAP.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return {"ok": False, "error": f"能力真值表不可读：{e}",
                "broken": [], "ui_only": []}
    controls = cap.get("controls") or []
    flow = _read(FLOW)
    backend = "\n".join(_read(p) for p in BACKEND_FILES)
    vue = "\n".join(_read(p) for p in STEP_VUES)

    broken = []
    for c in controls:
        if c.get("status") != "wired":
            continue
        fk, bk = c.get("frontend_key") or "", c.get("backend_key") or ""
        miss = []
        if not fk or fk not in flow:
            miss.append("frontend:" + (fk or "<未声明>"))
        if not bk or bk not in backend:
            miss.append("backend:" + (bk or "<未声明>"))
        if miss:
            broken.append({"path": c.get("path"), "missing": miss})

    by = Counter(str(c.get("status") or "unknown") for c in controls)
    ui_only = [c.get("path") for c in controls
               if c.get("status") == "ui_only"]
    annotated = "暂不生效" in vue
    issues = []
    if broken:
        issues.append(f"{len(broken)} 个 wired 项在代码里找不到对应链路")
    if ui_only and not annotated:
        issues.append("存在 ui_only 控件但 UI 未标注「暂不生效」")
    return {
        "ok": not issues,
        "capabilities_version": cap.get("version"),
        "total_controls": len(controls),
        "by_status": dict(by),
        "wired_verified": by.get("wired", 0) - len(broken),
        "broken": broken,
        "ui_only_count": len(ui_only),
        "ui_only": ui_only,
        "ui_annotated": annotated,
        "issues": issues,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--strict", action="store_true")
    a = ap.parse_args()
    r = audit()
    if a.json:
        print(json.dumps(r, ensure_ascii=False, indent=2))
    else:
        print("能力真值表校验 · " + ("PASS" if r["ok"] else "FAIL"))
        print(f"  控件总数 {r.get('total_controls')}  "
              f"wired 已验证 {r.get('wired_verified')}  "
              f"ui_only {r.get('ui_only_count')}  "
              f"UI 标注={r.get('ui_annotated')}")
        for i in r.get("issues") or []:
            print("  ! " + i)
        for b in r.get("broken") or []:
            print(f"  × {b['path']}: {', '.join(b['missing'])}")
    return 0 if (r["ok"] or not a.strict) else 1


if __name__ == "__main__":
    sys.exit(main())
