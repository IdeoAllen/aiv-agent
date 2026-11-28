# -*- coding: utf-8 -*-
"""只读取证：4.0 发布页 + JsBridge 里「发视频号」的真实实现链路。"""
import re
from pathlib import Path

A = Path("工程底座/asar_dump/dist/assets")

# 关键词 -> 上下文宽度
KW = [
    "publishVideo", "startPublishStream", "onPublishStreamEvent", "publishStream",
    "shipinhao", "videoAccount", "video_account", "sph", "weixin", "wechat",
    "channels", "视频号", "抖音", "publishType", "platformType",
    "platformList", "platforms", "platform", "accountList", "getAccounts",
    "autoPublish", "auto_publish",
]

FILES = ["release-CfZ-uod4.js", "index-D6FiXhm3.js"]

def show(fname, width=320, maxhits=6):
    p = A / fname
    s = p.read_text(encoding="utf-8", errors="ignore")
    print(f"\n########## {fname} (len={len(s)}) ##########")
    for kw in KW:
        hits = list(re.finditer(re.escape(kw), s))
        if not hits:
            continue
        print(f"\n===== [{kw}] {len(hits)} hits =====")
        seen = set()
        n = 0
        for m in hits:
            a = max(0, m.start() - width)
            b = min(len(s), m.end() + width)
            ctx = s[a:b].replace("\n", " ")
            if ctx in seen:
                continue
            seen.add(ctx)
            print(f"  @{m.start()}: ...{ctx}...")
            n += 1
            if n >= maxhits:
                break

for f in FILES:
    show(f)
print("\n===== DONE =====")
