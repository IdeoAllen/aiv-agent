"""双闭环 · 数据闭环落库（P0 / ADR-0029）。

纯标准库 + 传入的 sqlite3 连接：不起 FastAPI、不跑推理、零网络。
被 Scheduler 以「旁路、可失败降级」方式调用，也被 /api/metrics 只读查询复用。

设计依据：ai-video-agent/docs/双闭环缺口专项设计_20261127.md 第六节。
红线：不改写 jobs 写入逻辑、不动 config.STAGES、不改缓存哈希、不阻断出片。
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from .. import config

STAGES = tuple(config.STAGES)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _json(value: Any) -> str:
    """安全序列化：不可序列化对象降级为字符串，绝不向外抛异常。"""
    try:
        return json.dumps(value if value is not None else {},
                          ensure_ascii=False, default=str)
    except Exception:
        return "{}"


def _artifacts(out: Dict[str, Any]) -> Dict[str, Any]:
    """从 adapter 输出里提取产物 URL 列表，容错多种返回形态。"""
    payload = out.get("payload") or {}
    urls = payload.get("urls") if isinstance(payload, dict) else None
    if isinstance(urls, dict) and urls:
        return dict(urls)
    files = out.get("files") or {}
    if isinstance(files, dict):
        return {k: str(v) for k, v in files.items() if v}
    return {}


def _spec(out: Dict[str, Any]) -> Dict[str, Any]:
    """成片规格：优先取 adapter metadata.spec。

    P0 不调 ffprobe（零子进程、离线可验证）；spec_json 可空，P1/P2 再补真实探测。
    """
    meta = out.get("metadata") or {}
    spec = meta.get("spec") if isinstance(meta, dict) else None
    return dict(spec) if isinstance(spec, dict) else {}


def record_stage_metric(conn, *, project_id: str, job_id: str, stage: str,
                        params: Dict[str, Any], out: Dict[str, Any],
                        decision: Dict[str, Any], elapsed_ms: int = 0,
                        cache_hit: int = 0,
                        error_code: Optional[str] = None) -> Optional[str]:
    """写一行 stage_metrics，返回 id。

    调用方必须包裹 try/except 降级（见 Scheduler._write_stage_metrics）。
    同一 (project_id, stage, job_id) 只保留一行：重跑/重试时先删旧行，
    保证「8 个 stage 各有 1 行」的覆盖判据稳定，且不覆盖其它 job 的历史快照。
    """
    try:
        conn.execute(
            "DELETE FROM stage_metrics WHERE project_id=? AND stage=? AND job_id=?",
            (project_id, stage, job_id))
        mid = uuid.uuid4().hex
        conn.execute(
            """INSERT INTO stage_metrics(
                   id, project_id, job_id, stage, params_json, artifacts_json,
                   spec_json, impl, provider, elapsed_ms, cache_hit, error_code,
                   created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (mid, project_id, job_id, stage,
             _json(params), _json(_artifacts(out)), _json(_spec(out)),
             str(decision.get("impl") or ""), str(decision.get("provider") or ""),
             int(elapsed_ms or 0), int(cache_hit or 0),
             error_code, _now()))
        return mid
    except Exception:
        # 由调用方统一记录日志；此处不外抛，避免任何指标写入问题影响出片。
        return None


def list_project_metrics(conn, project_id: str) -> List[Dict[str, Any]]:
    """项目下全部环节快照，附带反序列化后的 params/artifacts/spec 便于核对。"""
    rows = conn.execute(
        """SELECT * FROM stage_metrics WHERE project_id=?
           ORDER BY created_at ASC, stage ASC""",
        (project_id,)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        for col, key in (("params_json", "params"),
                         ("artifacts_json", "artifacts"),
                         ("spec_json", "spec")):
            try:
                d[key] = json.loads(d.get(col) or "{}")
            except Exception:
                d[key] = {}
        out.append(d)
    return out


def stage_coverage(conn, project_id: str) -> Dict[str, Any]:
    """P0 DoD 判据：该项目 8 个 stage 是否各有 metrics 行。"""
    rows = conn.execute(
        """SELECT stage, COUNT(*) AS n FROM stage_metrics
           WHERE project_id=? GROUP BY stage""",
        (project_id,)).fetchall()
    have = {r["stage"]: r["n"] for r in rows}
    missing = [s for s in STAGES if not have.get(s)]
    return {"expected": len(STAGES), "covered": len(STAGES) - len(missing),
            "missing": missing,
            "per_stage": {s: have.get(s, 0) for s in STAGES},
            "complete": not missing}


def query_stage(conn, stage: str, limit: int = 50) -> List[Dict[str, Any]]:
    rows = conn.execute(
        """SELECT * FROM stage_metrics WHERE stage=?
           ORDER BY created_at DESC LIMIT ?""",
        (stage, max(1, min(int(limit), 500)))).fetchall()
    return [dict(r) for r in rows]


def summary(conn) -> Dict[str, Any]:
    """全局概览：总快照数、覆盖项目数、各 stage 条数 / 均值耗时 / 缓存命中。"""
    total = conn.execute("SELECT COUNT(*) FROM stage_metrics").fetchone()[0]
    projects = conn.execute(
        "SELECT COUNT(DISTINCT project_id) FROM stage_metrics").fetchone()[0]
    per = conn.execute(
        """SELECT stage, COUNT(*) AS n, AVG(elapsed_ms) AS avg_ms,
                  SUM(cache_hit) AS cached
           FROM stage_metrics GROUP BY stage ORDER BY stage""").fetchall()
    return {
        "total_metrics": total,
        "projects_with_metrics": projects,
        "stages": [{"stage": r["stage"], "count": r["n"],
                    "avg_elapsed_ms": round(r["avg_ms"] or 0, 1),
                    "cache_hits": r["cached"] or 0} for r in per],
        "stage_order": list(STAGES),
    }


def health(conn) -> Dict[str, Any]:
    """表 / 视图就绪状态与落库量，供只读 API 与 L6 验收静态核对。"""
    def _has(name: str) -> bool:
        return bool(conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type IN ('table','view') AND name=?",
            (name,)).fetchone())
    tables = {n: _has(n) for n in (
        "inspirations", "stage_metrics", "publish_metrics", "v_benchmark")}
    count = (conn.execute("SELECT COUNT(*) FROM stage_metrics").fetchone()[0]
             if tables["stage_metrics"] else 0)
    return {"ok": all(tables.values()), "schema": tables,
            "stage_metrics_rows": count, "stage_order": list(STAGES)}


def benchmark(conn, limit: int = 100) -> List[Dict[str, Any]]:
    """对标视图（P2 数据）。当前空是合法状态，不伪造数据。"""
    try:
        rows = conn.execute(
            "SELECT * FROM v_benchmark LIMIT ?",
            (max(1, min(int(limit), 500)),)).fetchall()
        return [dict(r) for r in rows]
    except Exception:
        return []
