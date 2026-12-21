"""移动端成片库：链接/关键词 → N 条口播草稿（云端百炼 qwen-plus）。

与 ``adapters/cloud/rewrite.py`` 同一家 OpenAI 兼容端点（``engines.llm``），
复用同一套 Key 解析（内置代付 / BYOK / keyring），不新增平台中转、不伪造产物。
失败显式抛错，由路由转 400/503，绝不静默造数据。
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List

MAX_COUNT = 20


class DraftError(RuntimeError):
    """草稿生成失败（Key 缺失 / 引擎不可用 / 解析为空），调用方转 4xx/5xx。"""


def _llm_text(system: str, user: str, *, temperature: float = 0.8,
              max_tokens: int = 1500, timeout: int = 300) -> str:
    """解析云端 Key 并调用百炼兼容 chat/completions，返回纯文本。

    测试可 monkeypatch 本函数注入固定文本，避免真实网络。
    """
    from adapters.cloud import _dashscope as ds
    from adapters.local import engines
    key = ds.api_key({})
    if not key:
        err = DraftError("未配置云端百炼 Key，无法生成草稿；请在模型配置页填写")
        err.code = "no_key"  # 调用方据此走「明确标注的示意草稿」，与桌面端口径一致
        raise err
    cfg = ds.cloud_llm_config(key)
    r = engines.llm(system=system, user=user, base_url=cfg["base_url"],
                    api_key=cfg["api_key"], model=cfg["model"],
                    temperature=temperature, max_tokens=max_tokens, timeout=timeout)
    return str(r.get("text") or "")


_DRAFT_SYSTEM = (
    "你是爆款短视频口播文案专家，擅长把一个主题或素材拆解成多条可直接拍摄的口播稿。"
    "要求：每条都是独立成片，开头 3 秒有钩子，口语化、有信息密度、适合 30-60 秒口播。"
    "输出必须是 JSON 数组，每个元素含 title（标题，≤20 字）和 script（口播文案全文）。"
    "只输出 JSON，不要任何解释或 markdown 代码块标记。"
)


def _user_prompt(source: str, count: int) -> str:
    return (
        f"主题/素材：\n{source}\n\n"
        f"请围绕上述主题/素材，生成 {count} 条不同角度的口播文案。"
        "严格输出 JSON 数组：[{\"title\":\"...\",\"script\":\"...\"}, ...]"
    )


def _clean(s: str) -> str:
    return (s or "").strip().strip("`").strip()


def _parse_drafts(raw: str) -> List[Dict[str, str]]:
    """从 LLM 输出解析 [{title, script}]；失败回退正则，再失败回退空列表。"""
    text = _clean(raw)
    if not text:
        return []
    # 1) 去掉 ```json ... ``` 包裹
    m = re.search(r"```(?:json)?\s*([\s\S]*?)```", text)
    if m:
        text = _clean(m.group(1))
    # 2) 尝试整段 JSON 数组
    for candidate in (text, "[" + text + "]" if not text.startswith("[") else text):
        try:
            data = json.loads(candidate)
            if isinstance(data, list):
                out = []
                for it in data:
                    if not isinstance(it, dict):
                        continue
                    title = _clean(str(it.get("title") or ""))
                    script = _clean(str(it.get("script") or it.get("text") or ""))
                    if title and script:
                        out.append({"title": title, "script": script})
                if out:
                    return out
        except Exception:
            pass
    # 3) 回退：抽取所有 {"title":...,"script":...} 对象块
    blocks = re.findall(r"\{[^{}]*\"title\"[^{}]*\}", text)
    out = []
    for b in blocks:
        try:
            d = json.loads(b)
            title = _clean(str(d.get("title") or ""))
            script = _clean(str(d.get("script") or d.get("text") or ""))
            if title and script:
                out.append({"title": title, "script": script})
        except Exception:
            continue
    # 无任何 JSON 结构 → 不伪造草稿，返回空，由调用方报 DraftError。
    return out


def placeholder_drafts(source: str, count: int = 5) -> List[Dict[str, str]]:
    """无云端 Key 时的示意草稿：标题带「示意」前缀，内容只做结构占位，不伪造模型输出。"""
    n = max(1, min(int(count), MAX_COUNT))
    src = (source or "").strip()
    short = src[:12] + ("…" if len(src) > 12 else "")
    return [{
        "title": f"【示意】{short} · 角度{i + 1}",
        "script": (f"（示意文案，非模型生成）围绕「{src}」的第 {i + 1} 条口播："
                   "开头三秒钩子 + 三点信息 + 结尾行动号召。配置云端模型后可重新生成。"),
    } for i in range(n)]


def generate_drafts(source: str, count: int = 5) -> List[Dict[str, str]]:
    """输入链接文本/关键词，返回 [{title, script}, ...]。

    - count 限幅 [1, 20]；
    - source 为空抛 DraftError；
    - LLM 无有效输出抛 DraftError（不静默造数据）。
    """
    n = max(1, min(int(count), MAX_COUNT))
    src = (source or "").strip()
    if not src:
        raise DraftError("请输入链接内容或关键词")
    try:
        raw = _llm_text(_DRAFT_SYSTEM, _user_prompt(src, n),
                        max_tokens=400 * n + 200, timeout=300)
    except DraftError:
        raise
    except Exception as e:
        raise DraftError(f"云端草稿生成失败：{str(e)[:300]}") from e
    drafts = _parse_drafts(raw)
    if not drafts:
        raise DraftError("模型未返回有效草稿，请重试")
    return drafts[:n]
