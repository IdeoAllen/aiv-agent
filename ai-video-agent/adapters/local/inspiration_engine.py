"""双闭环 P1 · 爆款拆解规则引擎（本地零依赖 / 零网络 / ADR-0030）。

设计依据：docs/双闭环缺口专项设计_20261127.md 第五节（5.1~5.3）。

合规红线（成哥 2026-11-28 拍板「本地零网络拆解」）：
  - 不抓取平台、不绕过反爬、不发起任何对外请求（本模块不 import 任何网络库）；
  - 链接仅登记到 source_url，绝不解析；
  - inspirations.raw_excerpt 只存「引擎生成的结构化大纲」，不存第三方全文；
  - 只处理用户自己粘贴的分享文本 / 大纲 / 自有音视频 ASR 文本。

输出字段与 0006_closed_loop.sql 的 inspirations 列一一对应，全部可空、容错。
解析失败抛 ValueError，由路由转 400，不静默造数据。
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

ENGINE_NAME = "local_llm"
INPUT_KINDS = ("share_text", "outline", "local_media")
MAX_RAW_CHARS = 20000       # 输入上限，防止超长文本拖慢纯规则处理
EXCERPT_CHARS = 300         # 大纲摘录上限；绝不回存原文全文
SPEECH_CPS = 4.5            # 中文口播经验语速（字/秒），仅用于估算

_HOOK_RULES = (
    ("提问", re.compile(r"[?？]|怎么|为什么|是不是|有没有|如何|凭什么|知道吗")),
    ("反常识", re.compile(r"其实|并不是|恰恰相反|你以为|错了|真相|别再|千万别|不是.{0,8}而是")),
    ("数字", re.compile(r"\d+\s*[个条招步天年%倍块元万]|第[一二三四五六七八九十]")),
    ("冲突", re.compile(r"但是|然而|结果|居然|竟然|反而|翻脸|撕|怼|吵")),
    ("痛点", re.compile(r"亏|赔|踩坑|难|累|焦虑|没钱|没流量|不赚钱|被割|投诉|白干")),
)
_EMOTION_RULES = (
    ("激昂", re.compile(r"必须|一定|立刻|马上|爆发|冲|干|拿下|翻倍|震撼|炸裂|恐怖")),
    ("高兴", re.compile(r"开心|太好了|恭喜|赚了|爽|惊喜|利好")),
    ("伤心", re.compile(r"可惜|遗憾|难过|失去|亏了|撑不住")),
    ("生气", re.compile(r"气人|坑|骗|离谱|过分|恶心|割韭菜")),
    ("平静", re.compile(r"其实|简单|慢慢|建议|可以|分享|首先|接下来")),
)
# 前端 EMOTIONS 枚举：['中性','正常','高兴','平静','伤心','生气']。
# 「激昂」是 IndexTTS2 自然语言情绪，离线 SAPI 下如实映射为「高兴」。
_EMOTION_TO_TTS = {
    "激昂": "高兴", "高兴": "高兴", "平静": "平静",
    "伤心": "伤心", "生气": "生气", None: "中性",
}
_KEYWORDS = (
    "流量", "转化", "变现", "获客", "老板", "门店", "创业", "成本", "利润",
    "客户", "团队", "AI", "效率", "直播", "短视频", "口播", "私域", "复购",
    "选题", "文案", "钩子", "人设", "剪辑", "数字人", "音色", "对标", "爆款",
)
_SENT_SPLIT = re.compile(r"[。！？!?；;\n]+")
_VIDEO_TYPE = (
    (re.compile(r"知识|方法|教程|干货|步骤|原理|科普"), "知识分享", "专业顾问"),
    (re.compile(r"剧情|故事|段子|反转"), "剧情口播", "亲切邻家"),
)


def _first_match(rules, text: str) -> Optional[str]:
    for label, rx in rules:
        if rx.search(text):
            return label
    return None


def _guess_platform(source_url: str, source_platform: str) -> str:
    if source_platform:
        return source_platform[:40]
    u = source_url.lower()
    if "douyin" in u or "iesdouyin" in u:
        return "douyin"
    if "weixin" in u or "shipinhao" in u or "finder" in u:
        return "shipinhao"
    return "manual"


def analyze(raw_text: str, *, input_kind: str = "share_text",
            source_url: str = "", source_platform: str = "") -> Dict[str, Any]:
    """把用户提供的文本拆成 inspirations 结构化字段。

    纯规则、零网络、零外部依赖。source_url 只做字符串登记，不请求、不解析。
    suggestions.source_text 仅回传前端作为可编辑建议值，不写入 inspirations 表。
    """
    text = (raw_text or "").strip()
    if not text:
        raise ValueError("拆解输入为空：请粘贴对标内容要点或自己整理的大纲")
    if input_kind not in INPUT_KINDS:
        raise ValueError("unknown input_kind: " + str(input_kind))
    text = text[:MAX_RAW_CHARS]

    sents = [s.strip() for s in _SENT_SPLIT.split(text) if s.strip()]
    if not sents:
        sents = [text]
    n = len(sents)
    head_n = 1 if n <= 2 else 2
    tail_n = 1 if n >= 3 else 0

    segments: List[Dict[str, Any]] = []
    for i, s in enumerate(sents):
        if i < head_n:
            role = "钩子"
        elif tail_n and i >= n - tail_n:
            role = "结尾"
        else:
            role = "主体"
        segments.append({"role": role, "index": i + 1, "gist": s[:40]})

    hook_text = sents[0][:60]
    hook_type = _first_match(_HOOK_RULES, hook_text)
    emotion = _first_match(_EMOTION_RULES, text)

    keywords = [k for k in _KEYWORDS if k in text][:8]
    if not keywords:
        keywords = [s[:12] for s in sents[:3]]

    chars = len(re.sub(r"\s+", "", text))
    duration_sec = round(chars / SPEECH_CPS, 1)
    pacing = {
        "chars": chars,
        "sentences": n,
        "avg_sentence_chars": round(chars / max(1, n), 1),
        "est_speech_rate_cps": SPEECH_CPS,
        "subtitle_density": "按句切分，一句一条字幕",
    }
    highlight = {
        "cta": sents[-1][:60] if n >= 2 else None,
        "keyword_hits": len(keywords),
        "segment_count": n,
    }
    outline = "\n".join(
        f"{seg['index']}. [{seg['role']}] {seg['gist']}" for seg in segments
    )[:EXCERPT_CHARS]
    template = (f"hook-{hook_type or '通用'}_emo-{emotion or '中性'}"
                f"_len-{int(duration_sec)}s")

    video_type, persona = "老板口播", "老板人设"
    for rx, vt, ps in _VIDEO_TYPE:
        if rx.search(text):
            video_type, persona = vt, ps
            break

    return {
        "hook_type": hook_type,
        "hook_text": hook_text,
        "structure_json": segments,
        "pacing_json": pacing,
        "emotion": emotion,
        "keywords_json": keywords,
        "duration_sec": duration_sec,
        "highlight_json": highlight,
        "reusable_template": template,
        "engine": ENGINE_NAME,
        "input_kind": input_kind,
        "source_url": (source_url or "").strip()[:500],
        "source_platform": _guess_platform(source_url, source_platform),
        "raw_excerpt": outline,          # 结构化大纲，不是原文全文
        "suggestions": {
            "source_text": text,          # 仅回传前端，不落 inspirations
            "video_type": video_type,
            "persona": persona,
            "tts_emotion": _EMOTION_TO_TTS.get(emotion, "中性"),
        },
    }
