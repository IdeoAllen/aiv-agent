# -*- coding: utf-8 -*-
"""抽取 4.0 release 发布循环完整原文（逐平台 publish(C) 权威真值）。"""
from pathlib import Path
p = Path("工程底座/asar_dump/dist/assets/release-CfZ-uod4.js")
s = p.read_text(encoding="utf-8", errors="ignore")
# 发布主循环在 @29600-30300 附近
blk = s[29400:30350]
print("===== BLOCK 29400-30350 =====")
# 按 ; 和 } 断行便于阅读
import re
for seg in re.split(r"(?<=[;{}])", blk):
    if seg.strip():
        print(seg)
print("\n===== KEY ANCHORS =====")
for kw in ("publish(", "platform", "selectedPlatform", "getPlatform", "for(", "forEach", "await I.project.publish"):
    for m in list(re.finditer(re.escape(kw), s))[:8]:
        a = max(0, m.start()-120); b = min(len(s), m.end()+180)
        print(f"[{kw} @{m.start()}] ...{s[a:b]}...")
