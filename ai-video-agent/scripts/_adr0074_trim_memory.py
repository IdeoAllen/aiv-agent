# -*- coding: utf-8 -*-
"""Trim MEMORY.md below 3000 chars via exact byte-level replacements (CJK safe)."""
from __future__ import annotations
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
p = ROOT / ".workbuddy" / "memory" / "MEMORY.md"
b = p.read_bytes()

PAIRS = [
    # 1. 自创偏差条：合并为一行
    (b"- \xe8\x87\xaa\xe5\x88\x9b\xe5\x81\x8f\xe5\xb7\xae", None),  # placeholder, replaced below
]

# use str-based replacements with count check
t = p.read_text(encoding="utf-8")


def rep(old, new):
    global t
    assert t.count(old) == 1, "count=%d for %r" % (t.count(old), old[:30])
    t = t.replace(old, new, 1)


# 1) 第三节 TTS 条压缩
rep(
    "- TTS（ADR-0064/0069）：auto=edge-tts 在线多音色优先、断网回落 SAPI，非声音克隆；语速/\n"
    "  音量/停顿/逐句真生效；试听独立 `<audio>`、结果条仅 `f.audioUrl`；剪辑/封面随包预览、\n"
    "  模板参数覆盖全局 style。",
    "- TTS（ADR-0064/0069）：edge-tts 在线多音色优先、断网回落 SAPI，非克隆；语速/音量/\n"
    "  停顿/逐句真生效；试听独立 `<audio>`、结果条仅 `f.audioUrl`；剪辑/封面随包预览+模板\n"
    "  参数覆盖 style。",
)

# 2) 第四节压缩
rep(
    "- 重启须按 `main.cjs` 完整 env（`AIV_DATA_DIR`/`AIV_LEGACY_DIR`/`PYTHONPATH`/\n"
    "  cwd=`PKG/server`），漏配 classic 503；精确停 8765 单 PID + 清 ELECTRON_RUN_AS_NODE=1。\n"
    "  `runBoot()` 命中 health 复用旧服务。**5.7 electron 绝不能碰**；后端只 `server/app/` 一份；\n"
    "  「全绿」≠ 4.0 底层 1:1。",
    "- 重启须按 `main.cjs` 完整 env（`AIV_DATA_DIR`/`AIV_LEGACY_DIR`/`PYTHONPATH`/\n"
    "  cwd=`PKG/server`），漏配 classic 503；停 8765 单 PID + 清 ELECTRON_RUN_AS_NODE=1。\n"
    "  `runBoot()` 命中 health 复用旧服务。**5.7 electron 绝不能碰**；后端只 `server/app/` 一份。",
)

# 3) 第六节底栏条压缩
rep(
    "- **底栏** StepStatusBar 挂 WorkbenchLayout 壳层 static/flex:none，禁回 .canvas/sticky；\n"
    "  56px+nowrap+next-btn 固定 152（窄 136）。**交互**靠遮罩防重复、不靠长期 disabled，\n"
    "  waitDone 只读真实 percent；.auto 复用 btn primary auto。",
    "- **底栏** StepStatusBar 挂 WorkbenchLayout 壳层 static/flex:none，禁回 .canvas/sticky；\n"
    "  56px+nowrap+next-btn 固定 152（窄 136）。**交互**靠遮罩防重复，waitDone 只读真实 percent。",
)

# 4) 第八节 ADR-0074 大条压缩（保留全部真值与数字）
rep(
    "- **ADR-0074**：`sk-2315…4e20` 实测=阿里百炼（非火山；sha256 同当前生效凭证、真发\n"
    "  qwen-plus 通、试探火山 401），**可用且已在用无需重填**。火山 Key=UUID 形、飞书 `cli_`\n"
    "  走 tenant token、豆包网页版无公开 API 均不可用；`sk-`+32hex 才是百炼，只存掩码+sha256。\n"
    "  模型配置页四级层次：版本方向只读对照（editions 真值）→三段分组（4.0 config-grid\n"
    "  显式化）→六卡逐字不动→卡内本地/云选择；零新增控件、零后端改动，源码级零删改\n"
    "  （6/6 卡去缩进逐字一致+两函数一致+控件 16=16），6 主题+375 13/13、三门禁+83 项全绿。\n"
    "  前端 Ctrl+R。",
    "- **ADR-0074**：`sk-2315…4e20` 实测=阿里百炼（非火山；sha256 同当前生效凭证、真发\n"
    "  qwen-plus 通、试探火山 401），**可用且已在用无需重填**。火山 Key=UUID 形、飞书 `cli_`\n"
    "  与豆包网页版均不可用；只存掩码+sha256。模型配置页四级层次：版本方向只读对照\n"
    "  （editions 真值）→三段分组（4.0 config-grid 显式化）→六卡逐字不动→卡内本地/云选择；\n"
    "  零新增控件、零后端改动，源码级零删改（6/6 卡逐字一致+控件 16=16），6 主题+375\n"
    "  13/13、三门禁+83 项全绿。前端 Ctrl+R。",
)

# 5) 第八节 ADR-0072 条压缩
rep(
    "- `AIV_MODEL_EDITION=cloud|local` 两发行态共用一份代码：云端版收敛**阿里百炼一家**\n"
    "  （4.0 /chat/aliyun/+qwen-plus 原文），本地版零 Key 本地大模型。capability.json 增\n"
    "  editions + model_edition() 三态开关，默认零回归；界面/8-stage/契约/DB 零改动，\n"
    "  火山不删仅兜底（ADR-0072）。",
    "- `AIV_MODEL_EDITION=cloud|local` 两发行态共用一份代码：云端版收敛**阿里百炼一家**\n"
    "  （4.0 /chat/aliyun/+qwen-plus 原文），本地版零 Key 本地大模型。capability.json 增\n"
    "  editions + model_edition() 三态开关，默认零回归；界面/契约/DB 零改动，火山仅兜底。",
)

p.write_bytes(t.encode("utf-8"))
print("MEMORY chars", len(t), "| within3000", len(t) <= 3000)
