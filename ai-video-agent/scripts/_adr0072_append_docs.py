# -*- coding: utf-8 -*-
"""Byte-level append README index + daily log (avoid CJK corruption)."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

README_LINE = (
    "\n- [ADR-0072 双版本模型配置定案](ADR-0072-双版本模型配置定案.md) — "
    "成哥授权拍板：云端版收敛阿里百炼一家（4.0 原文 /chat/aliyun/ + /text/bailian_app/ + qwen-plus 硬依据）、"
    "本地版零 Key 本地大模型；capability.json 新增 editions 两版 + AIV_MODEL_EDITION 版本开关（默认零回归）、"
    "界面/8-stage/契约/调度器/DB 全零改动，火山不删仅作兜底；"
    "三态真值 24/24、运行态 capability 即时可读两版、三门禁 PASS、全站 83 项 FAIL 0；"
    "单测 1 项 FAIL 经 A/B 实测为既有基线（规则引擎兜底），非本次引入\n"
).encode("utf-8")

LOG = (
    "\n## ADR-0072 双版本模型配置定案（成哥授权拍板「尽量用一家」）\n"
    "- 结论：模型配置分云端版/本地版两发行态，共用一份代码库，打包注入 "
    "`AIV_MODEL_EDITION=cloud|local` 选择；**云端版收敛阿里百炼 dashscope 一家**。\n"
    "- 一家依据（4.0 只读取证）：`asar_extracted/dist/assets/index-D6FiXhm3.js` 原文 "
    "`/chat/aliyun/` + `/text/bailian_app/` + `model||\"qwen-plus\"`；ModelsPage 主云商下拉亦为「阿里云」。"
    "故收敛一家 = 回归 4.0，非自创。火山方舟不删除（11-28 已拍板），仅云端版降为可选兜底。\n"
    "- 落地（纯 additive，界面零改动）：capability.json 增 editions（cloud/local 两版定义、成本、边界）；"
    "config.py 增 MODEL_EDITION（默认空）；engines.py 增 model_edition() 且 llm_byok/resolve_llm 三态收敛；"
    "models.py llm-status 只读暴露 edition/editions。profile.default=local、providers.default、"
    "adapters、8-stage、preflight、capabilities.json 判定真值全部逐字未动 → 默认零回归。\n"
    "- 验证：_adr0072_verify.py 24/24（三态 + builtin 注入 + 无密钥/无绝对路径 + 契约未动）；"
    "运行态 /api/models/capability 即时读到两版（cloud ¥0.11~0.24 / local ¥0）；"
    "三门禁 PASS（HARD 0 / WARN 4）；全站 83 项 PASS 75 FAIL 0 100%；classic 51 路由、原库 50 项目。\n"
    "- A/B 实测：LLM 单测 10 项中 1 项 FAIL 在备份原版同样 rc=1（规则引擎 fallback_text 兜底），"
    "判定既有基线、非本次引入；脚本 try/finally 已还原并 md5 校验；"
    "源码/发行包 engines.py 差 1 空行经比对备份基线本就存在。\n"
    "- 如实边界：四个 cloud 适配器仍 NOT_IMPLEMENTED（接线属后续）；本地版 .gguf 权重/llama_cpp 未随包，"
    "无权重时如实回落 local_rule 不造假；editor/cover/publisher 恒本地（cloud:false）；"
    "厂商代付需限额防刷。后端 Python 改动需重双击启动系统.bat 才让 llm-status edition 生效。\n"
    "- 落盘：ADR-0072 + README 索引 + 本日志；备份 `工程底座/双版本模型配置备份_20261201_081408/`（10 文件）；"
    "证据 `工程底座/验证证据_ADR0072/`（verify_report.json + ab_result.txt）。\n"
).encode("utf-8")

readme = ROOT / "ai-video-agent" / "docs" / "DECISIONS" / "README.md"
b = readme.read_bytes()
if b"ADR-0072" not in b:
    readme.write_bytes(b.rstrip() + b"\n" + README_LINE)
    print("OK README append")

log = ROOT / ".workbuddy" / "memory" / "2026-12-01.md"
b = log.read_bytes()
if b"ADR-0072" not in b:
    log.write_bytes(b.rstrip() + b"\n" + LOG)
    print("OK daily log append")

# MEMORY.md: replace the ADR-0071 tail lines with a compact merged line to stay <3000
mem = ROOT / ".workbuddy" / "memory" / "MEMORY.md"
t = mem.read_text(encoding="utf-8")
old = "- ADR-0071 双版本算力方向（两版=同一代码库两发行态，未改代码）。"
if "ADR-0072" not in t:
    if old in t:
        t = t.replace(old, old + "\n- ADR-0072 双版本模型配置定案：云端版收敛阿里百炼一家（4.0 /chat/aliyun/+qwen-plus 依据）、本地版零 Key；capability.json 增 editions + AIV_MODEL_EDITION 开关（默认零回归），界面/契约/调度器零改动，火山不删仅兜底；三态 24/24、三门禁 PASS、83 项 FAIL 0。")
    else:
        t = t.rstrip() + "\n- ADR-0072 双版本模型配置定案：云端版收敛阿里百炼一家（4.0 /chat/aliyun/+qwen-plus 依据）、本地版零 Key；capability.json 增 editions + AIV_MODEL_EDITION 开关（默认零回归），界面/契约/调度器零改动，火山不删仅兜底；三态 24/24、三门禁 PASS、83 项 FAIL 0。\n"
    mem.write_text(t, encoding="utf-8")
    print("OK MEMORY.md append")

print("DONE")
