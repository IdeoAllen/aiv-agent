"""双闭环业务环 · 对标再拆解回收（ADR-0040）。

纯标准库 + 传入的 sqlite3 连接：不起 FastAPI、不跑推理、零网络，可离线单独验证。
对应 0007_recycle.sql 的 recycles 表；消费 0006 的 v_benchmark 视图、
inspirations / projects / publish_metrics 的真实落库数据。

语义（成哥产品定义「业务闭环 = ... → 发布回流 → 再拆解」）：
    从 v_benchmark 找出有真实效果快照的榜首成片，继承它的拆解特征
    （钩子 / 情绪 / 时长 / 结构 / 可复用模板）与生产参数，生成
    一条新 inspirations + 一个新 projects（inspiration_id 回连），
    作为下一轮 8-stage 生产的起点。

合规红线：
  - 不造假：榜单为空 / 无真实指标 / 源项目无拆解，一律拒绝，绝不凭空造数据；
  - 不抓链接：source_url 保持空，只登记来源类型 benchmark_recycle；
  - 不自创引擎：拆解落库复用 inspiration_store.create，项目建法沿用
    projects 路由的同款 INSERT 列，不引入新推理引擎、不改 8 环节链；
  - 幂等：dedupe_key = source_project_id | platform | snapshot_at，
    同一批效果快照只回收一次，新快照进来后可再次回收；
  - 全部写操作由调用方显式传参触发，绝不自动在出片链路里旁路执行。
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from . import inspiration_store

RECYCLE_SOURCE = "benchmark_recycle"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _one(conn, sql: str, args: tuple = ()) -> Optional[Dict[str, Any]]:
    r = conn.execute(sql, args).fetchone()
    return dict(r) if r else None


def health(conn) -> Dict[str, Any]:
    """只读：表就绪、回收数、可回收榜首数（零请求静态核对依据）。"""
    def _n(sql: str, args: tuple = ()) -> int:
        try:
            return int(conn.execute(sql, args).fetchone()[0])
        except Exception:
            return 0

    return {
        "ok": True,
        "phase": "P3",
        "recycles_rows": _n("SELECT COUNT(*) FROM recycles"),
        "leaderboard_rows": len(leaderboard(conn, min_snapshots=1, limit=500)),
        "benchmark_rows": _n("SELECT COUNT(*) FROM v_benchmark"),
        "dedupe": "source_project_id | platform | snapshot_at",
        "note": "只从真实落库的对标数据回收；榜单为空不造榜首、不自动执行",
    }


def leaderboard(conn, *, min_snapshots: int = 1, platform: str = "",
                limit: int = 20) -> List[Dict[str, Any]]:
    """真实对标榜：只取有实际效果快照（views>0 且快照数达标）的行。

    v_benchmark 是 LEFT JOIN，空指标行 views/snapshots 为 NULL/0 —— 一律过滤，
    避免把「没有效果数据」当成榜首，这是数据闭环不造假的判据。
    """
    lim = max(1, min(int(limit), 500))
    ms = max(1, int(min_snapshots))
    sql = ("SELECT * FROM v_benchmark "
           "WHERE COALESCE(views,0) > 0 AND COALESCE(snapshots,0) >= ?")
    args: List[Any] = [ms]
    if platform:
        sql += " AND platform = ?"
        args.append(platform)
    sql += " ORDER BY views DESC, likes DESC, shares DESC LIMIT ?"
    args.append(lim)
    try:
        return [dict(x) for x in conn.execute(sql, tuple(args)).fetchall()]
    except Exception:
        return []


def list_recycles(conn, *, limit: int = 50) -> List[Dict[str, Any]]:
    lim = max(1, min(int(limit), 500))
    try:
        return [dict(x) for x in conn.execute(
            "SELECT * FROM recycles ORDER BY created_at DESC LIMIT ?",
            (lim,)).fetchall()]
    except Exception:
        return []


def _snapshot_at(conn, project_id: str, platform: str) -> Optional[str]:
    r = _one(conn,
             "SELECT MAX(snapshot_at) AS s FROM publish_metrics "
             "WHERE project_id=? AND platform=?",
             (project_id, platform or ""))
    return (r or {}).get("s")


def _analyzed_from_source(src: Dict[str, Any], *, source_project_id: str,
                          views: int) -> Dict[str, Any]:
    """继承榜首拆解特征，生成新一轮的拆解记录输入。

    不重新 analyze（那是「拆解新素材」而非「对标再拆解」）；
    engine 如实标 benchmark_recycle，raw_excerpt 只存结构化大纲、不存第三方全文。
    """
    hook = src.get("hook_type") or ""
    emotion = src.get("emotion") or ""
    duration = src.get("duration_sec")
    reusable = src.get("reusable_template") or ""
    hook_text = src.get("hook_text") or ""
    parts = [
        "【对标再拆解 · 继承榜首特征】",
        f"来源项目：{source_project_id}（榜首播放 {views}）",
        f"钩子类型：{hook or '未标注'}",
        f"情绪基调：{emotion or '未标注'}",
        f"参考时长：{duration if duration is not None else '未标注'} 秒",
    ]
    # raw_excerpt 只存元信息与特征标签，绝不回存任何原文/原钩子句；
    # 原钩子保留在 hook_text 结构化字段中继承（拆解产物，非全文）。
    if hook_text:
        parts.append("原钩子：已继承至 hook_text 结构化字段")
    if reusable:
        parts.append(f"可复用模板：{reusable}")
    return {
        "source_platform": RECYCLE_SOURCE,
        "source_url": "",                 # 不抓链接、不解析平台
        "input_kind": "outline",
        "raw_excerpt": "\n".join(parts)[:2000],
        "hook_type": hook,
        "hook_text": hook_text,
        "structure_json": src.get("structure_json") or {},
        "pacing_json": src.get("pacing_json") or {},
        "emotion": emotion,
        "keywords_json": src.get("keywords_json") or {},
        "duration_sec": duration,
        "highlight_json": src.get("highlight_json") or {},
        "reusable_template": reusable,
        "engine": RECYCLE_SOURCE,
    }


def _create_project(conn, *, title: str, source_text: str,
                    base: Dict[str, Any]) -> str:
    """沿用 projects 路由同款 INSERT 列（不引入新引擎/新界面）。"""
    pid = str(uuid.uuid4())
    conn.execute(
        """INSERT INTO projects(id, title, douyin_url, source_text, rewritten_text,
               titles_json, topics_json, video_type, persona, language,
               voice_id, avatar_id, source_audio, created_at, updated_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (pid, title or "未命名项目", "", source_text, "", "[]", "[]",
         base.get("video_type") or "老板口播",
         base.get("persona") or "智能",
         base.get("language") or "中文",
         base.get("voice_id"), base.get("avatar_id"),
         "", _now(), _now()))
    conn.commit()
    return pid


def recycle(conn, *, source_project_id: str, platform: str = "",
            min_snapshots: int = 1,
            title_prefix: str = "再生产") -> Dict[str, Any]:
    """执行一次「对标榜首 → 再拆解 → 下一轮生产起点」。

    返回新项目 / 新拆解 / 来源快照；幂等命中时返回 already_recycled=True
    且复用原记录，不重复建项目。所有失败以 LookupError / ValueError 上抛，
    由路由转 404 / 400，绝不静默造数据。
    """
    spid = (source_project_id or "").strip()
    if not spid:
        raise ValueError("missing source_project_id")
    ms = max(1, int(min_snapshots))

    # 1) 源项目必须真实存在
    proj = _one(conn, "SELECT * FROM projects WHERE id=?", (spid,))
    if not proj:
        raise LookupError("源项目不存在")
    if not (proj.get("inspiration_id") or ""):
        raise LookupError("源项目未回连拆解基准，无法再拆解")

    # 2) 必须是有真实效果快照的榜首（不造榜首）
    row = None
    for cand in leaderboard(conn, min_snapshots=ms,
                            platform=platform, limit=500):
        if cand.get("project_id") == spid:
            row = cand
            break
    if not row:
        raise LookupError("该源项目不在真实对标榜内（无效果快照或未达快照阈值）")

    plat = row.get("platform") or ""
    snap = _snapshot_at(conn, spid, plat)
    dedupe_key = "|".join((spid, plat, snap or "none"))

    # 3) 幂等：同一批快照只回收一次
    existing = _one(conn, "SELECT * FROM recycles WHERE dedupe_key=?",
                    (dedupe_key,))
    if existing:
        return {"already_recycled": True, "record": existing,
                "new_project_id": existing["new_project_id"],
                "new_inspiration_id": existing["new_inspiration_id"],
                "dedupe_key": dedupe_key,
                "note": "同一批效果快照已回收过，复用原记录（未重复建项目）"}

    # 4) 源拆解必须真实存在（继承特征，不凭空生成）
    src_iid = row.get("inspiration_id") or proj.get("inspiration_id")
    src = inspiration_store.get(conn, src_iid) if src_iid else None
    if not src:
        raise LookupError("榜首拆解记录不存在")

    analyzed = _analyzed_from_source(
        src, source_project_id=spid, views=int(row.get("views") or 0))

    # 5) 下一轮生产起点：可复用模板 > 原钩子 > 结构化大纲
    seed = (analyzed["reusable_template"] or analyzed["hook_text"]
            or analyzed["raw_excerpt"]).strip()
    if not seed:
        raise LookupError("榜首拆解无可复用内容，无法生成生产起点")

    src_title = (proj.get("title") or "未命名项目").strip()
    new_title = f"{title_prefix} · {src_title}"[:120]

    # 6) 建新项目 → 复用 inspiration_store.create 自动回连 inspiration_id
    new_pid = _create_project(conn, title=new_title, source_text=seed,
                              base=proj)
    new_insp = inspiration_store.create(conn, analyzed=analyzed,
                                        project_id=new_pid)

    # 7) 落回收记录（可追溯 + 去重）
    rid = uuid.uuid4().hex
    conn.execute(
        """INSERT INTO recycles(
             id, source_inspiration_id, source_project_id, platform,
             score_views, score_likes, score_shares, score_snapshots,
             snapshot_at, new_inspiration_id, new_project_id,
             hook_type, emotion, ref_duration, reusable_template,
             dedupe_key, created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (rid, src_iid, spid, plat,
         int(row.get("views") or 0), int(row.get("likes") or 0),
         int(row.get("shares") or 0), int(row.get("snapshots") or 0),
         snap, new_insp["id"], new_pid,
         analyzed["hook_type"], analyzed["emotion"], analyzed["duration_sec"],
         analyzed["reusable_template"], dedupe_key, _now()))
    conn.commit()

    return {
        "already_recycled": False,
        "record": _one(conn, "SELECT * FROM recycles WHERE id=?", (rid,)),
        "new_project_id": new_pid,
        "new_inspiration_id": new_insp["id"],
        "new_title": new_title,
        "seed_kind": ("reusable_template" if analyzed["reusable_template"]
                      else "hook_text" if analyzed["hook_text"]
                      else "outline"),
        "source": {"inspiration_id": src_iid, "project_id": spid,
                   "platform": plat, "views": int(row.get("views") or 0),
                   "likes": int(row.get("likes") or 0),
                   "shares": int(row.get("shares") or 0),
                   "snapshots": int(row.get("snapshots") or 0),
                   "snapshot_at": snap,
                   "hook_type": analyzed["hook_type"],
                   "emotion": analyzed["emotion"]},
        "dedupe_key": dedupe_key,
        "note": "已生成下一轮生产起点；新项目可直接继续走 8-stage 工作流",
    }
