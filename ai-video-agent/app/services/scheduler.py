"""线性流水线调度器（ADR-0002 回归 1.0 设计）。

核心规则：
- 全局单 worker 串行（threading.Lock），SQLite 落盘队列。
- 每 project 按 STAGES 八步顺序执行；从第一个未 succeeded 的 stage 续起。
- stage 级 input_hash 缓存：hash(上游产物文件哈希 + params + impl + profile
  + provider + impl_version)；命中且 succeeded 的历史 job 直接复用产物。
- 失败且 retryable → 自动重试 1 次（attempt=1）；再失败置 failed 并停住后续。
- 取消：cancel_requested 在 stage 边界检查；中断不自动重放（CANCELLED）。
- 六态：not_started/waiting_input/queued/generating/succeeded/failed；
  派生态 upstream_dirty=1（UI 黄标）、mode=example（离线回放）。

可注入点：emit / executor / sleep / machine —— 单测不起 FastAPI、不跑真推理。
"""
from __future__ import annotations

import hashlib
import importlib
import json
import os
import shutil
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .. import config
from .. import identity
from . import previews
from .events import progress_event
from .resolver import preflight, probe_machine, resolve_stage
from adapters.contracts.model import STAGE_ADAPTER, REAL_LOCAL_ADAPTERS


# ADR-0055：进程级「当前有效链」代次表。
# routers/jobs.py 的 _worker_lock 只串行化了 run_project() 建链，真正的
# _run_chain() 在派生线程里跑，旧链不会因新链入队而停止；两条链会并发
# 写同一 project 的 jobs，旧链把已 SUPERSEDED 的 job 复活、新链按 stage
# 全表去重时又只认领到一条 → 残留「永远 queued / 一直进行中」。
# 用代次 token 让被取代的链在 stage 边界立即退出，且每条链只认领自己
# 插入的 job_id。
_CHAIN_LOCK = threading.Lock()
_ACTIVE_CHAIN: Dict[str, str] = {}          # project_id -> run token


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _tts_route(params: Optional[Dict[str, Any]] = None) -> dict:
    """配音通道路由：按所选音色的渠道定 provider，再回落历史判定。

    口径（2026-12-17 拍板）：合成通道全云，**百炼为主、MiniMax 为可选第二家**；
    **用户选了哪个音色就用哪个渠道**，渠道不可用时显式报错（见
    ``_voice_channel_error``），绝不悄悄换成别家音色。

    ① 渠道是百炼（``sys:dashscope:*`` 系统音色，或上传/复刻音色按默认渠道
       落到百炼）且百炼 Key 就绪 → dashscope。
    ② 渠道是 MiniMax：声音库里的 MiniMax 音色要求「配置页显式选了 MiniMax +
       有 Key」；上传/复刻音色只可能因为「百炼没配」才落到 MiniMax（见
       ``_clone_channel``），此时按凭证直接走 MiniMax，别把老客户机打断。
    ③ 都不满足 → 空字典，交给既有默认（preflight 引导配置 Key / 离线示例）。
    """
    voice_id = (params or {}).get("voice_id")
    # 未选音色（voice_id 为空）不按「复刻音色」处理，交回历史默认链路：
    # 本地版默认 SAPI，云端版由 edition 强制云，不会被内置复刻凭证误拉上云。
    if not str(voice_id or "").strip():
        return {}
    provider, _voice, _model = _voice_channel(voice_id)
    if provider == "dashscope":
        if _cloud_key_ready("dashscope"):
            return {"manual_override": "cloud", "provider": "dashscope"}
        # 本地算力版内置凭证只够「声音复刻」：只有复刻/上传音色才走云，
        # 声音库系统音色（sys:*）仍按未配 Key 处理，不借内置 Key 合成。
        if not str(voice_id or "").strip().startswith("sys:") and _builtin_clone_ready():
            return {"manual_override": "cloud", "provider": "dashscope"}
        return {}
    if provider == "minimax":
        is_system = str(voice_id or "").strip().startswith("sys:")
        if is_system and not _minimax_ready():
            return {}
        return {"manual_override": "cloud", "provider": "minimax"}
    return {}


def _minimax_selected() -> bool:
    """配置页是否显式把「声音复刻」渠道选成了 MiniMax（只看服务槽）。

    ``.env`` 的 AIV_MINIMAX_KEY 只是凭证，不代表选了这家渠道——百炼为主，
    MiniMax 是可选的第二家，不能被服务器凭证悄悄变成默认。
    """
    try:
        from license import keyring
        return str(keyring.get_service(keyring.SVC_CLONE_TTS)
                   .get("provider") or "").lower() == "minimax"
    except Exception:
        return False


def _minimax_ready() -> bool:
    """MiniMax 渠道可用 = 配置页显式选了 MiniMax + 有可用 Key。

    余额欠费本地无从得知，只能用凭证判断；但「有凭证」不等于「选了这家」，
    所以必须同时满足服务槽显式选择，否则一家欠费账会把所有音色都拖下水。
    """
    return _minimax_selected() and _cloud_key_ready("minimax")


def _cloud_key_ready(provider: str) -> bool:
    """该云渠道是否已配 Key；口径与 ``app.routers.media.cloud_key_ready`` 同一份。"""
    try:
        from ..routers.media import cloud_key_ready
        return bool(cloud_key_ready(provider))
    except Exception:
        return False


def _clone_channel() -> str:
    """上传/复刻音色该走哪家：**默认百炼**，配置页显式选 MiniMax 才切过去。

    这类音色本身没有渠道属性，只能按配置/凭证走，判定顺序：
    ① 配置页显式选 MiniMax 且有 Key → MiniMax（客户主动选择，尊重它）；
    ② 百炼 Key 就绪 → 百炼（默认渠道，`.env` 里有 MiniMax Key 也不改变这点）；
    ③ 百炼没配、只有 MiniMax 凭证 → MiniMax（不让存量老客户机断掉）；
    ④ 都没有 → 空串，交回历史链路（preflight 引导配置 Key）。
    """
    if _minimax_selected() and _cloud_key_ready("minimax"):
        return "minimax"
    if _cloud_key_ready("dashscope"):
        return "dashscope"
    if _cloud_key_ready("minimax"):
        return "minimax"
    # 本地算力版：内置凭证只解锁声音复刻，没有通用百炼 Key 时仅复刻音色可用它。
    if _builtin_clone_ready():
        return "dashscope"
    return ""


def _builtin_clone_ready() -> bool:
    """包内是否内置了「只用于声音复刻」的百炼凭证（本地算力版）。"""
    try:
        from license import builtin_voice
        return builtin_voice.available("dashscope")
    except Exception:
        return False


def _voice_channel(voice_id: Any) -> tuple:
    """音色 → (渠道, 该渠道的音色标识, 该音色的模型)。

    - 声音库条目（``sys:``）：按内置声音库常量给出渠道与音色名/模型；
    - 上传 / 复刻音色（``voice:`` 等，含未选音色）：本身没有渠道，跟随
      配置页的复刻渠道（默认百炼），音色标识留空表示「走声音复刻」；
    - 都没有可用渠道时返回 ("", "", "")，交回历史链路。
    只查代码里的内置声音库常量，不读 state 文件，避免 tts 阶段多一次磁盘 IO。
    """
    vid = str(voice_id or "").strip()
    if not vid.startswith("sys:"):
        if _clone_channel():
            return _clone_channel(), "", ""
        return "", "", ""
    try:
        from ..routers.media import SYSTEM_VOICES
        for v in SYSTEM_VOICES:
            if v["id"] == vid:
                return (str(v.get("provider") or "minimax"),
                        str(v.get("provider_voice_id") or ""),
                        str(v.get("provider_model") or ""))
    except Exception:
        pass
    return "", "", ""


def _system_voice_name(voice_id: Any) -> str:
    """声音库音色 id → 展示名（错误提示里用名字，不甩 id 给用户）。"""
    vid = str(voice_id or "").strip()
    try:
        from ..routers.media import SYSTEM_VOICES
        for v in SYSTEM_VOICES:
            if v["id"] == vid:
                return str(v.get("name") or "")
    except Exception:
        pass
    return ""


def _voice_channel_error(voice_id: Any) -> Optional[Dict[str, str]]:
    """所选音色所属渠道不可用 → 可操作的失败信息（在真正调用云端之前拦下）。

    只有在「该渠道确实用不了、而另一家云端可以用来替代」时才判失败：
    两边都没配 Key 属于「还没配置」，交给既有 preflight（KEY_CONFIGURED）
    与离线回落，避免把本地零配置装机一刀切打挂。
    """
    provider, _v, _m = _voice_channel(voice_id)
    if provider != "minimax" or _minimax_ready():
        return None
    if not _cloud_key_ready("dashscope"):
        return None
    name = _system_voice_name(voice_id) or str(voice_id or "")
    return {
        "code": "VOICE_CHANNEL_UNAVAILABLE",
        "message": (f"所选音色「{name}」属于 MiniMax 渠道，当前该渠道不可用；"
                    "请到第 3 步改用百炼音色，或到配置页把声音复刻渠道选为 "
                    "MiniMax 并配置 MiniMax Key"),
    }


def _voice_provider_id(voice_id: Any) -> str:
    """「声音库」条目 → 该渠道的系统音色 id；复刻/上传音色返回空串（继续走复刻）。

    声音库音色不需要参考音频，直接按 provider id 合成；上传音色必须留空，
    否则 cloud/tts.py 会把它当成系统音色名直传，跳过声音复刻。渠道由
    ``_voice_channel`` 给出，两者同源，不会出现「音色名与渠道对不上」。
    """
    return _voice_channel(voice_id)[1]


def _cloud_impl(stage: str) -> str:
    """stage 对应的云适配器模块名（与 adapters.registry.resolve 同一命名约定）。"""
    return f"adapters.cloud.{STAGE_ADAPTER.get(stage) or stage}"


def _avatar_gender_info(avatar_id: Any) -> tuple:
    """形象 id → (名称, 性别)；空 id 取素材库第一个（与出片默认形象同口径）。

    读不到 state 时返回 ("", "unknown")——校验宁可放过，也不能因为读不到
    素材库就把生成卡死。
    """
    try:
        from ..routers.media import avatar_gender_map
        rows = avatar_gender_map()
    except Exception:
        return "", "unknown"
    if not rows:
        return "", "unknown"
    vid = str(avatar_id or "").strip()
    hit = next((a for a in rows if vid and a.get("id") == vid), None)
    if hit is None:
        hit = rows[0]
    return str(hit.get("name") or ""), str(hit.get("gender") or "unknown")


def _avatar_voice_gender_error(project: Dict[str, Any],
                               params: Dict[str, Any]) -> Optional[Dict[str, str]]:
    """形象性别与音色性别冲突 → 生成前明确失败，两边都不替换。

    男脸配女声是实测收到的核心投诉，且「选用」语义要求把选择权交回用户；
    因此只在「形象性别明确 + 音色性别明确 + 两者冲突」时拦下，任一方是
    unknown（老数据 / 上传复刻音色）一律放行，不误伤存量。
    """
    voice_gender = _system_voice_gender(params.get("voice_id"))
    if voice_gender not in ("male", "female"):
        return None
    name, avatar_gender = _avatar_gender_info((project or {}).get("avatar_id"))
    if avatar_gender not in ("male", "female") or avatar_gender == voice_gender:
        return None
    voice_name = (_system_voice_name(params.get("voice_id"))
                  or str(params.get("voice_id") or ""))
    avatar_word = "男性" if avatar_gender == "male" else "女性"
    voice_word = "男声" if voice_gender == "male" else "女声"
    # 与形象同性别的那一侧，就是用户该换过去的目标
    target_word = "男声" if avatar_gender == "male" else "女声"
    other_word = "女性" if avatar_gender == "male" else "男性"
    return {
        "code": "VOICE_AVATAR_GENDER_MISMATCH",
        "message": (f"当前形象「{name}」是{avatar_word}，所选音色「{voice_name}」是{voice_word}；"
                    f"请到第 3 步换成{target_word}，或到形象库换成{other_word}形象"),
    }


# 欠费类错误的统一错误码：两家云厂商的原始错误码/文案各不相同
# （MiniMax status_code=1008 / insufficient balance，百炼 Arrearage），
# 对外统一成一个码，前端可据此展示「余额不足」而不是当成配置错。
_CODE_INSUFFICIENT = "PROVIDER_INSUFFICIENT_BALANCE"


def _is_insufficient_error(err: Any) -> bool:
    """是否「欠费/余额不足」类错误（只做错误码 + 关键字归类）。

    两家都把原始报文塞在 message 里、没有结构化余额字段，所以按关键字判；
    1008 只在带 status 上下文时才算，避免把「音频过小 1008 B」这类误判成欠费。
    """
    if str(getattr(err, "code", "") or "") == _CODE_INSUFFICIENT:
        return True
    text = str(err or "").lower()
    if any(h in text for h in ("insufficient", "arrearage", "余额不足", "欠费")):
        return True
    return "1008" in text and "status" in text


def _system_voice_gender(voice_id: Any) -> str:
    """声音库音色 id → gender（male/female）；非系统音色返回空串。"""
    vid = str(voice_id or "").strip()
    try:
        from ..routers.media import SYSTEM_VOICES
        for v in SYSTEM_VOICES:
            if v["id"] == vid:
                return str(v.get("gender") or "")
    except Exception:
        pass
    return ""


def _channel_label(provider: Any) -> str:
    """渠道内部代号 → 用户能看懂的名字（提示文案里用）。"""
    return {"minimax": "MiniMax", "dashscope": "百炼"}.get(
        str(provider or "").strip().lower(), str(provider or ""))


def _failover_target_voice(voice_id: Any) -> str:
    """欠费时换到「另一家可用渠道」的同性别系统音色 id；无可用目标返回空串。

    只对声音库系统音色做替换：上传/复刻音色换渠道要重新复刻样本（再耗一次
    额度、音色也不保证一致），所以保持原失败路径，不擅自替换用户音色。
    """
    vid = str(voice_id or "").strip()
    if not vid.startswith("sys:"):
        return ""
    src = _voice_channel(vid)[0]
    if src == "minimax":
        target = "dashscope"
        usable = _cloud_key_ready("dashscope")
    elif src == "dashscope":
        target = "minimax"
        usable = _minimax_ready()
    else:
        return ""
    if not usable:
        return ""
    try:
        from ..routers.media import SYSTEM_VOICES
    except Exception:
        return ""
    rows = [v for v in SYSTEM_VOICES
            if str(v.get("provider") or "") == target and v.get("id")]
    if not rows:
        return ""
    gender = _system_voice_gender(vid)
    for v in rows:
        if str(v.get("gender") or "") == gender:
            return str(v["id"])
    return str(rows[0]["id"])


def _failover_notice(voice_id: Any, target_voice: Any) -> str:
    """欠费切换的提示文案：先讲清原因（哪家欠费），再说正在换成谁。"""
    src = _channel_label(_voice_channel(voice_id)[0])
    dst = _channel_label(_voice_channel(target_voice)[0])
    name = _system_voice_name(target_voice) or str(target_voice or "")
    return f"{src}账户余额不足（欠费），正在为你切换到{dst}音色「{name}」继续生成"


def _failover_tts_params(params: Dict[str, Any], target_voice: Any) -> Dict[str, Any]:
    """把已装配好的 tts 参数换成目标音色（渠道相关键一并改写或清掉）。"""
    prov, pid, model = _voice_channel(target_voice)
    out = dict(params or {})
    out["voice_id"] = target_voice
    out["tts_voice_id"] = pid
    if prov == "dashscope":
        out["tts_voice_provider"] = "dashscope"
        out["tts_voice_model"] = model
    else:
        # 换成 MiniMax 时不能残留百炼的渠道标记，否则会被判成「系统音色直传」。
        out.pop("tts_voice_provider", None)
        out.pop("tts_voice_model", None)
    return out


def _builtin_tts_ok(stage: str, decision: Dict[str, Any],
                    params: Dict[str, Any]) -> bool:
    """本地算力版内置复刻凭证可满足 tts 预检，但**仅限复刻音色**。

    声音库系统音色（``sys:*``）必须客户自备 Key；这条与
    ``_tts_route`` / ``cloud/tts.py`` 的边界完全一致，三处同口径。
    """
    if stage != "tts" or decision.get("profile") != "cloud" \
            or decision.get("provider") != "dashscope":
        return False
    vid = str((params or {}).get("voice_id") or "").strip()
    if not vid or vid.startswith("sys:"):
        return False
    return _builtin_clone_ready()


def _key_ok_for_stage(stage: str, decision: Dict[str, Any],
                      default_key_ok: bool) -> bool:
    """云唇形必须按各引擎自己的凭证预检，不能被其他厂商 Key 误判通过。"""
    if stage == "avatar" and decision.get("profile") == "cloud" \
            and decision.get("provider") == "omnihuman":
        try:
            from adapters.cloud import omnihuman
            return bool(omnihuman.available()[0])
        except Exception:
            return False
    if stage == "avatar" and decision.get("profile") == "cloud" \
            and decision.get("provider") in ("mediakit", "dashscope"):
        try:
            from license import keyring
            from adapters.local import self_lipsync
            provider = str(decision.get("provider"))
            key = keyring.get_api_key(provider) or ""
            if not self_lipsync.provider(key):
                return False
            return bool(self_lipsync._cloud_candidates(key, primary=provider))
        except Exception:
            return False
    return default_key_ok


def _cache_acceptable(stage: str, params: Dict[str, Any], result_json: str) -> bool:
    """ADR-0101：title 档位切换后，历史缓存若产出不符合当前档位字数，
    不复用（本地小模型偶发只给 4 字，被缓存永久固化，用户看到「选短句
    也生成不了」）。作废后真重跑，新的兜底规整会补齐到档位下限并重新缓存。
    其它 stage 与空档位行为不变。"""
    if stage == "tts":
        # 字幕升级前缓存的 tts 产物没有 srt / subtitle_source（字幕只能退回
        # 无时间轴的原始 ASR），复用会让「字幕错」永久固化。缺这两项的旧缓存
        # 一律作废重跑，重新按 TTS 文案对齐时间轴。
        try:
            cached = json.loads(result_json or "{}")
        except Exception:
            return True
        files = cached.get("files") or {}
        payload = cached.get("payload") or {}
        return bool(str(files.get("srt") or "").strip()) \
            and bool(str(payload.get("subtitle_source") or "").strip())
    if stage != "title":
        return True
    kind = str((params or {}).get("title_kind") or "").strip()
    if not kind:
        return True
    try:
        from adapters.local.rewrite import title_kind_ok
    except Exception:
        return True
    try:
        cached = json.loads(result_json or "{}")
    except Exception:
        return True
    payload = cached.get("payload") or cached
    return title_kind_ok(payload.get("titles") or [], kind)


def _now_us() -> str:
    """job 入队时间用微秒精度：同一秒内连点两次也能让新链稳定排在旧链之后，
    避免 /api/projects 的 stages 摘要（ORDER BY created_at DESC LIMIT 1）
    把「被取代的历史 job」误当成当前状态。"""
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


class AdapterError(RuntimeError):
    """adapter 返回结构化错误 → 交给调度器按六态记录（不静默吞掉）。"""

    def __init__(self, code: str, message: str, retryable: bool = False):
        super().__init__(message)
        self.code = code
        self.retryable = retryable


def _assert_not_degraded(stage: str, out: Dict[str, Any]) -> None:
    """云版（saas）不把「降级假片」当成功交付。

    客户按真唇形付费，云唇形不可用时引擎会回落成「静态底片 + 配音」（嘴不动）
    并标 degraded=true；调度器此前照样记 succeeded 并结算积分，客户花钱买到
    假片。这里显式判失败，让预扣原路退回。本地终身版不受影响：没有云引擎时
    静态底片就是预期产物。
    """
    if stage != "avatar" or not config.is_saas():
        return
    payload = (out or {}).get("payload") or {}
    if not payload.get("degraded") or payload.get("network"):
        return
    reason = str(payload.get("degraded_reason") or "")[:180]
    raise AdapterError(
        "LIPSYNC_UNAVAILABLE",
        f"云真唇形未成功，已停止出片、未扣积分：{reason}", retryable=False)


def _artifact_url(path: Any) -> str:
    """把 ARTIFACTS_DIR 下的绝对产物路径转成 /artifacts/... 静态 URL。

    不在 ARTIFACTS_DIR 下的路径（如离线示意素材）返回空串，不伪造 URL。
    """
    if not path:
        return ""
    try:
        p = Path(path).resolve()
        rel = p.relative_to(identity.artifacts_dir().resolve())
        return "/artifacts/" + rel.as_posix()
    except (ValueError, OSError):
        return ""


def _public_url(path: str) -> str:
    """绝对路径 → 可访问 URL（/artifacts/… 或 /media/…）；不在已知根下返回空串。"""
    if not path:
        return ""
    try:
        p = Path(path).resolve()
    except (OSError, ValueError):
        return ""
    for base, prefix in ((identity.artifacts_dir(), "/artifacts/"),
                         (identity.static_media_dir(), "/media/")):
        try:
            return prefix + p.relative_to(base.resolve()).as_posix()
        except (ValueError, OSError):
            continue
    return ""


def _normalize_out_paths(value: Any) -> Any:
    """D5：任务产物统一只落 URL，不把 Windows 绝对路径写进 jobs.result_json。

    只转换「看起来是绝对路径」的字符串（含盘符 / UNC / 以 / 开头的非 URL），
    已经是 URL 或普通文本原样返回，避免误伤文案内容。
    """
    if isinstance(value, dict):
        return {k: _normalize_out_paths(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_normalize_out_paths(v) for v in value]
    if isinstance(value, str):
        s = value.strip()
        if not s:
            return value
        looks_abs = (len(s) > 2 and s[1] == ":") or s.startswith("\\\\")
        if looks_abs:
            return _public_url(s) or value
        if (s.startswith("/") and not s.startswith("/artifacts/")
                and not s.startswith("/media")):
            return _public_url(s) or value
    return value


def _materialize_placeholder(ctx: Dict[str, Any], files: Dict[str, Any]) -> Dict[str, Any]:
    """D5：把 data/examples 里的示意素材复制进本项目 artifacts/{pid}/{stage}/。

    复制后走既有 /artifacts 链路，产物不再指向 data/examples 的本机绝对路径。
    """
    art = Path(str(ctx.get("artifacts_dir") or ""))
    if not str(art):
        return files
    out: Dict[str, Any] = {}
    try:
        art.mkdir(parents=True, exist_ok=True)
    except OSError:
        return files
    for k, v in (files or {}).items():
        src = Path(str(v))
        if not src.is_file():
            out[k] = v
            continue
        dst = art / src.name
        try:
            if not dst.exists() or dst.stat().st_size != src.stat().st_size:
                shutil.copy2(src, dst)
            out[k] = str(dst)
        except OSError:
            out[k] = v
    return out


def _placeholder_output(ctx: Dict[str, Any], stage: str, files: Dict[str, Any],
                        payload: Dict[str, Any], reason: str) -> Dict[str, Any]:
    """统一的「明确标注的示意产物」出口：素材落地 + URL 同步回 payload。"""
    from .example_runner import DISCLAIMER

    files = _materialize_placeholder(ctx, files)
    urls = {}
    for k, v in files.items():
        u = _artifact_url(v)
        if u:
            urls[k] = u
    payload = {**payload, "placeholder": True, "placeholder_reason": reason, "urls": urls,
               "audio_url": urls.get("wav", ""), "srt_url": urls.get("srt", ""),
               "video_url": urls.get("mp4", ""), "cover_url": urls.get("png", "")}
    return {"files": files,
            "metadata": {"stage": stage, "placeholder": True, "disclaimer": DISCLAIMER},
            "payload": payload}


def _env_fingerprint() -> str:
    """引擎实现指纹：把 AIV_* 运行期变量排序后并入 input_hash。

    本地唇形/增强/后处理的参数全部走环境变量（AIV_LIPSYNC_DETAIL 等），
    它们改变输出但不在 stage params 里；不并入指纹就会出现「调了参数、
    产物一模一样」的假重跑。
    """
    return "|".join(f"{k}={os.environ[k]}" for k in sorted(os.environ)
                    if k.startswith("AIV_"))


def _cover_plugin(title_kind: str):
    """ADR-0093：封面模板插件契约的窄口封装（一次调用取 layout + 纯设计底图）。

    titleKind 未命中 / 契约不可达时返回 (None, "")，cover_worker 回落
    4.0 内置排版表与成片首帧，历史产物逐字不变。
    """
    try:
        from .template_plugins import contract
        c = contract()
        layout = (c.get("layouts") or {}).get(title_kind)
        bg = (c.get("designBgs") or {}).get(title_kind) or ""
        return layout, bg
    except Exception:
        return None, ""


def _meta_dict(p: Dict[str, Any]) -> Dict[str, Any]:
    """projects.meta（JSON 字符串或 dict）→ dict，坏值容错。"""
    meta = p.get("meta")
    if isinstance(meta, dict):
        return meta
    if isinstance(meta, str) and meta.strip():
        try:
            v = json.loads(meta)
            return v if isinstance(v, dict) else {}
        except Exception:
            return {}
    return {}


def _json_list(raw: Any) -> list:
    """DB 里以 JSON 字符串存的列表字段 → list（容错：空/坏数据都不炸）。"""
    if isinstance(raw, list):
        return [str(x) for x in raw if x]
    if isinstance(raw, str) and raw.strip():
        try:
            v = json.loads(raw)
            return [str(t) for t in v if t] if isinstance(v, list) else []
        except Exception:
            return []
    return []


def _titles_list(p: Dict[str, Any]) -> list:
    return _json_list(p.get("titles_json"))


def _topics_list(p: Dict[str, Any]) -> list:
    return _json_list(p.get("topics_json"))


def _avatar_asset(avatar_id: str) -> tuple:
    """ADR-0061：把用户选中的形象解析成 (名称, 本机视频路径)。

    4.0 audio 页选中数字人后直接携带该形象素材做口播合成；此前 scheduler
    只把 avatar_id 原样塞进 params，avatar 适配器的 _default_avatar_video()
    拿不到 avatar_video，永远回落到素材库第一个 mp4，表现为「配置的影像
    没带过来、生成口播视频不是我选的那个」。这里从随包 media_state 反查，
    零新增字段/接口（avatar_video / metahuman_avatar 均为既有入参）。
    """
    vid = str(avatar_id or "").strip()
    if not vid:
        return "", ""
    try:
        import re
        state_file = identity.state_file()
        if not state_file.is_file():
            return "", ""
        data = json.loads(state_file.read_text(encoding="utf-8"))
        item = next((a for a in (data.get("avatars") or [])
                     if str(a.get("id") or "") == vid), None)
        if not item:
            return "", ""
        name = str(item.get("name") or "")
        from adapters.local import video_fx
        url = item.get("video") or item.get("cover") or ""
        path = video_fx.resolve_media(url, data_dir=identity.data_dir()) or ""
        # 视频直接用；**图片形象**也放行 —— avatar 适配器会把它铺成静止视频
        # 再驱唇形（「传图 + mp3」零成本档）。只拦掉不能当画面源的类型。
        if path and not re.search(r"\.(mp4|mov|mkv|avi|png|jpe?g|webp|bmp)$", path, re.I):
            path = ""
        return name, path
    except Exception:
        return "", ""


def default_executor(ctx: Dict[str, Any], decision: Dict[str, Any]) -> Dict[str, Any]:
    """真实执行入口（ADR-0007 · 接进五步向导）。

    单一分类轴：adapters.contracts.model.REAL_LOCAL_ADAPTERS
    - 已接真实本机推理的环节（asr/tts）：按 decision['impl'] 动态加载
      adapters.local.<adapter>.run(ctx) -> Artifacts，转成调度器的
      {files, metadata, payload} 字典；真实失败抛 AdapterError（不静默降级）。
    - 尚未接真实模型的环节：复用 example_runner.placeholder_artifacts 的
      示意产物，并在 metadata/payload 显式标注 placeholder=True，不冒充真实。
    - ASR 未提供音频、或引擎确实不可用时，同样降级为「明确标注的示意」，
      保证客户点一下向导不会卡死（参考设计宗旨：客户操作无压力）。

    ctx = {project, stage, inputs(files dict), params, artifacts_dir}
    """
    from .example_runner import DISCLAIMER, placeholder_artifacts

    stage = ctx["stage"]
    adapter = STAGE_ADAPTER.get(stage, stage)
    params = dict(ctx.get("params") or {})

    if adapter in REAL_LOCAL_ADAPTERS:
        # ASR 需要真实音频文件；没有输入就直接标注示意，不浪费一次 worker 启动
        if stage == "asr":
            audio = params.get("audio_path")
            if not audio or not Path(audio).is_file():
                # ADR-0123：项目已有真实文案（Step1 抖音链接/手填）时，
                # 「无本地音频」= 不需要语音识别，应沿用上游文案。
                # 旧行为用随包 demo.txt 覆盖 source_text、并注入 demo.srt
                # 抢占字幕来源，导致 rewrite/tts/editor 全跑示意文案、
                # 且 editor 内建的 auto-aligned（配音文本+真实音频时长）
                # 自动装配字幕永不触发 —— 这就是「贴链接出不了成片」的根因。
                # 修法：不回填 source_text、不注入示意 SRT，让全链路用
                # 真实文案，字幕由 editor 按配音 wav 真实时长自动对齐。
                spoken = str(params.get("spoken_text") or "").strip()
                proj_text = str((ctx.get("project") or {}).get("source_text") or "").strip()
                if spoken or proj_text:
                    return {"files": {},
                            "metadata": {"stage": stage, "placeholder": True,
                                         "disclaimer": DISCLAIMER},
                            "payload": {"placeholder": True,
                                        "placeholder_reason": "无本地口播音频，沿用 Step1 文案（跳过语音识别）",
                                        "srt_url": ""}}
                # 连文案都没有（客户点了向导但 Step1 未填）→ 保持原有示意，
                # 保证客户点一下不会卡死（设计宗旨：客户操作无压力）。
                files, payload = placeholder_artifacts(stage)
                return _placeholder_output(
                    ctx, stage, files, payload,
                    "未提供本地口播音频，本次为示意提取")

        # 4.0 audio-M5JlDauT.js: r = changeTextContent || videoText
        # 改写后的文案优先，无改写结果才回落原文（ADR-0053 音频播改写后的文案）。
        if stage == "tts":
            text = params.get("rewritten_text") or params.get("source_text")
            if text:
                params = {**params, "text": text}

        impl = decision.get("impl") or f"adapters.local.{adapter}"
        # ADR-0079: inject the decrypted BYOK credential for cloud adapters.
        # The cloud adapter contract requires the caller to inject
        # ctx['credentials']; nothing is persisted or logged here.
        if decision.get("profile") == "cloud":
            try:
                from license import keyring
                prov = decision.get("provider") or "dashscope"
                ctx = {**ctx, "credentials": {
                    "provider": prov,
                    "api_key": keyring.get_api_key(prov) or ""}}
            except Exception:
                pass
        mod = importlib.import_module(impl)
        art = mod.run({**ctx, "params": params})
        if art.error:
            # 客户没提供必要输入（音频/文本）→ 明确标注的示意占位，不报错卡住；
            # 引擎故障等其它错误照常抛 AdapterError，绝不静默掩盖。
            if art.error.code == "INPUT_MISSING":
                files, payload = placeholder_artifacts(stage)
                return _placeholder_output(
                    ctx, stage, files, payload,
                    "未提供必要输入，本次为示意生成")
            raise AdapterError(art.error.code, art.error.message,
                               bool(art.error.retryable))
        d = art.to_dict()
        files = {k: v for k, v in (d.get("files") or {}).items() if v}
        payload = dict(d.get("payload") or {})
        meta = {**(d.get("metadata") or {}), "stage": stage,
                "real": True, "impl": impl}
        urls = {k: u for k, u in
                ((k, _artifact_url(v)) for k, v in files.items()) if u}
        payload.update({
            "placeholder": False, "urls": urls,
            "audio_url": urls.get("wav", ""), "srt_url": urls.get("srt", ""),
            "video_url": urls.get("mp4", ""), "cover_url": urls.get("png", ""),
        })
        if stage == "tts" and files.get("wav"):
            # 时长以写出的音频文件为准：引擎回报值可能是错量级（实测 44739，
            # 实际 23.5 秒）。字幕时间轴与画中画都按它排版，必须当场纠正。
            try:
                from adapters.local.editor import audio_duration
                raw = str(files["wav"])
                # 产物在 jobs.result_json 里是 /artifacts/... 的访问路径，
                # 直接拿去读文件必然读不到（于是纠正被跳过、44739 原样落库，
                # 字幕按 44 秒排布 → 一半时长没有字幕）。先还原成本机路径。
                if raw.startswith("/artifacts/"):
                    raw = str(identity.artifacts_dir() / raw[len("/artifacts/"):])
                real = audio_duration(raw)
            except Exception:
                real = 0.0
            if real > 0:
                payload["duration"] = real
                meta["duration"] = real
        return {"files": files, "metadata": meta, "payload": payload}

    # 尚未接真实模型的环节 → 示意占位（复用，不重复造轮子，显式标注）
    files, payload = placeholder_artifacts(stage)
    return _placeholder_output(
        ctx, stage, files, payload,
        "本环节尚未接入真实模型，当前为示意占位")


class Scheduler:
    """线性八步调度器。

    conn        : SQLite 连接（row_factory=Row）
    emit        : 事件回调（默认进 EventBus）
    executor    : (ctx, decision) -> files/metadata dict，可注入
    sleep       : 可注入（单测传 lambda _: None）
    machine     : MachineProfile，可注入
    key_configured: 云 provider Key 是否已配置（来自 keyring）
    step_ms     : example 模式节奏
    """

    def __init__(self, conn, emit: Optional[Callable[[Dict[str, Any]], None]] = None,
                 executor: Optional[Callable[..., Dict[str, Any]]] = None,
                 sleep: Callable[[float], None] = time.sleep,
                 machine=None, key_configured: bool = False,
                 step_ms: Optional[int] = None):
        self.conn = conn
        self.emit = emit or (lambda e: None)
        self.executor = executor or default_executor
        self.sleep = sleep
        self.machine = machine or probe_machine()
        self.key_configured = key_configured
        self.step_ms = step_ms if step_ms is not None else config.EXAMPLE_STEP_MS
        self._cancel: set = set()          # job_id 请求取消
        self._lock = threading.Lock()
        self._busy: Optional[str] = None   # 当前运行 job_id
        self._charged_for: Optional[str] = None  # 旧版按 uid 预扣（未成片则退回）
        self._charge_ref: Optional[str] = None   # 三档账册扣费凭据，成功结算/失败原路退

    # ---------- 对外入口 ----------

    def run_project(self, project_id: str, mode: str = "normal",
                    from_stage: Optional[str] = None,
                    single: bool = False,
                    charged_for: Optional[str] = None,
                    charge_ref: Optional[str] = None,
                    tier_code: str = "ordinary") -> str:
        """建 job 链并入队：single=True 只跑 from_stage 该环节；
        默认从 from_stage（或第一个未完成 stage）连跑至链尾（全自动/断点续跑）。

        mode = normal | example；from_stage 指定起始 stage（默认第一个未完成 stage）。
        返回首个入队 job_id。
        """
        proj = self.conn.execute("SELECT * FROM projects WHERE id=?",
                                 (project_id,)).fetchone()
        if proj is None:
            raise ValueError(f"project {project_id} not found")
        # ADR-0055：重复点「全自动出片」会叠加多条 8-stage 链，旧链里未被
        # _run_chain 取到的 job 永远停在 queued → 前端「进行中」不消、
        # waitDone 空等、busy 长期锁死按钮。每次新运行前把残留活动 job 收敛
        # 为 SUPERSEDED（保留历史、不删数据），保证一次运行只对应一条干净链。
        self._supersede_active(project_id, mode)

        first = from_stage or self._first_pending_stage(project_id)
        if first is None:
            raise ValueError("所有 stage 已完成，无需运行")

        # 单章重跑（非单步）时上游产物可能已被清理/丢失：从最早断点补跑，
        # 否则下游适配器 InputMissing → 静默退化成占位片（实测 2026-12-14
        # 「重跑本章」把真成片换成了 demo.mp4）。
        if from_stage and not single:
            heal = self._repair_start_stage(project_id, first)
            if heal and config.STAGES.index(heal) < config.STAGES.index(first):
                print(f"[chain] 上游产物缺失，补跑起点 {first} → {heal}（project={project_id}）")
                first = heal

        # ADR-0056：单步按钮只跑该环节（4.0「按流程推进，每一步都可返回调整」），
        # 全自动出片仍从起点连跑至链尾。此前单步被放大成全链连跑，
        # 是「改个文案要 18 秒」的根因；遮罩 percent 取全链最大值，
        # 还会出现「文案改写 · 92%」这种标题与进度错配（92 是下游心跳封顶）。
        stages = [first] if single else \
            list(config.STAGES)[config.STAGES.index(first):]
        job_id = None
        chain: List[tuple] = []
        for stage in stages:
            jid = str(uuid.uuid4())
            self.conn.execute(
                """INSERT INTO jobs(id, project_id, stage, state, mode,
                       cancel_requested, upstream_dirty, attempt, created_at,
                       owner_user_id, tier_code, charge_id)
                   VALUES (?,?,?,?,?,0,0,0,?,?,?,?)""",
                (jid, project_id, stage, "queued", mode, _now_us(),
                 identity.owner_value(), tier_code, charge_ref))
            chain.append((jid, stage))
            if job_id is None:
                job_id = jid
        self.conn.commit()
        token = self._claim_chain(project_id)
        # ADR-0124：登记本次预扣归属（仅在成功建链、即将开跑前设置；
        # 在此之前抛错由调用方退回，避免与 _run_chain 的 finally 重复退）。
        self._charged_for = charged_for
        self._charge_ref = charge_ref
        # ADR-0117：_run_chain 在子线程里跑，必须继承当前身份 context，
        # 否则产物路径与进度事件会回落到 LOCAL_UID（分片错位 + 推错订阅者）。
        ctx = identity.context()
        threading.Thread(target=ctx.run,
                         args=(self._run_chain, token, chain, project_id, mode),
                         daemon=True).start()
        return job_id

    def retry_stage(self, job_id: str,
                    charged_for: Optional[str] = None,
                    charge_ref: Optional[str] = None) -> Dict[str, Any]:
        """从失败 stage 重跑：该 stage 重建 queued，下游未完成 stage 保持排队。"""
        row = self.conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if row is None:
            raise ValueError(f"job {job_id} not found")
        project_id, stage, mode = row["project_id"], row["stage"], row["mode"] or "normal"
        tier_code = row["tier_code"] or "ordinary"
        # ADR-0055：重跑同样是一次「新链」，先收敛其它残留活动链（保留本 job）
        self._supersede_active(project_id, mode, keep={job_id})
        self.conn.execute(
            """UPDATE jobs SET state='queued', error_code=NULL, error_message=NULL,
                   attempt=0, cancel_requested=0, percent=0 WHERE id=?""", (job_id,))
        # 确保下游 stage 有排队 job（可能上次失败未建）
        self._ensure_downstream(project_id, stage, mode)
        # 上游产物丢失时补跑：否则「重试」只会再次 INPUT_MISSING → 占位片。
        heal = self._repair_start_stage(project_id, stage)
        if heal:
            print(f"[chain] 重试上游产物缺失，补跑 {stage} → {heal}（project={project_id}）")
            for s in config.STAGES[config.STAGES.index(heal):config.STAGES.index(stage)]:
                self.conn.execute(
                    """INSERT INTO jobs(id, project_id, stage, state, mode,
                           cancel_requested, upstream_dirty, attempt, created_at,
                           owner_user_id, tier_code, charge_id)
                       VALUES (?,?,?,?,?,0,0,0,?,?,?,?)""",
                    (str(uuid.uuid4()), project_id, s, "queued", mode, _now_us(),
                     identity.owner_value(), tier_code, charge_ref))
        begin = heal or stage
        self.conn.execute(
            "UPDATE jobs SET tier_code=?, charge_id=? WHERE project_id=? AND mode=? "
            "AND state IN ('queued','generating')",
            (tier_code, charge_ref, project_id, mode))
        self.conn.commit()
        chain: List[tuple] = []
        for s in config.STAGES[config.STAGES.index(begin):]:
            r = self.conn.execute(
                """SELECT id FROM jobs WHERE project_id=? AND stage=? AND mode=?
                       AND state='queued' AND COALESCE(error_code,'') <> 'SUPERSEDED'
                   ORDER BY created_at DESC LIMIT 1""",
                (project_id, s, mode)).fetchone()
            if r:
                chain.append((r["id"], s))
        token = self._claim_chain(project_id)
        # ADR-0124：重试视为一次新的成片尝试（原失败已退回），重新登记预扣归属。
        self._charged_for = charged_for
        self._charge_ref = charge_ref
        # ADR-0117：同 run_project，子线程需继承身份 context（见 run_project 注释）。
        ctx = identity.context()
        threading.Thread(target=ctx.run,
                         args=(self._run_chain, token, chain, project_id, mode),
                         daemon=True).start()
        return {"ok": True, "job_id": job_id, "stage": stage}

    def retry(self, job_id: str, stage: Optional[str] = None) -> Dict[str, Any]:
        return self.retry_stage(job_id)

    def cancel(self, job_id: str) -> Dict[str, Any]:
        """请求取消：运行中在边界生效；排队中的直接置 failed(CANCELLED)。"""
        self._cancel.add(job_id)
        row = self.conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if row is None:
            return {"ok": False}
        self.conn.execute("UPDATE jobs SET cancel_requested=1 WHERE id=?", (job_id,))
        if row["state"] in ("queued",) and self._busy != job_id:
            self._set_state(job_id, row["stage"], "failed", error_code="CANCELLED",
                            message="已取消", cancelable=False)
        self.conn.commit()
        return {"ok": True, "job_id": job_id}

    # ---------- 内部：链代次与收敛 ----------

    @staticmethod
    def _claim_chain(project_id: str) -> str:
        """登记本进程「当前有效链」，返回代次 token；旧链在 stage 边界自查失效。"""
        token = str(uuid.uuid4())
        with _CHAIN_LOCK:
            _ACTIVE_CHAIN[project_id] = token
        return token

    @staticmethod
    def _chain_valid(project_id: str, token: str) -> bool:
        with _CHAIN_LOCK:
            return _ACTIVE_CHAIN.get(project_id) == token

    def _supersede_active(self, project_id: str, mode: str,
                          keep: Optional[set] = None) -> None:
        """把同 project/mode 残留的活动 job 标 SUPERSEDED（终态，不删数据）。"""
        sql = """UPDATE jobs SET state='failed', error_code='SUPERSEDED',
                        error_message='被新的运行请求取代'
                  WHERE project_id=? AND COALESCE(mode,'normal')=?
                    AND state IN ('queued','generating')"""
        args: List[Any] = [project_id, mode]
        if keep:
            sql += " AND id NOT IN (%s)" % ",".join("?" * len(keep))
            args.extend(keep)
        self.conn.execute(sql, args)
        self.conn.commit()

    # ---------- 内部：job 链执行 ----------

    def _run_chain(self, token: str, chain: List[tuple],
                   project_id: str, mode: str) -> None:
        """只认领本次运行插入的 job_id（chain），不再按 stage 全表去重。

        旧链被新链取代后在 stage 边界立即退出，且绝不把 SUPERSEDED 的 job
        改回活动态 —— 这是「连点后残留 queued / 一直进行中」的根治点。
        """
        produced = False
        try:
            for jid, stage in chain:
                if not self._chain_valid(project_id, token):
                    return
                row = self.conn.execute(
                    "SELECT state, error_code FROM jobs WHERE id=?",
                    (jid,)).fetchone()
                if row is None or (row["state"] == "failed"
                                   and row["error_code"] == "SUPERSEDED"):
                    return
                if not self._run_one(jid, stage, project_id, mode):
                    if not self._chain_valid(project_id, token):
                        return
                    self._fail_downstream(chain, stage)
                    break
            else:
                produced = True
        finally:
            # ADR-0124：预扣的 1 条在未产出成片时退回（失败 / 被取代 / 异常）。
            charge_ref = self._charge_ref
            self._charge_ref = None
            charged = self._charged_for
            self._charged_for = None
            if charge_ref:
                self._resolve_charge(charge_ref, produced, project_id)
            elif charged and not produced:
                self._refund_charge(charged)

    def _resolve_charge(self, charge_ref: str, produced: bool,
                        project_id: Optional[str] = None) -> None:
        """按成片真实时长结算：成功多退少补，失败原路退回。"""
        try:
            from . import sale_tiers
            from .. import db as _db
            c = _db.connect()
            if produced:
                seconds = sale_tiers.project_seconds(c, project_id) if project_id else 0.0
                sale_tiers.settle(c, charge_ref, seconds)
                if seconds > 0 and project_id:
                    # 项目时长对外只有一处口径：成片是多少秒就记多少秒
                    c.execute("UPDATE projects SET duration=? WHERE id=?",
                              (round(seconds, 3), project_id))
                    c.commit()
            else:
                sale_tiers.refund(c, charge_ref)
            c.close()
        except Exception as e:
            print(f"[credits] resolve failed charge={charge_ref}: {e}")

    def _refund_charge(self, uid: str) -> None:
        try:
            from .. import credits, db as _db
            c = _db.connect()
            credits.refund(c, uid, 1)
            c.close()
        except Exception as e:
            print(f"[credits] refund failed uid={uid}: {e}")

    def _fail_downstream(self, chain: List[tuple], failed_stage: str) -> None:
        idx = config.STAGES.index(failed_stage)
        for jid, nxt in chain:
            if config.STAGES.index(nxt) <= idx:
                continue
            row = self.conn.execute(
                "SELECT state, error_code FROM jobs WHERE id=?", (jid,)).fetchone()
            if (row and row["state"] in ("queued", "generating")
                    and row["error_code"] != "SUPERSEDED"):
                self._set_state(jid, nxt, "failed",
                                error_code="UPSTREAM_FAILED",
                                message=f"上游环节（{failed_stage}）未完成，本环节未执行",
                                cancelable=False)
        self.conn.commit()

    def _run_one(self, job_id: str, stage: str, project_id: str, mode: str) -> bool:
        """执行单个 stage。返回 False 表示链条中止。"""
        if job_id in self._cancel:
            self._set_state(job_id, stage, "failed", error_code="CANCELLED",
                            message="已取消", cancelable=False)
            self._cancel.discard(job_id)
            return False
        self._busy = job_id
        try:
            params = self._stage_params(project_id, stage)
            # normal 模式启用本机优先（ADR-0007）：已接真实模型的环节强制 local，
            # 不被声明式空档案判到 cloud 后因「无 Key」阻断。
            route = {}
            route = {}
            if stage == "avatar":
                job = self.conn.execute("SELECT tier_code FROM jobs WHERE id=?",
                                        (job_id,)).fetchone()
                from .sale_tiers import avatar_route
                route = avatar_route((job and job["tier_code"]) or "ordinary")
                # 档位隔离：把档位透传给适配器，让「本档位专属参数」只在
                # 本档位生效（AIV_xxx_<TIER> 优先于全局 AIV_xxx）。
                # 逐档调参时不会牵动其它档位与视频底片链路。
                params["tier_code"] = (job and job["tier_code"]) or "ordinary"
            elif stage == "tts":
                route = _tts_route(params)
                # 音色「选用」语义：选了哪家音色就必须用哪家渠道。该渠道不可用
                # 时在这里直接失败并给可操作提示 —— 既不偷偷换成别家音色，也不
                # 先烧一次注定失败的云请求。积分按既有 stage 失败路径退回。
                ch_err = _voice_channel_error(params.get("voice_id"))
                if ch_err:
                    self._set_state(job_id, stage, "failed",
                                    error_code=ch_err["code"],
                                    message=ch_err["message"], cancelable=False)
                    return False
                # 形象性别与音色性别冲突（男脸配女声）也在调用云端前拦下：
                # 出片后才发现要整条重生成，代价远大于让用户改一个下拉框。
                proj = self.conn.execute(
                    "SELECT avatar_id FROM projects WHERE id=?", (project_id,)).fetchone()
                g_err = _avatar_voice_gender_error(dict(proj) if proj else {}, params)
                if g_err:
                    self._set_state(job_id, stage, "failed",
                                    error_code=g_err["code"],
                                    message=g_err["message"], cancelable=False)
                    return False
            decision = resolve_stage(stage, self.machine,
                                     prefer_real_local=(mode != "example"), **route)
            # 售卖档位/配音通道显式指定的云引擎优先于本机优先策略：
            # 加强档固定百炼、高品质档固定 OmniHuman；配音选 MiniMax 复刻时固定 MiniMax。
            if stage in ("avatar", "tts") and route.get("provider"):
                decision["profile"] = "cloud"
                decision["provider"] = route["provider"]
                if stage == "tts":
                    # 渠道已定就必须连适配器一起锁到云：normal 模式的「本机优先」
                    # 会把 impl 选成 adapters.local.tts，于是 jobs.provider 写着
                    # 百炼、实际跑的却是本地 edge-tts（女声被换成系统男声），
                    # provider / impl / payload 三者互相矛盾。
                    decision["impl"] = _cloud_impl(stage)
                decision["action"] = "run"

            # 离线示例：强制 example profile、跳过 Key 预检（零网络零 Key）
            if mode == "example":
                decision["profile"] = "example"
                decision["action"] = "run"

            # 预检（example 跳过）：normal 下只对「真实环节」做云侧检查；
            # 示意占位环节不消耗云资源，跳过 preflight，避免被 avatar 的
            # reference_required / ratio_supported 误阻断（客户操作无压力）。
            if mode != "example" and STAGE_ADAPTER.get(stage) in REAL_LOCAL_ADAPTERS:
                key_ok = (_key_ok_for_stage(stage, decision, self.key_configured)
                          or _builtin_tts_ok(stage, decision, params))
                pf = preflight(stage, decision, key_ok, params)
                if pf:
                    self._set_state(job_id, stage, "failed",
                                    error_code=pf["code"].upper(),
                                    message=pf["zh"], cancelable=False)
                    return False

            # stage 级缓存判定（example 不缓存，保证六态节奏可见）
            ih = self._input_hash(project_id, stage, decision, params)
            if mode != "example":
                hit = self.conn.execute(
                    """SELECT id, result_json FROM jobs
                        WHERE project_id=? AND stage=? AND state='succeeded'
                          AND input_hash=? ORDER BY finished_at DESC LIMIT 1""",
                    (project_id, stage, ih)).fetchone()
                # ADR-0101：历史缓存里的标题不符合当前档位字数时作废真重跑。
                if hit and not _cache_acceptable(stage, params, hit["result_json"]):
                    hit = None
                if hit:
                    try:
                        _hit_out = json.loads(hit["result_json"] or "{}")
                    except Exception:
                        _hit_out = {}
                    # 缓存两种不可复用：①示意占位（无真实产物，历史遗留仍带 hash）；
                    # ②产物文件已被清理/丢失（清 artifacts、换机器）——继续复用只会
                    # 拿回指向已删文件的旧结果，或把「重跑本章」永久钉在占位片上。
                    if (_hit_out.get("payload") or {}).get("placeholder") \
                            or not self._artifacts_intact(_hit_out):
                        hit = None
                if hit:
                    # ADR-0055：缓存命中是「成功复用产物」，必须落到终态。
                    # 原实现只写 result_json/percent，state 仍是 queued →
                    # waitDone() 对着它空等、UI 永远「进行中」。
                    self.conn.execute(
                        """UPDATE jobs SET state='succeeded', input_hash=?, result_json=?,
                               profile_source=?, provider=?, percent=100,
                               finished_at=?, cache_hit=1
                           WHERE id=? AND COALESCE(error_code,'') <> 'SUPERSEDED'""",
                        (ih, hit["result_json"], decision["profile"],
                         decision.get("provider"), now(), job_id))
                    self.conn.execute(
                        "UPDATE jobs SET cache_hit=1 WHERE id=?", (job_id,))
                    cached_out = _hit_out
                    # ADR-0097：缓存命中同样是「成功复用产物」，必须把 payload
                    # 回填到 projects 行（真跑分支由 _backfill_project 完成）。
                    # 此前只写 jobs.result_json，切标题档位命中历史缓存时
                    # projects.titles_json / topics_json 仍是旧值 → 前端 load()
                    # 显示上一次的标题，用户看到「选了短句也生成不了」。
                    self._backfill_project(project_id, stage, cached_out)
                    self._write_stage_metrics(job_id, stage, project_id, params,
                                              cached_out, decision, 0, 1)
                    self._write_publish_record(job_id, stage, project_id,
                                               params, cached_out, decision)
                    self.conn.commit()
                    self._emit_stage(job_id, stage, "cached", 100.0, cache_hit=True,
                                     profile=decision["profile"],
                                     provider=decision.get("provider"))
                    return True

            self._set_state(job_id, stage, "generating", percent=0.0)
            self._emit_stage(job_id, stage, "queued", profile=decision["profile"],
                             provider=decision.get("provider"))
            t0 = time.time()

            attempt = 0
            # 欠费切换只做一次；切换后要标注在结果里，让结果页能显示「已自动切换音色」。
            failover: Dict[str, str] = {}
            while True:
                try:
                    out = self._execute(job_id, stage, project_id, decision, params, mode)
                    _assert_not_degraded(stage, out)
                    break
                except Exception as e:
                    # 运行时欠费（不是配置错）：先告知用户原因，再自动换另一家可用
                    # 渠道的同性别音色重跑一次；只切一次，切完还失败就正常失败。
                    if (stage == "tts" and not failover and mode != "example"
                            and _is_insufficient_error(e)):
                        target = _failover_target_voice(params.get("voice_id"))
                        if target:
                            notice = _failover_notice(params.get("voice_id"), target)
                            failover = {
                                "from": str(params.get("voice_id") or ""),
                                "from_provider": _voice_channel(params.get("voice_id"))[0],
                                "to": target,
                                "reason": "insufficient_balance",
                                "notice": notice,
                            }
                            params = _failover_tts_params(params, target)
                            decision["profile"] = "cloud"
                            decision["provider"] = _voice_channel(target)[0]
                            # 原决策若落在本地实现，切换后必须是云适配器才会真的走新渠道。
                            if not str(decision.get("impl") or "").startswith("adapters.cloud."):
                                decision["impl"] = "adapters.cloud.tts"
                            decision["action"] = "run"
                            ih = self._input_hash(project_id, stage, decision, params)
                            attempt = 1
                            self.conn.execute(
                                "UPDATE jobs SET attempt=1 WHERE id=?", (job_id,))
                            self.conn.commit()
                            # 文案走 stage 进度事件（message 字段）+ jobs.error_message，
                            # 页面刷新后仍能看到「为什么换音色」。
                            self._set_state(job_id, stage, "generating",
                                            message=notice)
                            self.sleep(0.1)
                            continue
                    retryable = getattr(e, "retryable", True)
                    if attempt == 0 and retryable and mode != "example":
                        attempt = 1
                        self.conn.execute(
                            "UPDATE jobs SET attempt=1 WHERE id=?", (job_id,))
                        self.conn.commit()
                        self._emit_stage(job_id, stage, "generating", message="失败，自动重试(1/1)")
                        self.sleep(0.1)
                        continue
                    code = (_CODE_INSUFFICIENT if _is_insufficient_error(e)
                            else getattr(e, "code", "EXEC_ERROR"))
                    msg = str(e)
                    if failover:
                        msg = f"{failover['notice']}；切换后仍失败：{msg}"
                    self._set_state(job_id, stage, "failed",
                                    error_code=code,
                                    message=msg[:500], cancelable=False)
                    return False

            if failover:
                payload = out.setdefault("payload", {})
                payload["voice_fallback_from"] = failover["from"]
                payload["voice_fallback_to"] = failover["to"]
                payload["fallback_reason"] = failover["reason"]
                payload["voice_fallback_notice"] = failover["notice"]

            elapsed = int((time.time() - t0) * 1000)
            result_json = json.dumps(_normalize_out_paths(out), ensure_ascii=False)
            # 示意占位（缺必要输入）不写 input_hash → 永远不会被当成缓存复用；
            # 否则用户补齐素材后重跑，仍会命中占位结果，表现就是「重跑不生效」。
            store_hash = None if (out.get("payload") or {}).get("placeholder") else ih
            self.conn.execute(
                """UPDATE jobs SET state='succeeded', input_hash=?, result_json=?,
                       profile_source=?, provider=?, percent=100, elapsed_ms=?,
                       attempt=?, finished_at=?, upstream_dirty=0
                   WHERE id=? AND COALESCE(error_code,'') <> 'SUPERSEDED'""",
                (store_hash, result_json, decision["profile"], decision.get("provider"),
                 elapsed, attempt, now(), job_id))
            self._backfill_project(project_id, stage, out)
            self._write_stage_metrics(job_id, stage, project_id, params,
                                      out, decision, elapsed, 0)
            self._write_publish_record(job_id, stage, project_id,
                                       params, out, decision)
            self.conn.commit()
            self._emit_stage(job_id, stage, "succeeded", 100.0, elapsed_ms=elapsed,
                             profile=decision["profile"], provider=decision.get("provider"))
            return True
        finally:
            self._busy = None

    # ---------- ADR-0036：4.0「正在·进度 N%」真实中间帧 ----------
    # 预期耗时按实测校准（2026-12-16：24.9s 音频的 avatar 实测 443.7s）。
    # 此前 avatar=40s，开跑约 40 秒就顶到封顶值，长任务看起来像卡死。
    _HB_EXPECT = {"tts": 10.0, "avatar": 480.0, "editor": 25.0,
                 "cover": 6.0, "publisher": 30.0}

    def _start_heartbeat(self, job_id, stage, mode):
        """长耗时 stage 在 generating 期间按真实耗时推进 percent（封顶 99）。

        独立 sqlite 连接 + daemon 线程；任何异常静默，绝不影响出片。
        返回 (stop_event, thread) 或 None（不启用时）。
        """
        if mode == "example" or stage not in self._HB_EXPECT:
            return None
        import sqlite3 as _sq
        import threading as _th
        stop = _th.Event()
        expect = self._HB_EXPECT[stage]

        def _tick():
            import time as _t
            t0 = _t.time()
            try:
                conn = _sq.connect(str(config.DB_PATH), timeout=5)
            except Exception:
                return
            try:
                while not stop.wait(0.6):
                    el = _t.time() - t0
                    pct = min(99.0, 6.0 + el / expect * 93.0)
                    try:
                        conn.execute(
                            "UPDATE jobs SET percent=? WHERE id=? AND state='generating'",
                            (round(pct, 1), job_id))
                        conn.commit()
                    except Exception:
                        return
            finally:
                try:
                    conn.close()
                except Exception:
                    pass

        th = _th.Thread(target=_tick, daemon=True)
        try:
            th.start()
        except Exception:
            return None
        return (stop, th)

    @staticmethod
    def _stop_heartbeat(hb):
        if not hb:
            return
        try:
            hb[0].set()
        except Exception:
            pass

    def _execute(self, job_id, stage, project_id, decision, params, mode) -> Dict[str, Any]:
        hb = self._start_heartbeat(job_id, stage, mode)
        try:
            if mode == "example":
                from . import example_runner
                return example_runner.execute(
                    ctx=self._ctx(job_id, stage, project_id, params),
                    stage=stage, project_id=project_id,
                    step_ms=self.step_ms, sleep=self.sleep,
                    emit=lambda **kw: self._emit_stage(job_id, stage, **kw))
            return self.executor(self._ctx(job_id, stage, project_id, params),
                                 decision)
        finally:
            self._stop_heartbeat(hb)

    def _ctx(self, job_id, stage, project_id, params) -> Dict[str, Any]:
        proj = self.conn.execute("SELECT * FROM projects WHERE id=?",
                                 (project_id,)).fetchone()
        # 落库的产物 files 是 /artifacts/... URL（供前端播放），而本地适配器
        # （avatar/editor 等）按下标读文件、用 Path(v).is_file() 判断输入是否
        # 齐备。不还原成本机路径时，上游 tts.wav / avatar.mp4 一律被判为
        # INPUT_MISSING，整条链退化成「示意占位」出片——实测 2026-12-14 标准档
        # 就是因此拿不到真产物。这里统一还原，适配器契约不变。
        root = identity.artifacts_dir()

        # 单章重跑（from_stage=avatar 等）时，params 里的形象素材/配音路径
        # 也是 /artifacts/... URL；适配器一律 Path(v).is_file() 判输入，
        # 于是「缺必要输入」→ 退化成 demo.mp4 占位片。inputs 已还原，这里把
        # params 里的 URL 一并还原成本机路径（只动 /artifacts/ 开头的字符串）。
        def _abs(v):
            if isinstance(v, str):
                if v.startswith("/artifacts/"):
                    return str(root / v[len("/artifacts/"):])
                # 上传素材（形象图/视频、外部配音 mp3）走 /media/…；
                # 不还原成磁盘路径，适配器 Path(v).is_file() 一律为假，
                # 「传图/传音频直接出片」会静默回落成占位片。
                if v.startswith("/media/"):
                    return str(identity.static_media_dir() / v[len("/media/"):])
                # 用户在制作页上传的素材（形象图/视频、自己的配音）落在
                # uploads 目录，URL 前缀是 /media-uploads/。
                if v.startswith("/media-uploads/"):
                    return str(identity.uploads_dir() / v[len("/media-uploads/"):])
                return v
            if isinstance(v, dict):
                return {k: _abs(x) for k, x in v.items()}
            if isinstance(v, list):
                return [_abs(x) for x in v]
            return v

        params = _abs(params)

        inputs = {}
        order = config.STAGES
        idx = order.index(stage)
        for prev in order[:idx]:
            art = self._latest_result(project_id, prev)
            if art:
                files = {}
                for k, v in (art.get("files") or {}).items():
                    if isinstance(v, str) and v.startswith("/artifacts/"):
                        v = str(root / v[len("/artifacts/"):])
                    files[k] = v
                inputs[prev] = files
        return {"project_id": project_id, "job_id": job_id, "stage": stage,
                "project": dict(proj) if proj else {},
                "inputs": inputs, "params": params,
                "artifacts_dir": root / str(project_id) / stage}

    def _write_stage_metrics(self, job_id, stage, project_id, params, out,
                             decision, elapsed_ms, cache_hit) -> None:
        """P0 数据闭环旁路：写一行 stage_metrics（ADR-0029 / 设计稿第六节）。

        严格「可失败降级」——任何异常只记日志，绝不外抛、绝不改变
        jobs.succeeded 状态、不打断 8-stage 链、不碰缓存哈希。
        """
        try:
            from .metrics_store import record_stage_metric
            record_stage_metric(
                self.conn, project_id=project_id, job_id=job_id, stage=stage,
                params=params, out=out, decision=decision,
                elapsed_ms=elapsed_ms, cache_hit=cache_hit)
        except Exception as e:
            print(f"[metrics] stage_metric bypass failed: {stage}/{job_id}: {e}")

    def _write_publish_record(self, job_id, stage, project_id, params, out,
                              decision) -> None:
        """P2 双闭环旁路：publisher stage 成功后按 4.0 publish(C) 逐平台落
        一行 publishes（ADR-0038 / 设计稿第七节）。

        与 _write_stage_metrics 完全同构：可失败降级、不外抛、不阻断出片、
        不碰 jobs / 缓存哈希 / config.STAGES。只在 stage==publisher 时触发。
        """
        if stage != "publisher":
            return
        try:
            from .publish_store import record_publish
            record_publish(self.conn, project_id=project_id, job_id=job_id,
                           params=params or {}, out=out or {},
                           decision=decision or {})
        except Exception as e:
            print(f"[publish] record bypass failed: {job_id}: {e}")

    def _backfill_project(self, project_id: str, stage: str, out: Dict[str, Any]) -> None:
        """把 stage 产物中的文本字段回填到 projects 行，供前端步骤页读取。

        只回填内容字段；voice_id/avatar_id 等用户资产选择不覆盖。
        """
        payload = out.get("payload") or {}
        sets: List[str] = []
        vals: List[Any] = []
        if stage == "asr":
            if payload.get("source_text"):
                sets.append("source_text=?"); vals.append(payload["source_text"])
            if payload.get("srt_url") is not None:      # 空串也要清掉旧产物
                sets.append("srt_url=?"); vals.append(payload["srt_url"])
        if stage == "rewrite" and payload.get("rewritten_text"):
            sets.append("rewritten_text=?"); vals.append(payload["rewritten_text"])
        if stage == "title":
            if payload.get("titles"):
                sets.append("titles_json=?")
                vals.append(json.dumps(payload["titles"], ensure_ascii=False))
            if payload.get("topics"):
                sets.append("topics_json=?")
                vals.append(json.dumps(payload["topics"], ensure_ascii=False))
        if stage == "tts" and payload.get("audio_url") is not None:
            sets.append("audio_url=?"); vals.append(payload["audio_url"])
        # TTS 阶段现在自带字幕（与配音同源），srt_url 也要跟着回填，
        # 否则项目页拿到的仍是空的 srt_url / ASR 的旧字幕。
        if stage == "tts" and payload.get("srt_url"):
            sets.append("srt_url=?"); vals.append(payload["srt_url"])
        # ADR-0008：成片/封面/发布状态回填（真实闭环）
        if stage in ("avatar", "editor") and payload.get("video_url") is not None:
            sets.append("video_url=?"); vals.append(payload["video_url"])
            # 预览版：720p + 水印，未付费只发这一版（成片直链 403）
            if stage == "editor":
                mp4 = (out.get("files") or {}).get("mp4")
                if mp4:
                    src = Path(str(mp4))
                    dst = src.with_name("preview.mp4")
                    if previews.make_preview(src, dst):
                        purl = _artifact_url(str(dst))
                        if purl:
                            sets.append("preview_url=?"); vals.append(purl)
        if stage == "cover" and payload.get("cover_url") is not None:
            sets.append("cover_url=?"); vals.append(payload["cover_url"])
        if stage == "publisher" and payload.get("published") is not None:
            sets.append("publish_json=?")
            vals.append(json.dumps({k: payload.get(k) for k in (
                "published", "dry_run", "engine", "title", "topics", "hint",
                "package", "step", "profile")},
                ensure_ascii=False))
        if not sets:
            return
        vals.append(project_id)
        self.conn.execute(f"UPDATE projects SET {', '.join(sets)} WHERE id=?", vals)

    def _stage_params(self, project_id: str, stage: str) -> Dict[str, Any]:
        proj = self.conn.execute("SELECT * FROM projects WHERE id=?",
                                 (project_id,)).fetchone()
        p = dict(proj) if proj else {}
        params = {}
        if stage == "asr":
            # 真实 ASR 输入：projects.source_audio（相对 uploads 的路径）→ 绝对路径。
            # 没有音频时留空，由 default_executor 降级为明确标注的示意提取。
            rel = p.get("source_audio") or ""
            audio_path = ""
            if rel:
                rp = Path(rel)
                audio_path = str(rp if rp.is_absolute()
                                 else identity.uploads_dir() / rel)
            spoken = str(p.get("rewritten_text") or p.get("source_text") or "")
            # ADR-0090：Step4「生成字幕」= 4.0 getSrt(audio_file)，用的是
            # 本项目配音 wav。零配置客户包没有 source_audio 时回落到 tts
            # 产物，并标记规则对齐分支（不尝试拉起不随包的 ASR 引擎）。
            if not audio_path:
                au = str(p.get("audio_url") or "")
                if au.startswith("/artifacts/"):
                    cand = identity.artifacts_dir() / au[len("/artifacts/"):]
                    if cand.is_file():
                        audio_path = str(cand)
            params = {"audio_path": audio_path, "language": "zh",
                      "spoken_text": spoken,
                      "subtitle_mode": "generate" if audio_path and not rel else ""}
        elif stage == "rewrite":
            meta = _meta_dict(p)
            params = {"video_type": p.get("video_type"), "persona": p.get("persona"),
                      "language": p.get("language"),
                      "persona_info": meta.get("personaInfo"),
                      # 4.0 自定义改写 Skill（ADR-0014）：custom 模式把用户提示词
                      # 作为 System 段，替代默认 prompt1；smart 模式忽略。
                      "custom_prompt": meta.get("prompt"),
                      "rewrite_mode": meta.get("rewriteMode") or "smart",
                      "source_text": p.get("source_text")}
        elif stage == "title":
            # ADR-0095：Step2 标题档位纳入 title 输入哈希——切换档位后必须
            # 真重跑（旧实现只把它存在 meta 里给封面用，切档位仍命中缓存），
            # 并由 rewrite 按档位约束发布标题字数。空值回落 4.0 原口径。
            meta = _meta_dict(p)
            params = {"rewritten_text": p.get("rewritten_text"),
                      "source_text": p.get("source_text"),
                      "title_kind": meta.get("titleKind") or ""}
        elif stage == "tts":
            meta = _meta_dict(p)
            audio = meta.get("audio") or {}
            # ADR-0015 补充：Step3 声音参数此前只存 localStorage，后端零接收。
            # 现把情感/停顿/生成方式透传给 4.0 IndexTTS2；「中性」不映射为
            # 4.0 情感（等价于不指定，避免误把默认写成显式情绪）。
            emo = str(audio.get("emotion") or "").strip()
            if emo in ("中性", "正常", "自动"):
                emo = ""
            mode = str(audio.get("mode") or "自动")
            # 音色「选用」语义：用户选了哪个音色就原样合成，不在后端偷偷替换。
            # 本次运行的参数覆盖（二次编辑 / 脚本 / 批量 / 移动端只传 params）优先
            # 于项目里存的音色：渠道判定与适配器选择必须按「本次实际生效的音色」
            # 来算，否则 override 指定百炼音色时仍按项目老音色选引擎，出现
            # jobs.provider=百炼、实际却跑本地 edge-tts 的自相矛盾。
            ov_voice = str((getattr(self, "params_override", None) or {})
                           .get("voice_id") or "").strip()
            voice_id = ov_voice or p.get("voice_id")
            # 声音库音色的渠道：百炼音色要把渠道与模型一并传下去，云适配器
            # 才能直传 CosyVoice 音色名（不走声音复刻）；上传/复刻音色同样标
            # dashscope，但音色标识留空，让它继续走 voice-enrollment 复刻。
            v_prov, _v_pid, v_model = _voice_channel(voice_id)
            params = {"voice_id": voice_id,
                      # 声音库音色（sys:*）直接给系统音色 id，跳过复刻
                      "tts_voice_id": _voice_provider_id(voice_id),
                      "rewritten_text": p.get("rewritten_text"),
                      "source_text": p.get("source_text"),
                      "tts_emotion": emo,
                      "pause_in_sentence": audio.get("pauseIn", 0),
                      "pause_between_sentences": audio.get("pauseBetween", 0),
                      "tts_generate_type": "pro" if mode == "逐句生成" else "direct",
                      "tts_speed": audio.get("speed", 0.9),
                      # ADR-0061：4.0 MiniMax vol / 本地服务的音量控件。此前
                      # 「声音参数」弹层音量只进了 editor 的 voice_volume，
                      # tts 阶段完全没接收，属于控件空转。
                      "tts_volume": audio.get("volume", 1.0),
                      # ADR-0036：4.0 audio「大模型 / 语言」控件（如实标注，
                      # 本机 SAPI/IndexTTS2 不按 MiniMax 维度分派，不伪装）。
                      "tts_model": audio.get("model") or "",
                      "tts_lang": audio.get("lang") or "普通话",
                      # ADR-0075：音色映射修订（性别优先）。rev3 起 tts 同时产出
                      # 与配音同源的 SRT、时长改为真实音频时长 —— 旧的 tts 缓存
                      # 既没有字幕也没有正确时长，复用就是「字幕错/半段无字幕」，
                      # 因此提一版让历史产物一律重跑一次。
                      "voice_map_rev": 3}
            if v_prov == "dashscope":
                # 只给百炼渠道的音色加键：其余（MiniMax 可用时的音色）参数与
                # 缓存键逐字不变，老项目不会因为多了两个键而整体重跑配音。
                params["tts_voice_provider"] = v_prov
                params["tts_voice_model"] = v_model
        elif stage == "avatar":
            meta = _meta_dict(p)
            audio = meta.get("audio") or {}
            # ADR-0016 实测修订：4.0 免训练服务(video_sync) 下
            # use_action_generalization / use_super_resolution 均被后端接受
            # (code=0) 但不产生效果（三版像素差异 0.4~0.9/255、运动量一致）。
            # 故不再把 Step3「画质修复」映射到超分——避免「点了没变化」的
            # 伪功能。开关仍可由 AIV_M40_* 环境变量显式透传（供 4.0 升级
            # 或切换到 video_pro 服务时验证），但不作为产品能力对外承诺。
            av_id = p.get("avatar_id") or ""
            av_name, av_video = _avatar_asset(av_id)
            params = {"avatar_id": av_id, "voice_id": p.get("voice_id"),
                      # ADR-0061：对齐 4.0——选中形象即带其素材与名称，
                      # avatar_video 供 photo 兜底、metahuman_avatar 供兼容引擎。
                      "metahuman_name": av_name or av_id,
                      "metahuman_avatar": av_name or "",
                      "avatar_video": av_video,
                      # 用户上传自己的配音（mp3/wav）时优先用它驱动唇形，
                      # 没上传则留空 → 适配器回落到上游 tts 产物。
                      "wav": str(audio.get("uploadUrl") or ""),
                      "tts_speed": audio.get("speed", 0.9)}
        elif stage == "editor":
            meta = _meta_dict(p)
            clip = meta.get("clip") or {}
            # ADR-0018：Step4 的字幕开关 / 文字样式 / 画质 / 音量此前只写
            # localStorage，后端写死 True 与固定参数，属于控件空转。
            # 所有默认值与历史行为对齐：subtitleOn=True、bgmVol=25、
            # voiceVol=100、quality=中档，未改动时产物逐字不变。
            params = {"bgm_on": bool(clip.get("bgmOn", True)),
                      "bgm_url": clip.get("bgmUrl") or "",
                      # ADR-0090：Step4 四段（模板/字幕/BGM/成片）集成进
                      # editor 的装配入参。spoken_text 与 TTS 同一份文案，
                      # 供零配置客户包自动装配对齐字幕；templateId 让
                      # 成片 payload 如实记录所选模板。
                      "spoken_text": str(p.get("rewritten_text")
                                         or p.get("source_text") or ""),
                      "templateId": str(clip.get("templateId") or ""),
                      "subtitle_on": bool(clip.get("subtitleOn", True)),
                      # ADR-0014：显式指定 4.0 样式模板才启用，空则原有样式
                      "subtitle_template": clip.get("subtitleTemplate") or "",
                      "subtitle_style": clip.get("subtitleStyle"),
                      "subtitle_text": clip.get("subtitleText") or "",
                      "quality": clip.get("quality") or "中档",
                      "bgm_volume": clip.get("bgmVol", 25),
                      "voice_volume": clip.get("voiceVol", 100),
                      # ADR-0036：4.0 videoClip 逐帧控件，此前 UI 有、
                      # 后端零接收（ui_only 空转）。全部默认关闭/回落，
                      # 未显式操作时成片与历史逐字一致。
                      "tab": clip.get("tab") or "模板剪辑",
                      "templateExtra": clip.get("templateExtra") or {},
                      "videoUrl": clip.get("videoUrl") or "",
                      "clip_mode": clip.get("mode") or "普通剪辑",
                      "anim": clip.get("anim") or "",
                      "showTitle": bool(clip.get("showTitle", False)),
                      "title1": clip.get("title1") or "",
                      "title2": clip.get("title2") or "",
                      "titleStart": clip.get("titleStart", 0),
                      "titleDuration": clip.get("titleDuration", 0),
                      "titleCenter": bool(clip.get("titleCenter", True)),
                      "fx_style": clip.get("fxStyle") or {},
                      # ADR-0103：4.0「编辑字幕及画中画」逐句素材（每行一条，
                      # 按该句 start/end 叠加）。纳入 _input_hash 全量序列化，
                      # 用户改/换/删任一句素材都会真重跑，不会命中旧缓存。
                      "pipRows": clip.get("pipRows") or [],
                      "pipUrl": clip.get("pipUrl") or "",
                      "pipX": clip.get("pipX", 60),
                      "pipY": clip.get("pipY", 60),
                      "pipW": clip.get("pipW", 240),
                      "pipH": clip.get("pipH", 135)}
        elif stage == "cover":
            titles = _titles_list(p)
            if not titles:
                # 没走「选标题」档位、直接建项目的单，titles 为空会让封面退成
                # demo.png 示意占位图；用项目标题兜底，客户拿到的才是真封面。
                _t = str(p.get("title") or "").strip()
                titles = [_t[:14]] if _t else []
            meta = _meta_dict(p)
            cover = meta.get("cover") or {}
            # ADR-0018：封面两行标题控件此前完全没提交，封面永远只取
            # titles[0]/[1]；用户填了才覆盖，留空则行为不变。
            # ADR-0036：4.0 coverMake 标题类型是封面排版预设。
            # ADR-0093：版式 / 纯设计底图改从模板插件契约按
            # titleKind 取（单次调用）；契约不可达时 worker 回落内置表。
            _cov_lay, _cov_bg = _cover_plugin(str(meta.get("titleKind") or ""))
            params = {"titles": titles, "title": titles[0] if titles else "",
                      "title1": cover.get("title1") or "",
                      "title2": cover.get("title2") or "",
                      # ADR-0036：4.0 coverMake 模板底图/自定义背景/文字样式
                      "cover_meta": {"template": cover.get("template") or "",
                                     "bgSource": cover.get("bgSource") or "形象封面",
                                     "customBg": cover.get("customBg") or ""},
                      "cover_style": cover.get("style") or {},
                      # ADR-0036：4.0 coverMake 标题类型是封面排版预设。
                      # ADR-0093：版式 / 纯设计底图改从模板插件契约按
                      # titleKind 取；契约不可达时返回空，worker 回落内置表。
                      "title_kind": meta.get("titleKind") or "",
                      "cover_layout": _cov_lay,
                      "cover_design_bg": _cov_bg}
        elif stage == "publisher":
            # 发布器读的是 titles/topics；此前误传 titles_json/topics_json，
            # 导致发布包与真实发布的标题、话题全为空（v10 修复）。
            meta = _meta_dict(p)
            titles = _titles_list(p)
            params = {"titles": titles, "topics": _topics_list(p),
                      "title": titles[0] if titles else "",
                      "auto_publish": bool(meta.get("auto_publish")),
                      # ADR-0036：4.0 release「选择同步平台·可多选」——
                      # 把用户勾选的平台如实带入发布包（不承诺多平台真发）。
                      "platforms": meta.get("platforms") or []}
        # ADR-0128：4.0 参数契约覆盖。覆盖字段并入 params 后自动进入
        # _input_hash（下方序列化全量 params），参数组合变化必然真重跑，
        # 不会命中旧缓存。不传 params 时本段零作用、历史行为逐字不变。
        ov = getattr(self, "params_override", None)
        if ov:
            from adapters.local.koubo_params import apply_to_stage
            params = apply_to_stage(stage, params, ov)
        return params

    def _input_hash(self, project_id, stage, decision, params) -> str:
        h = hashlib.sha256()
        h.update(stage.encode())
        h.update(json.dumps({k: v for k, v in sorted(params.items())},
                            ensure_ascii=False, default=str).encode())
        h.update(str(decision.get("profile")).encode())
        h.update(str(decision.get("provider")).encode())
        h.update(str(decision.get("impl")).encode())
        h.update(str(decision.get("impl_version", "")).encode())
        # 引擎调参（AIV_LIPSYNC_* 等）改的是运行期行为，不在 params 里；
        # 不纳入指纹会导致「改了参数仍命中旧缓存、界面看不到任何变化」。
        h.update(_env_fingerprint().encode())
        for prev in config.STAGES[:config.STAGES.index(stage)]:
            art = self._latest_result(project_id, prev)
            if art:
                # 上游同一路径被重跑覆盖时，仅比对路径会让下游命中旧缓存
                # （重跑 avatar 后 editor 仍复用旧成片）。把文件大小/修改时间
                # 一并纳入指纹，产物内容变了缓存必失效。
                h.update(json.dumps(self._files_sig(art.get("files") or {}),
                                    ensure_ascii=False, sort_keys=True,
                                    default=str).encode())
        return h.hexdigest()

    def _latest_result(self, project_id: str, stage: str) -> Optional[Dict[str, Any]]:
        row = self.conn.execute(
            # finished_at 只到秒：同一秒内补跑上游时，仅按它排序会取到旧产物，
            # 下游据此算出的 input_hash 也会命中旧缓存（「重跑本章产物没变」）。
            # 用 created_at（微秒）做次序兜底，保证一定取到最新一次成功产物。
            """SELECT result_json FROM jobs WHERE project_id=? AND stage=?
                   AND state='succeeded' AND result_json IS NOT NULL
                   ORDER BY finished_at DESC, created_at DESC LIMIT 1""",
            (project_id, stage)).fetchone()
        if not row or not row["result_json"]:
            return None
        try:
            return json.loads(row["result_json"])
        except Exception:
            return None

    @staticmethod
    def _local_path_of(value: str) -> Optional[Path]:
        """产物值 → 本机路径；远端 URL 返回 None（不做存在性校验）。"""
        v = str(value or "").strip()
        if not v:
            return None
        if v.startswith(("http://", "https://")):
            return None
        try:
            from urllib.parse import unquote
            v = unquote(v)
            if v.startswith("/artifacts/"):
                return identity.artifacts_dir() / v[len("/artifacts/"):]
            if v.startswith("/media/"):
                return identity.static_media_dir() / v[len("/media/"):]
            return Path(v)
        except (OSError, ValueError):
            return None

    def _artifacts_intact(self, result: Dict[str, Any]) -> bool:
        """result.files 里的产物是否仍在磁盘上（空 files / 远端 URL 视为完好）。"""
        for v in (result.get("files") or {}).values():
            if not isinstance(v, str) or not v.strip():
                continue
            p = self._local_path_of(v)
            if p is not None and not p.is_file():
                return False
        return True

    def _files_sig(self, files: Dict[str, Any]) -> Dict[str, str]:
        """产物指纹：路径 + 大小 + 修改时间，用于上游产物被覆盖时让下游缓存失效。"""
        sig: Dict[str, str] = {}
        for k, v in (files or {}).items():
            s = str(v or "")
            p = self._local_path_of(s)
            if p is not None and p.is_file():
                try:
                    st = p.stat()
                    sig[k] = f"{s}|{st.st_size}|{int(st.st_mtime)}"
                    continue
                except OSError:
                    pass
            sig[k] = s
        return sig

    def _repair_start_stage(self, project_id: str, stage: str) -> Optional[str]:
        """单章重跑前定位上游断点：返回最早「产物文件已丢失」的 stage。

        上游 job 成功但文件被清掉（清 artifacts / 换机器）时，下游适配器一律
        INPUT_MISSING → 静默退化成 demo 占位片。此时必须从断点补跑上游，
        否则「重跑本章」永远拿不到真产物。
        """
        for prev in config.STAGES[:config.STAGES.index(stage)]:
            art = self._latest_result(project_id, prev)
            if art is not None and not self._artifacts_intact(art):
                return prev
        return None

    def _first_pending_stage(self, project_id: str) -> Optional[str]:
        for stage in config.STAGES:
            row = self.conn.execute(
                """SELECT state FROM jobs WHERE project_id=? AND stage=?
                       ORDER BY created_at DESC LIMIT 1""",
                (project_id, stage)).fetchone()
            if row is None or row["state"] not in ("succeeded", "cached"):
                return stage
        return None

    def _ensure_downstream(self, project_id: str, stage: str, mode: str) -> None:
        idx = config.STAGES.index(stage)
        for nxt in config.STAGES[idx + 1:]:
            row = self.conn.execute(
                """SELECT id, state FROM jobs WHERE project_id=? AND stage=?
                       ORDER BY created_at DESC LIMIT 1""",
                (project_id, nxt)).fetchone()
            if row is None:
                jid = str(uuid.uuid4())
                self.conn.execute(
                    """INSERT INTO jobs(id, project_id, stage, state, mode,
                           cancel_requested, upstream_dirty, attempt, created_at,
                           owner_user_id)
                       VALUES (?,?,?,?,?,0,0,0,?,?)""",
                    (jid, project_id, nxt, "queued", mode, _now_us(),
                     identity.owner_value()))
            elif row["state"] not in ("succeeded", "queued", "generating"):
                self.conn.execute(
                    """UPDATE jobs SET state='queued', error_code=NULL,
                           error_message=NULL, attempt=0, percent=0 WHERE id=?""",
                    (row["id"],))

    def _set_state(self, job_id: str, stage: str, state: str,
                   percent: Optional[float] = None, cache_hit: int = 0,
                   error_code: Optional[str] = None, message: str = "",
                   cancelable: bool = True) -> None:
        self.conn.execute(
            """UPDATE jobs SET state = ?, percent = COALESCE(?, percent),
                  cache_hit = ?, error_code = ?, error_message = ?,
                  cancel_requested = CASE WHEN ? THEN cancel_requested ELSE 0 END,
                  started_at = COALESCE(started_at, ?)
               WHERE id = ? AND COALESCE(error_code,'') <> 'SUPERSEDED'""",
            (state, percent, cache_hit, error_code,
             message or None, 1 if cancelable else 0,
             now() if state == "generating" else None, job_id))
        self.conn.commit()
        self._emit_stage(job_id, stage, state, percent, cache_hit=bool(cache_hit),
                         message=message, cancelable=cancelable)

    def _emit_stage(self, job_id: str, stage: str, state: str,
                    percent: Optional[float] = None, elapsed_ms: int = 0,
                    cache_hit: bool = False, message: str = "",
                    cancelable: bool = True, provider: Optional[str] = None,
                    profile: Optional[str] = None) -> None:
        self.emit(progress_event(
            job_id=job_id, stage=stage, state=state, percent=percent,
            elapsed_ms=elapsed_ms, cache_hit=cache_hit, message=message,
            cancelable=cancelable, provider=provider, profile=profile))
