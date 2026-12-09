# -*- coding: utf-8 -*-
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
p = ROOT / ".workbuddy" / "memory" / "MEMORY.md"
t = p.read_text(encoding="utf-8")
for old, new in [
    ("## 一、红线（勿违背）", "## 一、红线"),
    ("## 三、当前真值（2026-12-01）", "## 三、当前真值"),
    ("## 八、双版本（ADR-0071~0074）与待拍板", "## 八、双版本与待拍板"),
    ("- 基线：三门禁 PASS（HARD 0/WARN 4）；全站 83 项 FAIL 0。",
     "- 基线：三门禁 PASS（HARD 0/WARN 4）；全站 83 项 FAIL 0。"),
]:
    if old == new:
        continue
    assert t.count(old) == 1, "count=%d %r" % (t.count(old), old[:30])
    t = t.replace(old, new, 1)
p.write_bytes(t.encode("utf-8"))
print("MEMORY chars", len(t), "| within3000", len(t) <= 3000)
