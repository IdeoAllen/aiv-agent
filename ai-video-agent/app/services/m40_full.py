"""4.0 全量 skill 契约补齐 · 真值服务（ADR-0039）。

只读取证 `工程底座/asar_dump/dist/assets/index-D6FiXhm3.js` 的 `u.project`
完整映射表后，把其中**能真实接线、不依赖商业引擎/本机安装、界面零改动**的
原路径契约补齐；所有返回值来自本产品自有真值（配置中心 / 素材库 / jobs /
licenses / 云 LLM），绝不写死「已启动」「100%」或伪造第三方引擎状态。

4.0 里属于「商业引擎算法服务 / Electron JsBridge / 云端激活码 RPC /
MiniMax·ElevenLabs 第三方声音」的 skill 不在本文件造空壳，统一在
`docs/4.0_skill全量对账表_20261128.md` 如实登记为必要差异。
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional

from .. import config
from .. import identity


# ---------------------------------------------------------------- 通用真值

def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(str(config.DB_PATH), timeout=5)
    conn.row_factory = sqlite3.Row
    return conn


def _state() -> Dict[str, Any]:
    from ..routers import media as media_router
    return media_router._load_state()


def _save_state(st: Dict[str, Any]) -> None:
    from ..routers import media as media_router
    media_router._save_state(st)


def version() -> Dict[str, Any]:
    """4.0 GET /version/（getVersion:Ete）：返回本产品真实版本，不冒充 4.0。"""
    cap: Dict[str, Any] = {}
    try:
        p = config.CONTRACTS_DIR / "capabilities.json"
        if p.is_file():
            cap = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        pass
    return {"version": "1.1.0", "schema_version": config.SCHEMA_VERSION,
            "contract_version": cap.get("version", ""),
            "stages": list(config.STAGES),
            "product": "一念口播智能体 · 视频工作台",
            "mode": "zero-config-standalone"}


# ------------------------------------------------- setStoragePath（动词错位）

def set_storage_path(payload: Dict[str, Any]) -> Dict[str, Any]:
    """4.0 POST /config/storage_path/（setStoragePath:Ate）：真写配置中心。

    4.0 该接口改写其安装目录 path.json；本产品是零配置独立包，红线规定
    「不读写包外目录」，故只把用户偏好真实落到 state.config 并由
    GET /config/storage_path/ 读回生效，**不改运行时 DATA_DIR**。
    这条作用范围差异如实写在返回值与 ADR 里，绝不假装改了数据目录。
    """
    key = "m40_storage_path"
    raw = payload.get("storage_dir") or payload.get("path") or payload.get("dir")
    st = _state()
    cfg = st.setdefault("config", {})
    if raw is None or str(raw).strip() == "":
        cfg.pop(key, None)          # 空值=清键，回落自有默认目录
    else:
        cfg[key] = str(raw).strip()
    _save_state(st)
    from . import m40_contract as c
    d = c.storage_path()
    d["user_preference"] = cfg.get(key) or ""
    d["applied_to_runtime"] = False
    d["note"] = "零配置独立包：登记值仅作偏好回显，运行时数据目录固定为包内 data/"
    return d


def storage_path_with_pref() -> Dict[str, Any]:
    """GET /config/storage_path/ 的 4.0 同款读回（含用户偏好，不改运行时）。"""
    from . import m40_contract as c
    d = c.storage_path()
    try:
        d["user_preference"] = str((_state().get("config") or {}).get(
            "m40_storage_path") or "")
    except Exception:
        d["user_preference"] = ""
    d["applied_to_runtime"] = False
    return d


# ------------------------------------------------------ TTS / 音乐 / 模板

def tts_info() -> Dict[str, Any]:
    """4.0 GET /algorithm/tts/info/（getTtsInfo:$te）：自有 TTS 真实能力。"""
    from adapters.local import engines
    out: Dict[str, Any] = {"provider": "builtin", "voices": [], "backends": {}}
    for need in ("sapi", "edge"):
        ok = False
        try:
            engines.detect(need=need)
            ok = True
        except Exception:
            ok = False
        out["backends"][need] = "open" if ok else "close"
    d = config.APP_DIR / "static_media" / "voices"
    if d.is_dir():
        out["voices"] = sorted(
            p.name for p in d.iterdir()
            if p.is_file() and p.suffix.lower() in (".wav", ".mp3", ".m4a"))
    out["available"] = any(v == "open" for v in out["backends"].values()) \
        or bool(out["voices"])
    return out


def background_music() -> Dict[str, Any]:
    """4.0 GET /background_music/（getMusic:sne）：自有 bgm 素材真值。"""
    d = config.APP_DIR / "static_media" / "bgm"
    items: List[Dict[str, Any]] = []
    if d.is_dir():
        for p in sorted(d.iterdir()):
            if p.is_file() and p.suffix.lower() in (".mp3", ".wav", ".m4a", ".aac"):
                items.append({"name": p.stem, "file": p.name,
                              "url": "/media/bgm/" + p.name,
                              "size": p.stat().st_size})
    return {"items": items, "total": len(items)}


def clip_template_list() -> Dict[str, Any]:
    """4.0 GET /video/clip_template/（getTemplate:une）：自有剪辑模板真值。"""
    from . import m40_contract as c
    return c.clip_templates()


def cover_list() -> Dict[str, Any]:
    """4.0 GET /cover/（getCoverAll:tne）：自有封面模板/成图真值。

    ADR-0093：模板部分改由插件契约提供（不再扫描 cover_templates/ 目录，
    避免把历史外部人像样张当成产品模板返回）；covers/ 成图目录保持原样。
    """
    from . import template_plugins
    out: List[Dict[str, Any]] = []
    for c in template_plugins.contract()["cover"]:
        out.append({"name": c["name"], "file": c["file"],
                    "type": "template", "url": c["url"]})
    d = config.APP_DIR / "static_media" / "covers"
    if d.is_dir():
        for p in sorted(d.iterdir()):
            if p.is_file() and p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"):
                out.append({"name": p.stem, "file": p.name,
                            "type": "cover", "url": f"/media/covers/{p.name}"})
    return {"items": out, "total": len(out)}


# --------------------------------------------------------------- 文件服务

_FILE_ROOTS = {
    "uploads": lambda: identity.uploads_dir(),
    "static": lambda: identity.static_media_dir(),
    "artifacts": lambda: identity.artifacts_dir(),
}


def list_files(root_key: str, rel: str = "") -> Dict[str, Any]:
    """4.0 GET /files/list/（listFilesInFolder:Bne）：列举自有目录真值。

    路径白名单 + relative_to 校验，拒绝 `..` 与包外路径（零配置红线）。
    """
    if root_key not in _FILE_ROOTS:
        return {"items": [], "total": 0,
                "error": f"未知目录 {root_key}，可用：{','.join(_FILE_ROOTS)}"}
    base = _FILE_ROOTS[root_key]().resolve()
    target = (base / rel).resolve()
    if base != target and base not in target.parents:
        return {"items": [], "total": 0, "error": "路径越界"}
    items: List[Dict[str, Any]] = []
    if target.is_dir():
        for p in sorted(target.iterdir()):
            items.append({"name": p.name, "dir": p.is_dir(),
                          "size": p.stat().st_size if p.is_file() else 0,
                          "rel": p.relative_to(base).as_posix()})
    return {"items": items, "total": len(items), "root": root_key,
            "path": target.relative_to(base).as_posix() if target != base else "."}


def srt_rows(payload: Dict[str, Any]) -> Dict[str, Any]:
    """4.0 POST /srt/（getSrt:ane）：返回自有真实字幕行，不伪造识别结果。

    4.0 是 MiniMax 字幕文件兜底；本产品读随包/产物里真实存在的 .srt，
    没有就如实返回空行 + 明确原因（绝不造假字幕）。
    """
    candidates: List[Path] = []
    raw = str(payload.get("audio_file") or payload.get("srt") or "").strip()
    if raw:
        p = Path(raw)
        if p.is_absolute() or ".." in Path(raw).parts:
            return {"rows": [], "source": "rejected",
                    "error": "只接受包内相对路径或留空"}
        for base in (identity.artifacts_dir(), identity.static_media_dir()):
            q = (base / p).resolve()
            if q.is_file():
                candidates.append(q)
    if not candidates:
        d = config.APP_DIR / "static_media" / "subtitles"
        if d.is_dir():
            candidates = sorted(q for q in d.iterdir()
                                if q.is_file() and q.suffix.lower() == ".srt")
    if not candidates:
        return {"rows": [], "source": "none", "error": "暂无真实字幕产物"}
    try:
        text = candidates[0].read_text(encoding="utf-8", errors="replace")
    except Exception as e:
        return {"rows": [], "source": "error", "error": type(e).__name__}
    rows: List[Dict[str, Any]] = []
    for block in text.replace("\r\n", "\n").split("\n\n"):
        lines = [x.strip() for x in block.split("\n") if x.strip()]
        if len(lines) >= 3 and "-->" in lines[1]:
            rows.append({"index": lines[0], "time": lines[1],
                         "text": " ".join(lines[2:])})
        elif len(lines) >= 2 and "-->" in lines[0]:
            rows.append({"index": str(len(rows) + 1), "time": lines[0],
                         "text": " ".join(lines[1:])})
    return {"rows": rows, "total": len(rows), "source": candidates[0].name}


# ------------------------------------------------------------- 取消 / 授权

def cancel_stage(stage: str) -> Dict[str, Any]:
    """4.0 POST /audio/cancel/、/video/meta_human_video/cancel/：真实置位 jobs。"""
    if stage not in ("tts", "avatar", "editor"):
        return {"cancelled": 0, "error": f"不支持的 stage：{stage}"}
    conn = _conn()
    try:
        rows = conn.execute(
            "SELECT id FROM jobs WHERE stage=? AND state IN ('queued','generating')",
            (stage,)).fetchall()
        for r in rows:
            conn.execute("UPDATE jobs SET cancel_requested=1 WHERE id=?", (r["id"],))
        conn.commit()
        return {"cancelled": len(rows), "stage": stage}
    except Exception as e:
        return {"cancelled": 0, "error": type(e).__name__}
    finally:
        conn.close()


def activation_info() -> Dict[str, Any]:
    """4.0 GET /activation/info/（getActivationInfo:Dte）：本地离线授权真值。

    4.0 走云端激活码 RPC；本产品全程离线授权（licenses 表），如实标注
    mode=offline，不联网、不伪造云端激活状态。
    """
    out: Dict[str, Any] = {"mode": "offline", "activated": False}
    conn = _conn()
    try:
        row = conn.execute(
            "SELECT license_id, role, tier, expire_at, status FROM licenses "
            "WHERE status='active' ORDER BY activated_at DESC LIMIT 1").fetchone()
        if row:
            out.update({"activated": True, "license_id": row["license_id"],
                        "role": row["role"], "tier": row["tier"],
                        "expire_at": row["expire_at"]})
    except Exception as e:
        out["error"] = type(e).__name__
    finally:
        conn.close()
    return out


def algorithm_control(action: str) -> Dict[str, Any]:
    """4.0 POST /algorithm/start/、/algorithm/stop/（start:Mne / stop:$ne）。

    4.0 启停的是其商业算法服务进程；本产品零配置独立包把 TTS/剪辑/封面
    全部内置为随包调用，没有独立常驻服务可启停 —— 如实返回 builtin 与
    真实探测状态，绝不伪造 open/close 切换。
    """
    from . import m40_contract as c
    return {"mode": "builtin", "action": action, "changed": False,
            "status": c.algorithm_status(),
            "note": "零配置独立包：音频/视频能力随包内置，无需也不提供外部算法服务启停"}


# ---------------------------------------------- 百炼模型直连（真 LLM skill）

def bailian_model_chat(payload: Dict[str, Any]) -> Dict[str, Any]:
    """4.0 POST /chat/aliyun/（bailianModelChat:Gne）：百炼模型直连。

    4.0 前端参数 {api_key, model?:'qwen-plus', prompt} → HTTP body
      {api_key, model, messages:[{role:'user', content:<prompt>}]}
    这与本底座 ADR-0011 的 OpenAI 兼容直连完全同构，走真实 LLM，
    无 Key / 空 prompt 如实报错，绝不返回规则拼接的假文案。
    """
    from adapters.local import engines
    msgs = payload.get("messages") or []
    system, user = "", ""
    if isinstance(msgs, list):
        for m in msgs:
            if not isinstance(m, dict):
                continue
            role = str(m.get("role") or "")
            content = str(m.get("content") or "")
            if role == "system":
                system = content
            elif role == "user":
                user = content
    # 4.0 Gne 的入参形态同时兼容（prompt 字段）
    user = user or str(payload.get("prompt") or payload.get("text") or "").strip()
    if not user:
        return {"ok": False, "message": "请求内容不能为空"}
    key = str(payload.get("api_key") or "").strip()
    model = str(payload.get("model") or "").strip()
    if key:
        base = engines.LLM_PROVIDERS["dashscope"]["base"]
        api_key = key
        model = model or "qwen-plus"
    else:
        cfg = engines.resolve_llm()
        if not cfg:
            return {"ok": False,
                    "message": "需要大模型：未配置云 Key，请先在「模型配置」填写"}
        base, api_key = cfg["base_url"], cfg["api_key"]
        model = model or cfg["model"]
    try:
        r = engines.llm(system=system or "你是一位专业的中文文案助手。",
                        user=user, base_url=base, api_key=api_key, model=model,
                        temperature=0.7, max_tokens=1024, timeout=300)
        text = str(r.get("text") or "").strip()
        if not text:
            return {"ok": False, "message": "模型未返回有效内容"}
        return {"ok": True, "text": text, "model": model}
    except Exception as e:
        return {"ok": False, "message": f"模型调用失败（{type(e).__name__}）"}
