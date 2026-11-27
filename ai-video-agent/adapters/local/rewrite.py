"""文案改写/标题话题 · 真实实现（ADR-0008/0011/0013 · 照搬 4.0 提示词）。

引擎（ADR-0013 本地优先）：
- 本机 LLM：Ollama /api/chat（默认主路径，零按量费、不依赖 Key）。
- 云 LLM：百炼 dashscope / 火山 ark，OpenAI 兼容直连 —— 可选增强。
- 四级解析 resolve_llm()：本地 → 内置 Key → 用户 BYOK → 明确报错。
- 每次产物带 engine_source（local / cloud），不静默降级、不伪成功。
提示词（ADR-0014 全量照搬 4.0）：
- rewrite.md：对齐 4.0 `app3.app.config` / `/config/prompt/` 的 prompt1
  （智能改写主提示词，btnType=intelligentRewriting）。
- title.md：对齐 4.0 `app2.utils.bailian` 的标题话题提示词 System 段，
  User 段仅做输出协议适配（4.0 空格分隔 → 本产品 JSON 契约）。
- custom 模式：照搬 4.0 `btnType=custom` —— 用户自定义提示词替代默认
  prompt1，人设信息（prompt2）照常注入，不做 prompt1 的严格清洗。

统一签名 run(ctx) -> Artifacts：provider None；usage_units 0。
stage=rewrite → payload.rewritten_text（单段纯净文案）；stage=title → titles/topics。
"""
from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from . import engines
from ..contracts.model import Artifacts, Error, Files, Metadata
from ..contracts.rules import compliance

PROMPTS_DIR = Path(__file__).resolve().parents[1] / "contracts" / "prompts"


def compact_prompts(cfg: Optional[dict] = None) -> bool:
    """是否启用小模型裁剪版提示词（默认 False，定版 prompt1 行为不变）。

    AIV_LLM_COMPACT=1 显式开启；或本地后端为 gguf（随包 0.6B/1.7B）自动开启。
    云增强（AIV_LLM_PREFER=cloud）一律用完整版，避免能力与提示词错配。
    """
    v = os.environ.get("AIV_LLM_COMPACT", "").strip().lower()
    if v in ("1", "true", "yes", "on"):
        return True
    if v in ("0", "false", "no", "off"):
        return False
    if os.environ.get("AIV_LLM_PREFER", "local").strip().lower() == "cloud":
        return False
    cfg = cfg if cfg is not None else engines.resolve_llm()
    return bool(cfg and cfg.get("backend") == "gguf")


def _prompt_name(base: str, cfg: Optional[dict] = None) -> str:
    return base.replace(".md", ".compact.md") if compact_prompts(cfg) else base


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _out_dir(ctx: dict) -> Path:
    d = ctx.get("artifacts_dir")
    if d:
        p = Path(d)
        p.mkdir(parents=True, exist_ok=True)
        return p
    return Path(tempfile.mkdtemp(prefix="aiv-rw-"))


def _failed(job_id: str, stage: str, code: str, message: str) -> Artifacts:
    return Artifacts(
        job_id=job_id, profile_source="local", provider=None,
        metadata=Metadata(stage=stage, created_at=_now()),
        error=Error(code=code, retryable=False, message=message[:800]))


def _render(template: str, mapping: dict) -> str:
    out = template
    for k, v in mapping.items():
        out = out.replace("{{" + k + "}}", str(v or ""))
    return out


def _load_prompt(name: str):
    """解析 ## System / ## User 分节。

    只忽略文件头部（cur is None）的单 # 说明行；进入分节后一律保留，
    否则 4.0 prompt1 的「# 角色 / # 技能 / # 限制」会被误删。
    """
    src = (PROMPTS_DIR / name).read_text(encoding="utf-8")
    sys_part, user_part = "", ""
    cur, buf = None, []
    for line in src.splitlines():
        if line.strip() == "## System":
            if cur == "user":
                user_part = "\n".join(buf).strip()
            cur, buf = "sys", []
            continue
        if line.strip() == "## User":
            if cur == "sys":
                sys_part = "\n".join(buf).strip()
            cur, buf = "user", []
            continue
        if cur is None and line.startswith("#") and not line.startswith("##"):
            continue
        buf.append(line)
    if cur == "user":
        user_part = "\n".join(buf).strip()
    elif cur == "sys":
        sys_part = "\n".join(buf).strip()
    return sys_part, user_part


def _llm_call(system: str, user: str, temperature: float, max_tokens: int,
              timeout: int) -> dict:
    """ADR-0013：本地 LLM 默认主路径，云 Key 为可选增强；都没有则明确报错。"""
    cfg = engines.resolve_llm()
    if not cfg:
        raise engines.EngineError(
            "改写/标题需要大模型：本机未检测到本地模型服务，且未配置云 Key。"
            "请启动本机 Ollama（或设置 AIV_LOCAL_LLM_URL），"
            "或在「模型配置」填写百炼/火山 API Key")
    if cfg["provider"] == "local":
        r = engines.llm_local(system=system, user=user,
                              temperature=temperature, max_tokens=max_tokens,
                              timeout=timeout, backend=cfg.get("backend"))
    else:
        r = engines.llm(system=system, user=user,
                        base_url=cfg["base_url"], api_key=cfg["api_key"],
                        model=cfg["model"], temperature=temperature,
                        max_tokens=max_tokens, timeout=timeout)
    r["provider"] = cfg["provider"]
    r["engine_source"] = "local" if cfg["provider"] == "local" else "cloud"
    return r


def _pick_rewrite_text(ctx: dict) -> str:
    params = ctx.get("params") or {}
    for key in ("source_text", "text", "rewritten_text"):
        v = params.get(key)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return ""


def _persona(params: dict) -> str:
    p = params.get("persona") or ""
    info = params.get("persona_info") or ""
    if info:
        return str(info)
    return str(p) or "通用短视频博主，口语化、有网感"


def _clean_rewrite(raw: str) -> str:
    """按 4.0 prompt1 限制收敛输出：单段、仅逗号与句号、无围栏/引号/序号。"""
    t = (raw or "").strip()
    t = re.sub(r"^```[a-zA-Z]*\s*", "", t)
    t = re.sub(r"\s*```$", "", t)
    lines = []
    for line in t.splitlines():
        s = line.strip()
        if not s:
            continue
        s = re.sub(r"^\d+\s*[\.、\)）]\s*", "", s)
        s = re.sub(r"^(?:改写(?:后)?(?:的)?文案|输出|结果|正文)\s*[:：]\s*", "", s)
        s = s.strip("'\"“”‘’`")
        if s.startswith("【") or s.startswith("#"):
            continue
        s = re.sub(r"[？?！!；;：:、]", "，", s)
        lines.append(s)
    t = "".join(lines) if lines else t
    t = re.sub(r"[^\u4e00-\u9fa5a-zA-Z0-9，。]", "", t)
    t = re.sub(r"[，]{2,}", "，", t)
    return t.strip(" \n，")


def _clean_custom(raw: str) -> str:
    """4.0 自定义改写模式：只去围栏，保留用户自定义提示词期望的输出形态。

    prompt1 的「单段纯净 / 仅逗号句号」是默认智能改写的限制，自定义模式下
    不应强加，否则用户写的格式要求会被清洗掉。
    """
    t = (raw or "").strip()
    t = re.sub(r"^```[a-zA-Z]*\s*", "", t)
    t = re.sub(r"\s*```$", "", t)
    return t.strip()


def _custom_system(params: dict) -> Optional[str]:
    """4.0 `btnType=custom`：自定义提示词替代默认 prompt1；smart 模式返回 None。"""
    if str(params.get("rewrite_mode") or "smart").lower() != "custom":
        return None
    p = str(params.get("custom_prompt") or "").strip()
    return p or None


def _parse_titles(text: str) -> dict:
    """解析标题话题输出：JSON → 4.0 原始空格格式 → 逐行兜底。"""
    text = text.strip().strip("`")
    m = re.search(r"\{[\s\S]*\}", text)
    if m:
        try:
            d = json.loads(m.group())
            titles = [t.strip() for t in d.get("titles", []) if t.strip()]
            topics = [t.strip().lstrip("#") for t in d.get("topics", []) if t.strip()]
            if titles:
                return {"titles": titles[:5], "topics": topics[:10]}
        except Exception:
            pass
    # 4.0 原始协议：单行「标题 话题1 话题2 … 话题N」（标题内不含空格）
    raw_lines = [l.strip() for l in text.splitlines() if l.strip()]
    if len(raw_lines) == 1 and re.search(r"\s", raw_lines[0]):
        parts = [p for p in re.split(r"\s+", raw_lines[0]) if p]
        if len(parts) >= 2:
            title = parts[0].strip()
            topics = [p.strip().lstrip("#") for p in parts[1:6] if p.strip()]
            if title:
                return {"titles": [title], "topics": topics}
    lines = [l.strip().lstrip("0123456789.、-＃# ") for l in text.splitlines() if l.strip()]
    titles = [l for l in lines if not l.startswith("#")][:5]
    topics = []
    for l in lines:
        for t in re.findall(r"#([^\s#，,。]{1,20})", l):
            if t not in topics:
                topics.append(t)
    if not topics and len(lines) > 2:
        rest = lines[2:]
        for l in rest:
            for t in re.split(r"[\s，,、]+", l):
                t = t.strip().strip("#")
                if t and t not in topics:
                    topics.append(t)
    return {"titles": titles[:5], "topics": topics[:10]}


def run(ctx: dict) -> Artifacts:
    job_id = ctx.get("job_id", "")
    stage = ctx.get("stage") or ctx.get("adapter") or "rewrite"
    params = ctx.get("params") or {}
    out = _out_dir(ctx)

    if stage == "title":
        text = str(params.get("rewritten_text") or params.get("source_text") or "").strip()
        if not text:
            return _failed(job_id, stage, "INPUT_MISSING",
                           "生成标题需要文案内容：请先在第①步提取/输入文案并改写")
        sys_p, user_p = _load_prompt(_prompt_name("title.md"))
        user_p = _render(user_p, {"rewritten_text": text})
        try:
            r = _llm_call(sys_p, user_p, temperature=0.8, max_tokens=512, timeout=300)
        except engines.EngineError as e:
            return _failed(job_id, stage, "ENGINE_UNAVAILABLE", str(e))
        parsed = _parse_titles(r.get("text", ""))
        if not parsed["titles"]:
            return _failed(job_id, stage, "ENGINE_UNAVAILABLE",
                           "模型未返回有效标题，请重试一次：" + r.get("text", "")[:200])
        return Artifacts(
            job_id=job_id, profile_source="local", provider=None,
            metadata=Metadata(stage=stage, created_at=_now()),
            payload={
                "titles": parsed["titles"], "topics": parsed["topics"],
                "raw": r.get("text", ""), "llm_provider": r.get("provider"),
                "prompt": ("compat/bailian-title（兼容引擎增强·小模型裁剪版）"
                           if compact_prompts()
                           else "compat/bailian-title（兼容引擎增强）"),
                "compliance": compliance.scan(
                    " ".join(parsed["titles"] + parsed["topics"])),
                "engine": f"{r.get('base_url', '').split('//')[-1].split('/')[0]}/{r.get('model')}",
                "elapsed_sec": r.get("elapsed_sec"), "real": True,
                "engine_source": r.get("engine_source"),
            })

    # ---- stage = rewrite（对齐 4.0 app3.json · prompt1 智能改写） ----
    text = _pick_rewrite_text(ctx)
    if not text:
        return _failed(job_id, stage, "INPUT_MISSING",
                       "改写需要原始文案：请先提取文案或直接粘贴口播文本")
    sys_p, user_p = _load_prompt(_prompt_name("rewrite.md"))
    # 4.0 custom 模式：用户自定义提示词替代默认 prompt1（人设照常注入）
    custom = _custom_system(params)
    if not custom:
        prompt_tag = ("compat/prompt1（兼容引擎增强·小模型裁剪版）"
                      if compact_prompts() else "compat/prompt1（兼容引擎增强）")
    else:
        sys_p, prompt_tag = custom, "compat/custom（兼容引擎增强）"
    user_p = _render(user_p, {
        "persona": _persona(params),
        "content": text,
    })
    try:
        r = _llm_call(sys_p, user_p, temperature=0.7, max_tokens=1024, timeout=420)
    except engines.EngineError as e:
        return _failed(job_id, stage, "ENGINE_UNAVAILABLE", str(e))

    final = (_clean_custom(r.get("text", "")) if custom
             else _clean_rewrite(r.get("text", "")))
    if not final:
        return _failed(job_id, stage, "ENGINE_UNAVAILABLE",
                       "模型未返回有效改写文案，请重试一次：" + r.get("text", "")[:200])

    txt_path = out / "rewrite.txt"
    txt_path.write_text(final, encoding="utf-8")
    return Artifacts(
        job_id=job_id, profile_source="local", provider=None,
        metadata=Metadata(stage=stage, created_at=_now()),
        payload={
            "rewritten_text": final,
            "chars": len(final), "input_chars": len(text),
            "prompt": prompt_tag,
            "rewrite_mode": "custom" if custom else "smart",
            "compliance": compliance.scan(final),
            "llm_provider": r.get("provider"),
            "engine": f"{r.get('base_url', '').split('//')[-1].split('/')[0]}/{r.get('model')}",
            "elapsed_sec": r.get("elapsed_sec"), "real": True,
            "engine_source": r.get("engine_source"),
        })
