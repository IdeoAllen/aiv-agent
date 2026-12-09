# -*- coding: utf-8 -*-
"""Final trim: cut >=70 chars to bring MEMORY.md safely under 3000."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
p = ROOT / ".workbuddy" / "memory" / "MEMORY.md"
t = p.read_text(encoding="utf-8")


def rep(old, new):
    global t
    assert t.count(old) == 1, "count=%d for %r" % (t.count(old), old[:40])
    t = t.replace(old, new, 1)


# 1) 头部说明合并
rep("# 项目长期笔记 · 爆款口播智能体（5.8）\n> 细节见 `ai-video-agent/docs/DECISIONS/`。",
    "# 项目长期笔记 · 爆款口播智能体（5.8）\n> ADR 见 `ai-video-agent/docs/DECISIONS/`。")

# 2) 第一节红线首条压缩
rep("- **技术复刻+风格对标，非产品设计、不自创**：先只读取证 4.0\n"
    "  `C:\\qiboshi\\4.0\\MetaHuman-V2\\resources\\app.asar`，照分层/接口/兜底复刻；不新增 4.0\n"
    "  没有的引擎/字段/面板/自创表。复刻=功能+底层+**每个 skill 用法**；**界面绝不能改**。",
    "- **技术复刻+风格对标，不自创**：先只读取证 4.0 `C:\\qiboshi\\4.0\\MetaHuman-V2\\\n"
    "  resources\\app.asar`，照分层/接口/兜底复刻；不新增 4.0 没有的引擎/字段/面板/自创表。\n"
    "  复刻=功能+底层+**每个 skill 用法**；**界面绝不能改**。")

# 3) ADR-0073 两行压成一行（真值关键词保留）
rep("- **ADR-0073** 云模型实测全通：qwen-plus 直连 10/10 + 8765 E2E 9/9，rewrite/title 落库\n"
    "  `engine_source=cloud/real=true`；edge-tts 217KB wav；零改动。",
    "- **ADR-0073** 云模型实测全通：qwen-plus 直连 10/10 + E2E 9/9，rewrite/title 落库\n"
    "  `engine_source=cloud/real=true`；零改动。")

# 4) 第一节事故红线压缩
rep("- **事故红线**：绝不对 `AIAgent-clone` 发空 body POST/PATCH/DELETE；写路由零请求静态\n"
    "  核对；SPA catch-all 未知 GET 返 200 HTML，勿用 GET 状态码判路由。",
    "- **事故红线**：绝不对 `AIAgent-clone` 发空 body POST/PATCH/DELETE；写路由零请求静态\n"
    "  核对；SPA catch-all 未知 GET 返 200 HTML，勿用 GET 判路由。")

p.write_bytes(t.encode("utf-8"))
print("MEMORY chars", len(t), "| within3000", len(t) <= 3000)
