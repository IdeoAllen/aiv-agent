"""云改写 / 标题话题 · 阿里百炼 qwen-plus（ADR-0079 真实现）。

4.0 原文 ``index-D6FiXhm3.js::bailianModelChat``：
``POST /chat/aliyun/`` body ``{api_key, model: model||"qwen-plus", messages:[...]}``
本产品按既有 BYOK 风格走同一家 OpenAI 兼容端点
``compatible-mode/v1/chat/completions``（``engines.llm()`` / llm_worker）。

提示词、清洗、标题解析、合规扫描**全部复用** ``adapters/local/rewrite.py``
的 4.0 照搬实现，仅把算力来源换成云，不改任何提示词与输出协议。
云侧失败明确报错，不静默伪装成功；产物如实标 engine_source=cloud。
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from . import _dashscope as ds
from ..contracts.model import Artifacts, Error, Metadata
from ..contracts.rules import compliance
from ..local import engines
from ..local import rewrite as local_rw


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _failed(job_id: str, stage: str, code: str, message: str) -> Artifacts:
    return Artifacts(
        job_id=job_id, profile_source="cloud", provider="dashscope",
        metadata=Metadata(stage=stage, created_at=_now()),
        error=Error(code=code, retryable=False, message=message[:800]))


def _cloud_call(system: str, user: str, temperature: float,
                max_tokens: int, timeout: int, key: str) -> dict:
    cfg = ds.cloud_llm_config(key)
    r = engines.llm(system=system, user=user, base_url=cfg["base_url"],
                    api_key=cfg["api_key"], model=cfg["model"],
                    temperature=temperature, max_tokens=max_tokens,
                    timeout=timeout)
    r["provider"] = "dashscope"
    r["engine_source"] = "cloud"
    r["model"] = cfg["model"]
    return r


def _meta(r: dict) -> dict:
    return {
        "llm_provider": "dashscope",
        "engine": f"dashscope.aliyuncs.com/{r.get('model')}",
        "engine_source": "cloud", "network": True,
        "cloud_model": r.get("model"),
        "elapsed_sec": r.get("elapsed_sec"), "real": True,
    }


def run(ctx: dict) -> Artifacts:
    job_id = ctx.get("job_id", "")
    stage = ctx.get("stage") or ctx.get("adapter") or "rewrite"
    params = ctx.get("params") or {}
    key = ds.api_key(ctx)
    if not key:
        return _failed(job_id, stage, "CLOUD_KEY_MISSING",
                       "云端版未配置百炼 Key（内置代付与 BYOK 均为空），请在模型配置页填写")

    if stage == "title":
        text = str(params.get("rewritten_text") or params.get("source_text") or "").strip()
        if not text:
            return _failed(job_id, stage, "INPUT_MISSING",
                           "生成标题需要文案内容：请先在第①步提取/输入文案并改写")
        # ADR-0095：云端算力与本地共用同一套档位约束/规整，不改输出协议。
        kind = str(params.get("title_kind") or "").strip()
        sys_p, user_p = local_rw._load_prompt("title.md")
        user_p = local_rw._render(user_p, {"rewritten_text": text,
                                           "title_constraint": local_rw.title_constraint(kind)})
        try:
            r = _cloud_call(sys_p, user_p, 0.8, 512, 300, key)
        except Exception as e:
            return _failed(job_id, stage, "ENGINE_UNAVAILABLE",
                           f"云 LLM 调用失败：{str(e)[:500]}")
        parsed = local_rw._parse_titles(r.get("text", ""))
        titles = local_rw.apply_title_kind(parsed["titles"], kind, text)
        if not titles:
            return _failed(job_id, stage, "ENGINE_UNAVAILABLE",
                           "模型未返回有效标题，请重试一次：" + r.get("text", "")[:200])
        payload = {"titles": titles, "topics": parsed["topics"],
                   "raw": r.get("text", ""),
                   "prompt": "compat/bailian-title（云端算力）",
                   "compliance": compliance.scan(
                       " ".join(titles + parsed["topics"]))}
        payload.update(_meta(r))
        return Artifacts(job_id=job_id, profile_source="cloud",
                         provider="dashscope",
                         metadata=Metadata(stage=stage, created_at=_now()),
                         payload=payload)

    text = local_rw._pick_rewrite_text(ctx)
    if not text:
        return _failed(job_id, stage, "INPUT_MISSING",
                       "改写需要原始文案：请先提取文案或直接粘贴口播文本")
    sys_p, user_p = local_rw._load_prompt("rewrite.md")
    custom = local_rw._custom_system(params)
    if not custom:
        prompt_tag = "compat/prompt1（云端算力）"
    else:
        sys_p, prompt_tag = custom, "compat/custom（云端算力）"
    user_p = local_rw._render(user_p, {"persona": local_rw._persona(params),
                                       "content": text})
    try:
        r = _cloud_call(sys_p, user_p, 0.7, 1024, 420, key)
    except Exception as e:
        return _failed(job_id, stage, "ENGINE_UNAVAILABLE",
                       f"云 LLM 调用失败：{str(e)[:500]}")
    final = (local_rw._clean_custom(r.get("text", "")) if custom
             else local_rw._clean_rewrite(r.get("text", "")))
    if not final:
        return _failed(job_id, stage, "ENGINE_UNAVAILABLE",
                       "模型未返回有效改写文案，请重试一次：" + r.get("text", "")[:200])

    out = ctx.get("artifacts_dir")
    if out:
        Path(out).mkdir(parents=True, exist_ok=True)
        (Path(out) / "rewrite.txt").write_text(final, encoding="utf-8")
    payload = {"rewritten_text": final, "chars": len(final),
               "input_chars": len(text), "prompt": prompt_tag,
               "rewrite_mode": "custom" if custom else "smart",
               "compliance": compliance.scan(final)}
    payload.update(_meta(r))
    return Artifacts(job_id=job_id, profile_source="cloud",
                     provider="dashscope",
                     metadata=Metadata(stage=stage, created_at=_now()),
                     payload=payload)
