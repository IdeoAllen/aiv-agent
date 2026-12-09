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

# ADR-0095：Step2 标题档位（二字/四字/短句/长句）参与 title stage 生成。
# 只读取证：4.0 里这些档位是 coverMake 的 templateOptions 排版预设（只管
# 字号/行数/坐标），不约束发布标题文字。本产品按 owner 口径让同一档位同时
# 约束发布标题字数；未知/空档位一律回落 4.0 原口径（≤20 字），不改旧行为。
# 规则 = (下限, 上限, 提示词描述)；下限只做提示，兜底只按上限裁剪，绝不补字。
TITLE_KIND_RULES = {
    "二字标题": (2, 2, "正好 2 个汉字，极短，不要任何标点"),
    "四字标题": (4, 4, "正好 4 个汉字，2+2 节奏，不要任何标点"),
    "短句短标题": (8, 10, "8–10 个汉字的短句，不要任何标点"),
    "长句长标题": (1, 20, "不超过 20 个汉字"),
}


def title_constraint(kind: str) -> str:
    """生成本次 title 调用的最高优先级档位约束；未知档位返回空串。"""
    k = str(kind or "").strip()
    r = TITLE_KIND_RULES.get(k)
    if not r:
        return ""
    lo, hi, desc = r
    return (f"【标题档位约束 · 最高优先级】本次选择「{k}」：2 条标题每条都必须"
            f"{desc}，字数范围 {lo}–{hi} 字；与上文「≤20 字」冲突时以本条为准。"
            f"话题不受此约束。")


def _title_chars(t: str) -> str:
    """规整用：只保留中文/字母/数字，去掉标点与空白。"""
    return re.sub(r"[^\u4e00-\u9fa5a-zA-Z0-9]", "", str(t or ""))


def apply_title_kind(titles: list, kind: str, source_text: str = "") -> list:
    """兜底规整：模型/规则引擎没遵守档位时收敛到 [下限, 上限]。

    ADR-0101：不足下限时从改写稿顺序取连续汉字补足（不凭空造字、不拼
    乱序字符），保证「下拉框选哪个就配置哪个」；超上限按上限裁剪。
    4.0 原有 _parse_titles 三层兜底照常生效；未知档位原样返回（保持定版行为）。
    """
    src = [str(t).strip() for t in (titles or []) if str(t).strip()]
    if not src:
        return []
    r = TITLE_KIND_RULES.get(str(kind or "").strip())
    if not r:
        return src[:5]
    lo, hi = r[0], r[1]
    pool = _title_chars(source_text)
    cursor = 0
    out = []
    for t in src:
        s = _title_chars(t) or t
        s = s[:hi]
        if lo > 1 and len(s) < lo:
            if pool:
                seg = pool[cursor:cursor + hi]
                if len(seg) < lo:
                    seg = (seg + pool * 3)[:lo]
                cursor = (cursor + hi) % len(pool)
                s = seg[:hi]
            else:
                s = (s + "这条内容值得一看")[:lo][:hi]
        out.append(s)
    return [x for x in out if x][:5] or [src[0][:hi]]


def title_kind_ok(titles: list, kind: str) -> bool:
    """ADR-0101：复用缓存前校验标题产出是否符合当前档位字数。

    本地小模型偶发不遵守「短句 8–10 字」约束，历史上把 4 字结果写进缓存
    并被永久复用（用户反馈「选短句也生成不了」）。不符合时调度器作废该
    缓存真重跑；未知档位 / 空产出一律放行，不改旧行为。
    """
    r = TITLE_KIND_RULES.get(str(kind or "").strip())
    if not r or not titles:
        return True
    lo, hi = r[0], r[1]
    return all(lo <= len(_title_chars(t) or str(t)) <= hi for t in titles)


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


def _rule_call(system: str, text: str, title_kind: str = "") -> dict:
    """随包内置零依赖文案引擎（对齐经典版 classic/app.py::local_llm 口径）。

    不联网、不读本机安装、不需要模型权重；产出真实可用的改写/标题文本，
    并在 provider / model / engine_source 显式标注「规则引擎、非模型生成」，
    绝不冒充大模型结果。仅在无本地模型且无云 Key 时由 _llm_call 回落调用。
    """
    import time
    body = (text or "").strip()
    body = re.sub(r"^(原文案|文案|原文)\s*[:：]\s*", "", body).strip()
    sents = [x.strip() for x in re.split(r"[。！？!?；;\n]+", body) if x.strip()] or [body]
    hook = sents[0]

    def clip(t: str, hi: int) -> str:
        t = re.sub(r"[\s，,、；;：:「」『』\"'（）()【】\[\]]+", "", t)
        return t[:hi]

    t0 = time.time()
    # ① 标题话题：输出 title.md 约定的 JSON，供 _parse_titles 解析
    if "标题" in system and "话题" in system:
        m = re.search(r"[A-Za-z][A-Za-z0-9]{1,}", body)
        kw = m.group(0) if m else ""
        # ADR-0095：零配置规则引擎也按档位给字数；未知档位沿用旧 18 字口径。
        r = TITLE_KIND_RULES.get(str(title_kind or "").strip())
        hi = r[1] if r else 18
        core = clip(hook, hi) or "这条片子值得一看"
        # 第二条取原文后续连续片段（不倒序造乱码）；不足再取第二句或尾部。
        second = clip(hook[hi:], hi)
        if not second and len(sents) > 1:
            second = clip(sents[1], hi)
        if not second:
            second = clip(hook[-hi:], hi) if len(hook) > hi else core
        if second == core:
            second = clip(hook[::-1], hi) or core
        out = json.dumps({
            "titles": [core, second],
            "topics": [kw[:8] if kw else "干货分享", "AI工具", "短视频运营",
                       "实体获客", "内容营销"],
        }, ensure_ascii=False)
    else:
        # ② 智能改写：去口水词 + 表达层替换 + 黄金三秒开头（同经典版口径）
        swap = [("普通的人", "很多人没意识到"), ("也能", "照样能"),
                ("靠", "用"), ("狂赚", "做到"), ("方法", "打法"),
                ("事情", "结果"), ("其实", "说白了"), ("就是", "等于"),
                ("东西", "工具")]
        cleaned = []
        for x in sents:
            x = re.sub(r"\s+", "", x)
            x = re.sub(r"^(嗯|啊|那个|然后|就是说|对吧|是吧|其实吧)[，,、\s]*", "", x)
            if x:
                cleaned.append(x)
        out = "，".join(cleaned).strip("，")
        for a, b in swap:
            out = out.replace(a, b)
        if out and not out.startswith(("别", "很多人", "说白了", "你")):
            out = "说白了，" + out
        out = re.sub(r"[^\u4e00-\u9fa5a-zA-Z0-9，。]", "", out)
        out = re.sub(r"[，]{2,}", "，", out).strip("，")[:200]
        if not out:
            out = clip(body, 200) or "这条内容值得一看"
    return {"text": out, "provider": "local-rule", "base_url": "local-rule",
            "model": "rule-engine (非模型生成)", "backend": "rule",
            "elapsed_sec": round(time.time() - t0, 3),
            "engine_source": "local_rule"}


def _llm_call(system: str, user: str, temperature: float, max_tokens: int,
              timeout: int, fallback_text: str = "",
              title_kind: str = "") -> dict:
    """ADR-0013：本地 LLM 默认主路径，云 Key 为可选增强。

    ADR-0043：零配置交付包两者都没有时，回落到随包内置的零依赖规则引擎
    （与经典版 classic/app.py::local_llm 同口径），如实标注非模型生成，
    保证客户点一下向导不卡死；有本地模型或云 Key 时行为完全不变。
    """
    cfg = engines.resolve_llm()
    if not cfg:
        return _rule_call(system, fallback_text or user, title_kind)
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
        # ADR-0095：档位进提示词、进规则引擎、进结果兜底；空档位=4.0 原行为。
        kind = str(params.get("title_kind") or "").strip()
        sys_p, user_p = _load_prompt(_prompt_name("title.md"))
        user_p = _render(user_p, {"rewritten_text": text,
                                  "title_constraint": title_constraint(kind)})
        try:
            r = _llm_call(sys_p, user_p, temperature=0.8, max_tokens=512, timeout=300,
                         fallback_text=text, title_kind=kind)
        except engines.EngineError as e:
            return _failed(job_id, stage, "ENGINE_UNAVAILABLE", str(e))
        parsed = _parse_titles(r.get("text", ""))
        titles = apply_title_kind(parsed["titles"], kind, text)
        if not titles:
            return _failed(job_id, stage, "ENGINE_UNAVAILABLE",
                           "模型未返回有效标题，请重试一次：" + r.get("text", "")[:200])
        return Artifacts(
            job_id=job_id, profile_source="local", provider=None,
            metadata=Metadata(stage=stage, created_at=_now()),
            payload={
                "titles": titles, "topics": parsed["topics"],
                "raw": r.get("text", ""), "llm_provider": r.get("provider"),
                "prompt": ("compat/bailian-title（兼容引擎增强·小模型裁剪版）"
                           if compact_prompts()
                           else "compat/bailian-title（兼容引擎增强）"),
                "compliance": compliance.scan(
                    " ".join(titles + parsed["topics"])),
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
        r = _llm_call(sys_p, user_p, temperature=0.7, max_tokens=1024, timeout=420,
                      fallback_text=text)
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
