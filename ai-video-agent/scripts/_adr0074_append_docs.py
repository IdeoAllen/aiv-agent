# -*- coding: utf-8 -*-
"""ADR-0074: byte-level append of README index + daily log + MEMORY note.
No shell heredoc, no Edit tool round-trip: avoids CJK corruption / CRLF rewrite.
"""
from __future__ import annotations
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

README = ROOT / "ai-video-agent" / "docs" / "DECISIONS" / "README.md"
LOG = ROOT / ".workbuddy" / "memory" / "2026-12-01.md"
MEM = ROOT / ".workbuddy" / "memory" / "MEMORY.md"


def append_if_absent(p: Path, marker: str, block: str):
    t = p.read_text(encoding="utf-8")
    if marker in t:
        print("SKIP (already present):", p.name)
        return
    sep = "" if t.endswith("\n") else "\n"
    p.write_text(t + sep + block, encoding="utf-8")
    print("APPENDED:", p.name, "+%d chars" % len(block))


readme_block = (
    "\n- [ADR-0074 Key 甄别与模型配置页分层设计]"
    "(ADR-0074-Key甄别与模型配置页分层设计.md) — 成哥给出 sk-2315…4e20 问「可以不」+ 要求模型配置页按本地/云端大方向严谨分层；"
    "Key 5/5 实测：sk-+32hex=阿里百炼形态、sha256 与 keystore dashscope 槽位完全相同（即当前已生效那把）、真发 qwen-plus 1.13s 返回、"
    "试探火山 401 证实非火山 Key，「可以用且已在用、无需重填」；"
    "4.0 只读取证：服务与模型配置页=6 张卡 2+2+2 三段网格平铺、无本地/云端一级分组、区分下沉到卡内 radio；"
    "故不拆卡，改四级层次（版本方向只读对照 → 三段分组显式化 → 六卡逐字不动 → 卡内本地/云选择），"
    "方向层取 capability.json editions + llm-status 真值、零新增控件、零后端改动、如实回落「默认（本地优先）」；"
    "6 主题+375 移动端 13/13 PASS、源码级零删改（6/6 卡去缩进逐字一致 + 两函数一致 + 控件 16=16）、"
    "对比度 label≥6.07 / 值≥13.47、三门禁 PASS、83 项 FAIL 0；前端需 Ctrl+R。\n"
)

log_block = (
    "\n## ADR-0074 · Key 甄别与模型配置页分层设计（2026-12-01）\n"
    "- 成哥给 `sk-2315…4e20` 问「可以不」+「模型配置页按本地和云端大方向严谨设计、有层次、清晰简洁」。\n"
    "- Key 甄别 `_adr0074_key_verify.py` 5/5：classify_llm_key=sk-+32hex 阿里百炼形态 usable=true；"
    "sha256 与加密 keystore 的 dashscope 槽位完全相同（8cfb77def8d72154，其余 4 槽空）= 当前 8765/ADR-0073 已在生效那把；"
    "真发 qwen-plus 1.13s 返回「连通正常」；同 Key 试探火山方舟 401 AuthenticationError → 非火山 Key。"
    "结论：可以用且已在用，无需重填；若本意是接火山则形态不成立（火山为 UUID 形）。全文不存明文，仅 key_mask + sha256。\n"
    "- 4.0 只读取证（asar_extracted，未启动 4.0）：index-CeKYUKZs.js「服务与模型配置/配置会自动保存」+ 6 张 config-card "
    "（文案生成与改写/标题话题生成/音频服务配置/视频服务配置/数字人视频服务/视频剪辑配置）；"
    "三段网格 config-grid--top/--services/--bottom，无可见分组标题、无本地/云端一级分组、无 tab/h3/fieldset；"
    "区分下沉到卡内 radio（系统自带/阿里云、本地V1/V2/MiniMax、免训练/训练、CPU/GPU）；默认 wordService:0 本地优先；"
    "index-D6FiXhm3.js /chat/aliyun/ + qwen-plus + /text/bailian_app/。\n"
    "- 设计：因每张卡本就含本地/云二选一，硬拆卡不严谨 → 四级层次：①版本方向（云端版/本地版两列只读对照，"
    "取 editions 真值：算力/改写模型/支持终端/单条成本 + 底部发行态/链路/恒本地说明）②服务分组（4.0 三段网格显式化，"
    "小标题 文案与标题服务/音视频服务/本地渲染与剪辑）③六卡逐字不动 ④卡内本地/云选择。"
    "唯一改动 ModelsPage.vue；onMounted 两次只读 GET；零写请求、零新增控件、零后端/契约/DB 改动；"
    "edition 为空如实回落 profile.default=local 显示「默认（本地优先）」，不冒充云端版。\n"
    "- 验证：ModelsPage 6 主题+375 移动端 7 视口 13/13 PASS（页头原文/三段标题/六卡/方向层真值/"
    "源码级零删改 6/6 卡去缩进逐字一致 + save()/toggleVideo() 一致 + 控件 16=16/零溢出零重叠/pageerror=0/"
    "桌面双列移动端单列）；首版 --ink3 在深空蓝偏暗，改 --tx2/--tx 后 6 主题对比度 label≥6.07、值≥13.47（AA 4.5）；"
    "npm run build 通过、新入口 index-BBysQcMq.js 已同步 web_dist；三门禁 PASS（HARD 0/WARN 4）、"
    "全站 83 项 PASS 75 FAIL 0 100%、health 200、classic 200（51 路由）。\n"
    "- 落盘：ADR-0074 + README 索引 + 本日志；备份 `工程底座/模型配置页分层设计备份_20261201_094345/`（3 文件）；"
    "证据 `工程底座/验证证据_ADR0074/`（key_verify_report.json / models_probe_report.json / 修后 6 主题+375+768 截图 / 前后同视口对比图）；"
    "脚本 `_adr0074_{key_verify,models_probe,shot768,compare}.py`。\n"
    "- 边界：方向层只读不切版本（AIV_MODEL_EDITION 打包期注入，不做 tab）；前端 Ctrl+R 生效、后端无需重启；"
    "llm-status 的 edition 字段仍需重双击启动系统.bat（ADR-0072 遗留），页面已如实回落；卡内 select 属 4.0 radio 的既有偏差，本轮不回退。\n"
)

append_if_absent(README, "ADR-0074 Key 甄别与模型配置页分层设计", readme_block)
append_if_absent(LOG, "## ADR-0074 · Key 甄别与模型配置页分层设计", log_block)

# MEMORY.md: append one compact line into section 8, but keep <= 3000 chars.
t = MEM.read_text(encoding="utf-8")
marker = "ADR-0074"
if marker in t:
    print("SKIP MEMORY (already present)")
else:
    line = ("- **ADR-0074**：`sk-2315…4e20` 实测=阿里百炼（非火山，sha256 同当前生效凭证，真发 qwen-plus 通），"
            "可用且已在用无需重填；模型配置页四级层次（版本方向只读对照→三段分组→六卡逐字不动→卡内本地/云），"
            "取 editions 真值零新增控件零后端改动，6主题+375 13/13、源码零删改、三门禁+83项全绿。前端 Ctrl+R。\n")
    # append at end of section 8, then trim redundant explanatory text if over limit
    out = t.rstrip("\n") + "\n" + line
    if len(out) > 3000:
        # drop the least-critical "待拍板" tail wording, keep red lines
        drop = ("；\n  架构 A（数字人按秒）¥17~61/条否，B ¥0.11~0.24/条可行。")
        out2 = out.replace(drop, "。")
        if len(out2) <= 3000:
            out = out2
    MEM.write_text(out, encoding="utf-8")
    print("MEMORY chars", len(out), "within3000", len(out) <= 3000)
