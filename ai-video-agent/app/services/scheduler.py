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
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .. import config
from .. import identity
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


def _cache_acceptable(stage: str, params: Dict[str, Any], result_json: str) -> bool:
    """ADR-0101：title 档位切换后，历史缓存若产出不符合当前档位字数，
    不复用（本地小模型偶发只给 4 字，被缓存永久固化，用户看到「选短句
    也生成不了」）。作废后真重跑，新的兜底规整会补齐到档位下限并重新缓存。
    其它 stage 与空档位行为不变。"""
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
        url = item.get("video") or ""
        path = video_fx.resolve_media(url, data_dir=identity.data_dir()) or ""
        # 只有视频能进口播合成；图片封面不能当视频源（否则 ffmpeg 循环失败）
        if path and not re.search(r"\.(mp4|mov|mkv|avi)$", path, re.I):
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
                payload.update({"placeholder": True,
                                "placeholder_reason": "未提供本地口播音频，本次为示意提取"})
                return {"files": files,
                        "metadata": {"stage": stage, "placeholder": True,
                                     "disclaimer": DISCLAIMER},
                        "payload": payload}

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
                payload.update({"placeholder": True,
                                "placeholder_reason": "未提供必要输入，本次为示意生成"})
                return {"files": files,
                        "metadata": {"stage": stage, "placeholder": True,
                                     "disclaimer": DISCLAIMER},
                        "payload": payload}
            raise AdapterError(art.error.code, art.error.message,
                               bool(art.error.retryable))
        d = art.to_dict()
        files = {k: v for k, v in (d.get("files") or {}).items() if v}
        payload = dict(d.get("payload") or {})
        urls = {k: u for k, u in
                ((k, _artifact_url(v)) for k, v in files.items()) if u}
        payload.update({
            "placeholder": False, "urls": urls,
            "audio_url": urls.get("wav", ""), "srt_url": urls.get("srt", ""),
            "video_url": urls.get("mp4", ""), "cover_url": urls.get("png", ""),
        })
        return {"files": files,
                "metadata": {**(d.get("metadata") or {}), "stage": stage,
                             "real": True, "impl": impl},
                "payload": payload}

    # 尚未接真实模型的环节 → 示意占位（复用，不重复造轮子，显式标注）
    files, payload = placeholder_artifacts(stage)
    payload.update({"placeholder": True,
                    "placeholder_reason": "本环节尚未接入真实模型，当前为示意占位"})
    return {"files": files,
            "metadata": {"stage": stage, "placeholder": True,
                         "disclaimer": DISCLAIMER},
            "payload": payload}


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

    # ---------- 对外入口 ----------

    def run_project(self, project_id: str, mode: str = "normal",
                    from_stage: Optional[str] = None,
                    single: bool = False) -> str:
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
                       owner_user_id)
                   VALUES (?,?,?,?,?,0,0,0,?,?)""",
                (jid, project_id, stage, "queued", mode, _now_us(),
                 identity.owner_value()))
            chain.append((jid, stage))
            if job_id is None:
                job_id = jid
        self.conn.commit()
        token = self._claim_chain(project_id)
        # ADR-0117：_run_chain 在子线程里跑，必须继承当前身份 context，
        # 否则产物路径与进度事件会回落到 LOCAL_UID（分片错位 + 推错订阅者）。
        ctx = identity.context()
        threading.Thread(target=ctx.run,
                         args=(self._run_chain, token, chain, project_id, mode),
                         daemon=True).start()
        return job_id

    def retry_stage(self, job_id: str) -> Dict[str, Any]:
        """从失败 stage 重跑：该 stage 重建 queued，下游未完成 stage 保持排队。"""
        row = self.conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if row is None:
            raise ValueError(f"job {job_id} not found")
        project_id, stage, mode = row["project_id"], row["stage"], row["mode"] or "normal"
        # ADR-0055：重跑同样是一次「新链」，先收敛其它残留活动链（保留本 job）
        self._supersede_active(project_id, mode, keep={job_id})
        self.conn.execute(
            """UPDATE jobs SET state='queued', error_code=NULL, error_message=NULL,
                   attempt=0, cancel_requested=0, percent=0 WHERE id=?""", (job_id,))
        # 确保下游 stage 有排队 job（可能上次失败未建）
        self._ensure_downstream(project_id, stage, mode)
        self.conn.commit()
        chain: List[tuple] = []
        for s in config.STAGES[config.STAGES.index(stage):]:
            r = self.conn.execute(
                """SELECT id FROM jobs WHERE project_id=? AND stage=? AND mode=?
                       AND state='queued' AND COALESCE(error_code,'') <> 'SUPERSEDED'
                   ORDER BY created_at DESC LIMIT 1""",
                (project_id, s, mode)).fetchone()
            if r:
                chain.append((r["id"], s))
        token = self._claim_chain(project_id)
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
            decision = resolve_stage(stage, self.machine,
                                     prefer_real_local=(mode != "example"))

            # 离线示例：强制 example profile、跳过 Key 预检（零网络零 Key）
            if mode == "example":
                decision["profile"] = "example"
                decision["action"] = "run"

            # 预检（example 跳过）：normal 下只对「真实环节」做云侧检查；
            # 示意占位环节不消耗云资源，跳过 preflight，避免被 avatar 的
            # reference_required / ratio_supported 误阻断（客户操作无压力）。
            if mode != "example" and STAGE_ADAPTER.get(stage) in REAL_LOCAL_ADAPTERS:
                pf = preflight(stage, decision, self.key_configured, params)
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
                    try:
                        cached_out = json.loads(hit["result_json"] or "{}")
                    except Exception:
                        cached_out = {}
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
            while True:
                try:
                    out = self._execute(job_id, stage, project_id, decision, params, mode)
                    break
                except Exception as e:
                    retryable = getattr(e, "retryable", True)
                    if attempt == 0 and retryable and mode != "example":
                        attempt = 1
                        self.conn.execute(
                            "UPDATE jobs SET attempt=1 WHERE id=?", (job_id,))
                        self.conn.commit()
                        self._emit_stage(job_id, stage, "generating", message="失败，自动重试(1/1)")
                        self.sleep(0.1)
                        continue
                    self._set_state(job_id, stage, "failed",
                                    error_code=getattr(e, "code", "EXEC_ERROR"),
                                    message=str(e)[:500], cancelable=False)
                    return False

            elapsed = int((time.time() - t0) * 1000)
            result_json = json.dumps(out, ensure_ascii=False)
            self.conn.execute(
                """UPDATE jobs SET state='succeeded', input_hash=?, result_json=?,
                       profile_source=?, provider=?, percent=100, elapsed_ms=?,
                       attempt=?, finished_at=?, upstream_dirty=0
                   WHERE id=? AND COALESCE(error_code,'') <> 'SUPERSEDED'""",
                (ih, result_json, decision["profile"], decision.get("provider"),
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
    _HB_EXPECT = {"tts": 10.0, "avatar": 40.0, "editor": 25.0,
                 "cover": 6.0, "publisher": 30.0}

    def _start_heartbeat(self, job_id, stage, mode):
        """长耗时 stage 在 generating 期间按真实耗时推进 percent（封顶 92）。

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
                    pct = min(92.0, 6.0 + el / expect * 86.0)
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
        inputs = {}
        order = config.STAGES
        idx = order.index(stage)
        for prev in order[:idx]:
            art = self._latest_result(project_id, prev)
            if art:
                inputs[prev] = art.get("files", {})
        return {"project_id": project_id, "job_id": job_id, "stage": stage,
                "project": dict(proj) if proj else {},
                "inputs": inputs, "params": params,
                "artifacts_dir": identity.artifacts_dir() / str(project_id) / stage}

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
        # ADR-0008：成片/封面/发布状态回填（真实闭环）
        if stage in ("avatar", "editor") and payload.get("video_url") is not None:
            sets.append("video_url=?"); vals.append(payload["video_url"])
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
            params = {"voice_id": p.get("voice_id"),
                      "rewritten_text": p.get("rewritten_text"),
                      "source_text": p.get("source_text"),
                      "tts_emotion": emo,
                      "pause_in_sentence": audio.get("pauseIn", 0),
                      "pause_between_sentences": audio.get("pauseBetween", 0),
                      "tts_generate_type": "pro" if mode == "逐句生成" else "direct",
                      "tts_speed": audio.get("speed", 1.0),
                      # ADR-0061：4.0 MiniMax vol / 本地服务的音量控件。此前
                      # 「声音参数」弹层音量只进了 editor 的 voice_volume，
                      # tts 阶段完全没接收，属于控件空转。
                      "tts_volume": audio.get("volume", 1.0),
                      # ADR-0036：4.0 audio「大模型 / 语言」控件（如实标注，
                      # 本机 SAPI/IndexTTS2 不按 MiniMax 维度分派，不伪装）。
                      "tts_model": audio.get("model") or "",
                      "tts_lang": audio.get("lang") or "普通话",
                      # ADR-0075：音色映射修订（性别优先）纳入本 stage 缓存键，
                      # 使按旧映射生成的男声产物失效；仅影响 tts，不动其它环节。
                      "voice_map_rev": 2}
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
                      "tts_speed": audio.get("speed", 1.0)}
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
        for prev in config.STAGES[:config.STAGES.index(stage)]:
            art = self._latest_result(project_id, prev)
            if art:
                h.update(json.dumps(art.get("files", {}), ensure_ascii=False,
                                    sort_keys=True, default=str).encode())
        return h.hexdigest()

    def _latest_result(self, project_id: str, stage: str) -> Optional[Dict[str, Any]]:
        row = self.conn.execute(
            """SELECT result_json FROM jobs WHERE project_id=? AND stage=?
                   AND state='succeeded' AND result_json IS NOT NULL
                   ORDER BY finished_at DESC LIMIT 1""",
            (project_id, stage)).fetchone()
        if not row or not row["result_json"]:
            return None
        try:
            return json.loads(row["result_json"])
        except Exception:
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
