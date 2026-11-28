"""4.0 原路径标题话题 skill 契约 · 技术复刻（ADR-0037）。

    POST /title/       u.project.generateTitle   → {title, topics}
    POST /title/v2/    u.project.generateTitleV2 → {title, topics}

4.0 titleTopic 页 generateTitle({source, activateCode, text}) 调用
project.generateTitle → /title/；响应经 getTitleResponseData 归一化后取
l.title（单标题字符串）与 l.topics（normalizeTopics().slice(0,5)）。

本底座复用 adapters/local/rewrite.py 的 stage="title" 真实 LLM 链路
（prompts/title.md 对齐 4.0 app2.utils.bailian 默认提示词 System 段），
输出按 4.0 归一化结构返回；无文案 / 无 Key 如实报错，不造假标题。

必要差异（如实标注）：4.0 走百炼云应用（titleAliAI / titleAliAk，运行态实测
缺配置返回 500），本底座走 OpenAI 兼容直连 —— 与 ADR-0011「保留 OpenAI
兼容直连、不硬绑百炼应用协议」同一工程判断：提示词逐字对齐、链路真实。
v2 在 4.0 为同链路升级路径，本底座无独立 v2 应用，语义等价同链路。
"""
from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Body

router = APIRouter(tags=["m40-title"])


def _title_topics(text: str) -> Dict[str, Any]:
    """走真实 LLM 生成标题话题，返回 4.0 归一化所需的 {title, topics}。"""
    from adapters.local import rewrite as rw
    if not text.strip():
        return {"ok": False, "message": "请先输入文案内容"}
    try:
        art = rw.run({"job_id": "", "stage": "title",
                      "params": {"rewritten_text": text, "source_text": text}})
    except Exception as e:
        return {"ok": False, "message": f"生成标题失败（{type(e).__name__}）"}
    if art.error:
        return {"ok": False,
                "message": art.error.message or "生成标题失败，请稍后重试"}
    p = art.payload or {}
    titles = p.get("titles") or []
    topics = p.get("topics") or []
    title = str(titles[0]).strip() if titles else ""
    if not title:
        return {"ok": False, "message": "模型未返回有效标题，请重试一次"}
    return {"ok": True, "title": title, "topics": list(topics)[:5]}


def _resp(r: Dict[str, Any]) -> Dict[str, Any]:
    if r.get("ok"):
        return {"code": 0, "message": "success",
                "data": {"title": r["title"], "topics": r["topics"]}}
    # isSuccessResponse 只认 code==0 / success / status；code=1 即失败
    return {"code": 1, "message": r["message"], "data": None}


@router.post("/title/")
def generate_title(body: Dict[str, Any] = Body(default={})):
    """对标 4.0 POST /title/（generateTitle）。"""
    return _resp(_title_topics(str(body.get("text") or "").strip()))


@router.post("/title/v2/")
def generate_title_v2(body: Dict[str, Any] = Body(default={})):
    """对标 4.0 POST /title/v2/（generateTitleV2）：同链路升级路径。"""
    return _resp(_title_topics(str(body.get("text") or "").strip()))
