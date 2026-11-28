"""双闭环 P2 · 末端发布结果与效果指标落库（ADR-0038）。

纯标准库 + 传入的 sqlite3 连接：零网络、零子进程、不引入任何第三方。
被 Scheduler 以「旁路、可失败降级」方式调用（同 stage_metrics 范式），
也被 /api/publish-metrics 的只读查询复用。

设计依据：ai-video-agent/docs/双闭环缺口专项设计_20261127.md 第七节 /
0006_closed_loop.sql。4.0 复刻对象 release 页真值：
  publish(C) = {platform, video_file, auto_publish, title, topics, cover}，
  逐平台循环调用；实测仅抖音真发，其余「暂未开放」。
本模块严格照此逐平台落行，不伪装多平台已发布。

红线：不改写 jobs 写入逻辑、不动 config.STAGES、不改缓存哈希、
      不阻断出片、不对 /classic/api/* 发任何写探测。
"""
from __future__ import annotations

import csv
import io
import json
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

# 4.0 GET /video/publish/platforms/ 运行态实测（顺序逐字一致）
PLATFORMS = ("douyin", "kuaishou", "shipinhao", "xiaohongshu")
# 4.0 逐平台 publish(C)：已接通真发通道的平台（本轮接通视频号）。
# 快手/小红书仍未接通（4.0 前端小红书 disabled，如实登记不伪装）。
CONNECTED_PLATFORMS = ("douyin", "shipinhao")
METRIC_COLS = ("views", "likes", "shares", "comments",
               "favorites", "followers_delta")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _json(v: Any) -> str:
    try:
        return json.dumps(v if v is not None else {}, ensure_ascii=False, default=str)
    except Exception:
        return "{}"


def _as_int(v: Any) -> Optional[int]:
    """指标值必须是非负整数；空/非法一律 None（不静默造 0）。"""
    if v is None or v == "":
        return None
    try:
        n = int(v)
        return n if n >= 0 else None
    except Exception:
        return None


def record_publish(conn, *, project_id: str, job_id: str,
                   params: Dict[str, Any], out: Dict[str, Any],
                   decision: Dict[str, Any]) -> List[str]:
    """按 4.0 publish(C) 逐平台落库，返回本次写入的 publishes.id 列表。

    同一 (project_id, job_id) 幂等：先删旧行再插，保证重跑不重复、
    不覆盖其它 job 的历史发布结果。调用方必须 try/except 降级。
    """
    payload = out.get("payload") or {}
    if not isinstance(payload, dict):
        payload = {}
    err = out.get("error") or {}
    err_msg = ""
    if isinstance(err, dict):
        err_msg = str(err.get("message") or err.get("code") or "")

    # 4.0 C 的字段：platform / video_file / auto_publish / title / topics / cover
    title = str(params.get("title") or payload.get("title") or "")
    topics = params.get("topics") or payload.get("topics") or []
    video = str(payload.get("package") or "")
    cover = str(params.get("cover") or "")
    auto_publish = bool(params.get("auto_publish"))
    dry_run = 0 if (auto_publish and payload.get("published")) else 1
    published = bool(payload.get("published"))
    failed = bool(err_msg) or (auto_publish and not published)

    # 用户勾选的平台（flow.ts 提交 [{id,name}]）；无勾选时按 4.0 默认抖音 1 行
    selected = params.get("platforms") or []
    if isinstance(selected, str):
        try:
            selected = json.loads(selected)
        except Exception:
            selected = []
    rows: List[Dict[str, str]] = []
    for x in selected:
        if isinstance(x, dict):
            pid = str(x.get("id") or x.get("platform") or "")
            pname = str(x.get("name") or "")
        else:
            pid, pname = str(x), ""
        if not pid:
            continue
        rows.append({"platform": pid, "name": pname})
    if not rows:
        rows = [{"platform": "douyin", "name": "抖音"}]

    # 逐平台真发结果（publish_worker by_platform），按 platform 索引；
    # 缺省时回落到整体 published，保持与旧调用方（ADR-0038）兼容。
    by_plat: Dict[str, Dict[str, Any]] = {}
    for x in (payload.get("by_platform") or []):
        if isinstance(x, dict) and x.get("platform"):
            by_plat[str(x["platform"]).lower()] = x

    conn.execute("DELETE FROM publishes WHERE project_id=? AND video_path LIKE ?",
                 (project_id, f"%job:{job_id}%"))
    ids: List[str] = []
    for r in rows:
        pid = uuid.uuid4().hex
        plat = str(r["platform"]).lower()
        connected = plat in CONNECTED_PLATFORMS
        bp = by_plat.get(plat, {})
        plat_pub = bool(bp.get("published")) if bp else published
        plat_failed = bool(bp.get("error")) or (auto_publish and not plat_pub)
        # 逐平台状态照 4.0：已接通平台如实回显真发/发布单，未接通标 not_open
        status = ("failed" if plat_failed else
                  ("published" if (plat_pub and connected and auto_publish) else
                   ("package" if (connected and dry_run) else "not_open")))
        post_url = (str(bp.get("url") or payload.get("url") or "")
                    if (plat_pub and connected and auto_publish) else "")
        row_err = (str(bp.get("error") or err_msg) if plat_failed else
                   ("" if connected else
                    "该平台暂未接通真发通道，仅记录选择（4.0 同口径）"))
        conn.execute(
            """INSERT INTO publishes(
                   id, project_id, platform, status, title, topics_json,
                   video_path, cover_path, url, error, created_at,
                   post_id, published_at, dry_run)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (pid, project_id, r["platform"], status, title,
             _json(topics),
             f"{video}|job:{job_id}|name:{r['name']}",
             cover, post_url, row_err, _now(),
             (post_url if (plat_pub and connected and auto_publish) else ""),
             (_now() if (plat_pub and connected and auto_publish) else ""),
             dry_run))
        ids.append(pid)
    return ids


def insert_metric(conn, *, project_id: str, platform: str,
                  values: Dict[str, Any], publish_id: str = "",
                  snapshot_at: str = "", source: str = "manual",
                  note: str = "") -> Optional[str]:
    """写一行效果快照。唯一键 (project_id, platform, snapshot_at)
    防重复/防覆盖：同一项目/平台/时刻就是同一条快照，source 只作来源属性，
    不参与唯一性（否则 CSV 重复导入或换来源会绕过防覆盖）。
    已存在则原样返回 None（由调用方告知「未覆盖」）。
    """
    if not project_id or not platform:
        return None
    snap = snapshot_at or _now()
    exists = conn.execute(
        """SELECT id FROM publish_metrics
           WHERE project_id=? AND platform=? AND snapshot_at=?""",
        (project_id, platform, snap)).fetchone()
    if exists:
        return None
    mid = uuid.uuid4().hex
    cols = {k: _as_int(values.get(k)) for k in METRIC_COLS}
    if all(v is None for v in cols.values()):
        return None                      # 全空快照无意义，拒绝写入
    conn.execute(
        """INSERT INTO publish_metrics(
               id, publish_id, project_id, platform,
               views, likes, shares, comments, favorites, followers_delta,
               snapshot_at, source, note, created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (mid, publish_id or "", project_id, platform,
         cols["views"], cols["likes"], cols["shares"], cols["comments"],
         cols["favorites"], cols["followers_delta"],
         snap, source, note, _now()))
    return mid


def parse_csv(text: str) -> Dict[str, Any]:
    """CSV 导入前解析 + 校验（不写库）。列名固定，缺失列/非法行如实报错，
    返回 {rows, errors, columns} 供调用方「导入前预览」。
    """
    need = ("project_id", "platform", "snapshot_at") + METRIC_COLS
    try:
        reader = csv.DictReader(io.StringIO(text))
        headers = [h.strip() for h in (reader.fieldnames or [])]
    except Exception as e:
        return {"rows": [], "errors": [f"CSV 解析失败: {e}"], "columns": []}
    missing = [h for h in ("project_id", "platform") if h not in headers]
    errors: List[str] = []
    if missing:
        errors.append("缺少必填列: " + ", ".join(missing))
    rows: List[Dict[str, Any]] = []
    for i, raw in enumerate(reader, start=2):
        r = {k.strip(): (v or "").strip() for k, v in raw.items()}
        if not r.get("project_id") or not r.get("platform"):
            errors.append(f"第 {i} 行缺 project_id/platform")
            continue
        vals = {k: r.get(k, "") for k in METRIC_COLS}
        if all(_as_int(v) is None for v in vals.values()):
            errors.append(f"第 {i} 行无任何有效指标值")
            continue
        rows.append({"project_id": r["project_id"],
                     "platform": r["platform"],
                     "snapshot_at": r.get("snapshot_at") or "",
                     "source": r.get("source") or "csv",
                     "note": r.get("note") or "",
                     "values": vals})
    return {"rows": rows, "errors": errors, "columns": list(need)}


def import_csv(conn, text: str) -> Dict[str, Any]:
    """批量导入：不覆盖任何已有快照，逐行返回 inserted/skipped。"""
    parsed = parse_csv(text)
    if parsed["errors"] and not parsed["rows"]:
        return {"inserted": 0, "skipped": 0, "errors": parsed["errors"],
                "ids": []}
    ids, skipped, errs = [], 0, list(parsed["errors"])
    for r in parsed["rows"]:
        mid = insert_metric(
            conn, project_id=r["project_id"], platform=r["platform"],
            values=r["values"], snapshot_at=r["snapshot_at"],
            source=r["source"], note=r["note"])
        if mid:
            ids.append(mid)
        else:
            skipped += 1
    return {"inserted": len(ids), "skipped": skipped,
            "errors": errs, "ids": ids}


def list_metrics(conn, *, project_id: str = "", platform: str = "",
                 limit: int = 200) -> List[Dict[str, Any]]:
    sql = "SELECT * FROM publish_metrics WHERE 1=1"
    args: List[Any] = []
    if project_id:
        sql += " AND project_id=?"; args.append(project_id)
    if platform:
        sql += " AND platform=?"; args.append(platform)
    sql += " ORDER BY snapshot_at DESC, created_at DESC LIMIT ?"
    args.append(max(1, min(int(limit), 1000)))
    return [dict(x) for x in conn.execute(sql, args).fetchall()]


def list_publishes(conn, *, project_id: str = "",
                   limit: int = 200) -> List[Dict[str, Any]]:
    sql = "SELECT * FROM publishes WHERE 1=1"
    args: List[Any] = []
    if project_id:
        sql += " AND project_id=?"; args.append(project_id)
    sql += " ORDER BY created_at DESC LIMIT ?"
    args.append(max(1, min(int(limit), 1000)))
    return [dict(x) for x in conn.execute(sql, args).fetchall()]


def benchmark(conn, limit: int = 100) -> List[Dict[str, Any]]:
    """对标视图（v_benchmark）：钩子类型 / 情绪 / 时长 → 实际播放互动。
    空结果是合法状态，不伪造。
    """
    try:
        return [dict(x) for x in conn.execute(
            "SELECT * FROM v_benchmark LIMIT ?",
            (max(1, min(int(limit), 500)),)).fetchall()]
    except Exception:
        return []


def health(conn) -> Dict[str, Any]:
    def _n(t: str) -> int:
        try:
            return int(conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0])
        except Exception:
            return 0
    return {"ok": True, "publishes_rows": _n("publishes"),
            "publish_metrics_rows": _n("publish_metrics"),
            "benchmark_rows": len(benchmark(conn, 500)),
            "platforms": list(PLATFORMS),
            "metric_columns": list(METRIC_COLS)}
