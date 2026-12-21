"""MediaKit/百炼云唇形费用护栏：付费提交前的原子预估与预算阻断。"""
from __future__ import annotations

import math
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone

JOB_LIMIT_MILLI_CNY = 20_000     # 单条 20 元：百炼唇形 0.08 元/秒 ≈ 250 秒口播
DAILY_LIMIT_MILLI_CNY = 300_000  # 每日 300 元 ≈ 62 条标准档成片
# 高品质档即梦 OmniHuman 2.0 官方 0.5 元/秒：60 秒约 30 元，
# 沿用唇形档的单条上限会必然阻断，按档位单独给上限。
# 专业档已上架：单条 60 元（≈120 秒）、每日 600 元（≈20 条），够早期真实用量。
_JOB_LIMITS = {"omnihuman": 60_000}
_DAILY_LIMITS = {"omnihuman": 600_000}


class CloudBudgetError(RuntimeError):
    """预算不可用或超限；不可重试、不可降级为另一付费引擎或静态底片。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.retryable = False


def estimate_cost_milli(provider: str, duration_sec: float) -> int:
    """按较高口径预估：MediaKit 按开始分钟，百炼按开始秒。"""
    seconds = float(duration_sec)
    if not math.isfinite(seconds) or seconds <= 0:
        raise CloudBudgetError(
            "AUDIO_DURATION_UNKNOWN", "无法确认配音时长，已阻止云唇形付费调用")
    if provider == "mediakit":
        return math.ceil(seconds / 60) * 1000
    if provider == "dashscope":
        return math.ceil(seconds) * 80
    if provider == "omnihuman":
        return math.ceil(seconds) * 500
    raise ValueError(f"不支持的云唇形计费方: {provider}")


def _yuan(milli: int) -> str:
    return f"{milli / 1000:.3f}".rstrip("0").rstrip(".")


def _setting_milli(conn: sqlite3.Connection, key: str, default: int) -> int:
    """管理员在后台设置的单条/每日预算（毫元）；未设置时用代码默认。"""
    try:
        row = conn.execute(
            "SELECT value FROM app_settings WHERE key=?", (key,)).fetchone()
        if row and str(row[0]).strip():
            return max(1, int(float(row[0])))
    except sqlite3.Error:
        pass
    return default


def authorize(conn: sqlite3.Connection, job_id: str, provider: str,
              duration_sec: float, billing_day: str | None = None) -> dict:
    """原子检查并登记一次付费尝试；任一预算不足则不写台账、不允许提交。"""
    cost = estimate_cost_milli(provider, duration_sec)
    job_limit = _setting_milli(conn, "cloud_job_budget_milli",
                               _JOB_LIMITS.get(provider, JOB_LIMIT_MILLI_CNY))
    daily_limit = _setting_milli(conn, "cloud_daily_budget_milli",
                                 _DAILY_LIMITS.get(provider, DAILY_LIMIT_MILLI_CNY))
    day = billing_day or datetime.now(timezone(timedelta(hours=8))).date().isoformat()
    duration_ms = math.ceil(float(duration_sec) * 1000)
    try:
        conn.execute("BEGIN IMMEDIATE")
        job_spent = int(conn.execute(
            "SELECT COALESCE(SUM(cost_milli_cny),0) FROM cloud_lipsync_costs "
            "WHERE job_id=?", (job_id,)).fetchone()[0])
        if job_spent + cost > job_limit:
            conn.rollback()
            raise CloudBudgetError(
                "JOB_COST_LIMIT",
                f"单条云成本预算上限为 {_yuan(job_limit)} 元；"
                f"已预留 {_yuan(job_spent)} 元，本次预计 {_yuan(cost)} 元，"
                "已阻止付费调用，请缩短配音或联系管理员")
        day_spent = int(conn.execute(
            "SELECT COALESCE(SUM(cost_milli_cny),0) FROM cloud_lipsync_costs "
            "WHERE billing_day=?", (day,)).fetchone()[0])
        if day_spent + cost > daily_limit:
            conn.rollback()
            raise CloudBudgetError(
                "DAILY_BUDGET_EXCEEDED",
                f"全局云成本每日预算 {_yuan(daily_limit)} 元已不足；"
                f"今日已预留 {_yuan(day_spent)} 元，本次预计 {_yuan(cost)} 元，"
                "已阻止付费调用，请明日重试或联系管理员")
        row = {
            "id": uuid.uuid4().hex, "job_id": job_id, "provider": provider,
            "duration_ms": duration_ms, "cost_milli_cny": cost,
            "billing_day": day,
        }
        conn.execute(
            """INSERT INTO cloud_lipsync_costs(
                   id, job_id, provider, duration_ms, cost_milli_cny,
                   billing_day, created_at)
               VALUES (?,?,?,?,?,?,?)""",
            (row["id"], job_id, provider, duration_ms, cost, day,
             datetime.now(timezone.utc).isoformat(timespec="seconds")))
        conn.commit()
        return row
    except CloudBudgetError:
        raise
    except Exception:
        conn.rollback()
        raise


def authorize_for_audio(job_id: str, provider: str, audio_path: str) -> dict:
    """付费适配器入口护栏；台账不可用时 fail-closed，绝不静默放行。"""
    try:
        from adapters.cloud.lipsync_dashscope import _probe_audio
        from app import db
        duration = float((_probe_audio(audio_path) or {}).get("duration") or 0)
        conn = db.connect()
        try:
            db.migrate(conn)
            return authorize(conn, job_id or "unknown-job", provider, duration)
        finally:
            conn.close()
    except CloudBudgetError:
        raise
    except Exception as e:
        raise CloudBudgetError(
            "BUDGET_CHECK_FAILED",
            f"无法核验云唇形预算，已阻止付费调用：{type(e).__name__}: {str(e)[:160]}",
        ) from e
