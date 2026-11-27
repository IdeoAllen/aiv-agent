"""DAG 调度器 · 一期单 worker 按拓扑序执行（ADR-0001 §4）。

关键设计：
- 只依赖 sqlite3 + 标准库 + 可注入回调（emit / executor / sleep / machine），
  因此 test_scheduler.py 不需要 FastAPI 就能跑。
- 六态下沉到 node_runs.state；ProgressEvent 带 node_id。
- 缓存：input_hash 未变且无 dirty 且存在 succeeded 记录 → 复用，不发请求。
- 重试：只把目标节点及其下游标 dirty；重跑时上游因 hash 未变自动命中缓存，
  效果等价于「只重跑子图」，但复用同一套调度器，不另写逻辑。
- example_runner 通过注入 executor 复用本调度器，保证六态一致。
"""
from __future__ import annotations

import importlib
import json
import time
import uuid
from dataclasses import asdict
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

from .. import config
from ..services import dag
from ..services.events import make_emitter, now, progress_event
from .resolver import probe_machine, resolve_node, preflight


def _uid(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def default_executor(ctx: dict, decision: Dict[str, Any],
                     node: dict) -> Dict[str, Any]:
    """默认执行器：importlib 调 impl.run(ctx) -> Artifacts，再按输出端口分发。

    返回 {port_id: artifacts_dict}。既有 10 个 stub 与 builtin 节点均为
    run(ctx)->Artifacts 同签名，故统一在此转成 typed outputs。
    """
    impl = decision.get("impl")
    defs = dag.load_node_defs()
    out_ports = [p["id"] for p in defs.get(node["node_type"], {})
                 .get("ports", {}).get("outputs", [])] or ["out"]

    if not impl:
        return {}

    mod = importlib.import_module(impl)
    art = mod.run(ctx)
    base = art.to_dict() if hasattr(art, "to_dict") else dict(art)
    base["graph_id"] = ctx.get("graph_id", "")
    base["node_id"] = ctx.get("node_id", "")
    base["profile_source"] = decision.get("profile") or base.get("profile_source", "local")
    base["provider"] = decision.get("provider")

    outputs: Dict[str, Any] = {}
    for port in out_ports:
        one = dict(base)
        one["port"] = port
        one["output_hash"] = _hash_obj(one)
        outputs[port] = one
    return outputs


def _hash_obj(obj: Any) -> str:
    import hashlib
    raw = json.dumps(obj, sort_keys=True, ensure_ascii=False,
                     separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class Scheduler:
    def __init__(self, conn, *, emit: Optional[Callable] = None,
                 executor: Optional[Callable] = None,
                 machine=None, sleep: Optional[Callable] = None,
                 key_configured: bool = True,
                 step_ms: int = 0):
        self.conn = conn
        self.emit = emit or make_emitter()
        self.executor = executor or default_executor
        self.machine = machine or probe_machine()
        self.sleep = sleep or (lambda s: time.sleep(s) if s else None)
        self.key_configured = key_configured
        self.step_ms = step_ms
        self._cancelled: set = set()
        self._cur_profile: Optional[str] = None
        self._cur_provider: Optional[str] = None

    # ---------- 图存取 ----------

    def load_graph(self, graph_id: str) -> dict:
        row = self.conn.execute(
            "SELECT canvas_json FROM graphs WHERE id = ?", (graph_id,)).fetchone()
        if not row:
            raise KeyError(f"graph {graph_id} not found")
        return json.loads(row["canvas_json"])

    # ---------- 主流程 ----------

    def run(self, graph_id: str, mode: str = "full",
            retry_node_id: Optional[str] = None) -> str:
        """同步执行一张图，返回 job_id。mode: full | retry | example。"""
        graph = self.load_graph(graph_id)
        issues = dag.validate(graph)                 # error 级抛 GraphValidationError
        nodes = {n["id"]: n for n in graph["nodes"]}
        edges = graph["edges"]
        order = dag.topo_sort(nodes, edges)
        succ = dag.successors(nodes, edges)

        # dirty 子图（重试时）
        dirty_set: set = set()
        if mode == "retry" and retry_node_id:
            dirty_set = set(dag.dirty_downstream(retry_node_id, succ))

        job_id = _uid("job")
        self.conn.execute(
            """INSERT INTO jobs(id, graph_id, graph_version, trigger_mode,
                                aggregate_state, state, created_at)
               VALUES (?,?,?,?,?,?,?)""",
            (job_id, graph_id, graph.get("schema_version", config.SCHEMA_VERSION),
             mode, "running", "running", now()))
        for nid in order:
            self.conn.execute(
                """INSERT INTO node_runs(id, job_id, graph_id, node_id, state)
                   VALUES (?,?,?,?,?)""",
                (_uid("nr"), job_id, graph_id, nid, "pending"))
        self.conn.commit()

        outputs_by_node: Dict[str, Dict[str, Any]] = {}
        output_hash_by_node: Dict[str, str] = {}
        run_id_by_node = {r["node_id"]: r["id"] for r in self.conn.execute(
            "SELECT id, node_id FROM node_runs WHERE job_id = ?", (job_id,))}

        final_state = "succeeded"
        for nid in order:
            if job_id in self._cancelled:
                final_state = "cancelled"
                self._set_state(run_id_by_node[nid], "cancelled", message="已取消")
                continue

            node = nodes[nid]
            decision = resolve_node(node, self.machine, graph_id)
            rid = run_id_by_node[nid]
            self._cur_profile = decision.get("profile")
            self._cur_provider = decision.get("provider")

            # 离线示例：强制 example profile、跳过 Key 预检（零网络零 Key）
            if mode == "example":
                decision["profile"] = "example"
                decision["action"] = "run"
                self._cur_profile = "example"
                self._cur_provider = None

            # 预检 / 配置引导
            pf = None if mode == "example" else preflight(node, decision, self.key_configured)
            if pf:
                self._set_state(rid, "blocked_config", message=pf["zh"])
                self._emit_event(job_id, graph_id, nid, rid, "blocked_config",
                                 node["node_type"], message=pf["zh"])
                continue
            if decision.get("action") in ("unsupported",):
                self._set_state(rid, "blocked_config", message="节点实现未登记")
                self._emit_event(job_id, graph_id, nid, rid, "blocked_config",
                                 node["node_type"], message="节点实现未登记")
                continue

            # 上游 hashes（按已完成的实际输出）
            ups = [output_hash_by_node[e["source"]]
                   for e in edges if e["target"] == nid
                   and e["source"] in output_hash_by_node]
            h = dag.input_hash(node, ups, decision.get("impl", ""),
                               decision.get("profile") or "builtin",
                               decision.get("provider"))

            # 缓存命中（dirty 子图强制跳过）
            cached = self._find_cache(nid, h)
            if cached and nid not in dirty_set:
                out = json.loads(cached["output_json"])
                outputs_by_node[nid] = out
                output_hash_by_node[nid] = _hash_obj(out)
                self._set_state(rid, "cached", cache_hit=1, message="命中缓存，未发请求")
                self._emit_event(job_id, graph_id, nid, rid, "cached",
                                 node["node_type"], cache_hit=True,
                                 message="命中缓存，未发请求")
                continue

            # 执行
            self._set_state(rid, "queued")
            self._emit_event(job_id, graph_id, nid, rid, "queued", node["node_type"])
            self._set_state(rid, "running", percent=0.0)
            self._emit_event(job_id, graph_id, nid, rid, "running",
                             node["node_type"], percent=0.0)
            if self.step_ms:
                self.sleep(self.step_ms / 1000.0)

            ctx = {
                "job_id": job_id, "graph_id": graph_id, "node_id": nid,
                "adapter": decision.get("impl_key") or node["node_type"],
                "profile": decision.get("profile"),
                "provider": decision.get("provider"),
                "impl": decision.get("impl"),
                "model_key": decision.get("model_key"),
                "mode": decision.get("mode"),
                "params": node.get("params", {}),
                "inputs": dag.build_ctx_inputs(nid, edges, outputs_by_node),
                "credentials": None,
                "cancel_requested": job_id in self._cancelled,
                "on_progress": lambda p, m="": self._emit_event(
                    job_id, graph_id, nid, rid, "running", node["node_type"],
                    percent=p, message=m),
            }
            try:
                out = self.executor(ctx, decision, node)
                if job_id in self._cancelled:
                    self._set_state(rid, "cancelled", message="已取消")
                    self._emit_event(job_id, graph_id, nid, rid, "cancelled",
                                     node["node_type"], message="已取消")
                    final_state = "cancelled"
                    continue
                outputs_by_node[nid] = out
                output_hash_by_node[nid] = _hash_obj(out)
                self._finish_run(rid, h, out, "succeeded")
                self._emit_event(job_id, graph_id, nid, rid, "succeeded",
                                 node["node_type"], percent=100.0,
                                 profile=decision.get("profile"),
                                 provider=decision.get("provider"))
            except Exception as e:                       # 节点级失败，不阻断兄弟节点
                self._set_state(rid, "failed", message=str(e),
                                error_code="NODE_FAILED")
                self._emit_event(job_id, graph_id, nid, rid, "failed",
                                 node["node_type"], message=str(e))
                final_state = "failed"

        self.conn.execute(
            """UPDATE jobs SET aggregate_state = ?, state = ?, finished_at = ?
               WHERE id = ?""", (final_state, final_state, now(), job_id))
        self.conn.commit()
        return job_id

    # ---------- 重试 / 取消 ----------

    def retry(self, job_id: str, node_id: str) -> str:
        row = self.conn.execute(
            "SELECT graph_id FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            raise KeyError(f"job {job_id} not found")
        graph_id = row["graph_id"]
        graph = self.load_graph(graph_id)
        nodes = {n["id"]: n for n in graph["nodes"]}
        succ = dag.successors(nodes, graph["edges"])
        dirty = dag.dirty_downstream(node_id, succ)
        # 标脏：只影响该节点及下游，上游 succeeded 记录原样保留
        for nid in dirty:
            self.conn.execute(
                """UPDATE node_runs SET state = 'stale'
                   WHERE job_id = ? AND node_id = ? AND state = 'succeeded'""",
                (job_id, nid))
            self.conn.execute(
                "UPDATE nodes SET dirty = 1 WHERE id = ? AND graph_id = ?",
                (nid, graph_id))
        self.conn.commit()
        return self.run(graph_id, mode="retry", retry_node_id=node_id)

    def cancel(self, job_id: str) -> None:
        self._cancelled.add(job_id)
        self.conn.execute(
            "UPDATE jobs SET cancel_requested = 1 WHERE id = ?", (job_id,))
        self.conn.commit()

    # ---------- 内部 ----------

    def _find_cache(self, node_id: str, h: str):
        return self.conn.execute(
            """SELECT output_json FROM node_runs
               WHERE node_id = ? AND input_hash = ? AND state = 'succeeded'
                 AND output_json IS NOT NULL
               ORDER BY finished_at DESC LIMIT 1""", (node_id, h)).fetchone()

    def _set_state(self, rid: str, state: str, *, percent=None,
                   message: str = "", cache_hit: int = 0,
                   error_code: Optional[str] = None) -> None:
        # 缓存命中 / 预检拦截等状态也要落算力来源，供运行记录页展示
        self.conn.execute(
            """UPDATE node_runs SET state = ?, percent = ?,
                  cache_hit = ?, error_code = ?, error_message = ?,
                  profile_source = COALESCE(?, profile_source),
                  provider = COALESCE(?, provider),
                  started_at = COALESCE(started_at, ?)
               WHERE id = ?""",
            (state, percent, cache_hit, error_code, message or None,
             getattr(self, "_cur_profile", None), getattr(self, "_cur_provider", None),
             now() if state == "running" else None, rid))
        self.conn.commit()

    def _finish_run(self, rid: str, h: str, out: dict, state: str) -> None:
        self.conn.execute(
            """UPDATE node_runs SET state = ?, input_hash = ?, output_json = ?,
                  percent = 100.0,
                  profile_source = COALESCE(?, profile_source),
                  provider = COALESCE(?, provider),
                  finished_at = ? WHERE id = ?""",
            (state, h, json.dumps(out, ensure_ascii=False),
             getattr(self, "_cur_profile", None), getattr(self, "_cur_provider", None),
             now(), rid))
        self.conn.commit()

    def _emit_event(self, job_id, graph_id, node_id, run_id, state,
                    node_type, **kw) -> None:
        kw.setdefault("profile", self._cur_profile)
        kw.setdefault("provider", self._cur_provider)
        self.emit(progress_event(
            job_id=job_id, graph_id=graph_id, node_id=node_id,
            run_id=run_id, state=state, node_type=node_type, **kw))
