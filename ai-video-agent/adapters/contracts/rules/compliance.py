"""4.0 合规规则的本地等价（ADR-0014 · 零模型、零云、不静默改文案）。

反编译事实：4.0 改写后有独立「AI法务审核中 / 内容未通过安全审核」环节，
但**安装包内没有违禁词库文件**——真正的词库在其百炼云应用里。因此可复用
的不是词库，而是规则口径（4.0 `app3.app.config` prompt1 原文）：

- 「严格遵守抖音违禁词库V2026.5等平台政策，避免绝对化表述和违禁词」
- 「保持内容正向健康，避免虚假或误导信息，并注意敏感信息的筛选和防范」
- 「不得凭空生成案例、数据或任何虚假内容」

本模块用公开可枚举的绝对化用语 + 高风险表述做**规则级**扫描，结果与
`rules_version` 一起写入产物 payload，供前端/审计查看；不删改文案，
避免「悄悄改了用户内容」这类不可观测行为。
"""
from __future__ import annotations

from typing import Dict, List

RULES_VERSION = "m40-2026.5-local"

# 广告法 / 抖音常见绝对化用语（4.0 prompt1「避免绝对化表述」的可枚举部分）
ABSOLUTE_TERMS = (
    "最好", "最佳", "最强", "最便宜", "最低价", "最先进", "第一品牌",
    "全国第一", "世界第一", "唯一", "独家", "绝无仅有", "100%", "百分之百",
    "绝对", "顶级", "极品", "国家级", "包治", "根治", "永久", "万能",
)
# 高风险承诺 / 误导性表述（4.0「避免虚假或误导信息」）
SENSITIVE_TERMS = (
    "稳赚", "保证收益", "零风险", "包过", "必涨", "稳赢", "躺赚",
    "无效退款", "药到病除", "立即见效", "一夜暴富",
)


def scan(text: str) -> Dict[str, object]:
    """返回可观测的合规扫描结果，不修改输入。"""
    t = text or ""
    hits_abs: List[str] = [w for w in ABSOLUTE_TERMS if w in t]
    hits_sen: List[str] = [w for w in SENSITIVE_TERMS if w in t]
    hits = hits_abs + hits_sen
    return {
        "passed": not hits,
        "absolute_terms": hits_abs,
        "sensitive_terms": hits_sen,
        "hits": hits,
        "rules_version": RULES_VERSION,
        "source": "compat/prompt1 合规口径（本地规则级等价）",
    }
