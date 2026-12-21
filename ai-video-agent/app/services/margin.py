"""毛利看板：已确认收入 − 已消耗成本，单条口径与累计口径一次算清。

口径（owner 2026-12-18，按成片时长计费后统一）：
- 收入只认「买家真付过的钱」：orders.status='paid' 且 product_type≠'license'
  （买断授权是另一条商品线，不混进积分毛利）。
- 成本只认「真出过片的部分」：优先用 cloud_lipsync_costs 里的真实云账单
  （毫元），没有账单明细时按「已出片真实秒数 ÷ 60 × 档位每分钟成本」估算，
  并在返回里标明用的是哪一种（cost_source），不静默混算。
- 单位经济按秒表达：每秒实收 = 每分钟积分 ÷ 60 ÷ 兑换比例；每秒成本取自
  档位配置；毛利率随时长恒定，不因成片长短漂移。
- 未消耗积分是「预收款」不是利润，单独一行提示，不并进毛利。
"""
from __future__ import annotations

import sqlite3


def _int(value) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _unit_revenue_cents(points: int, rate: int) -> int:
    """积分 → 实收（分）：积分 ÷ 比例 元，四舍五入到分。"""
    if rate <= 0:
        return 0
    return int(round(points * 100 / rate))


def overview(conn: sqlite3.Connection, rate: int) -> dict:
    rate = rate if rate and rate > 0 else 10

    row = conn.execute(
        "SELECT COALESCE(SUM(total_amount_cents),0), COALESCE(SUM(points),0) "
        "FROM orders WHERE status='paid' "
        "AND COALESCE(product_type,'credits') <> 'license'").fetchone()
    paid_cents, paid_points = _int(row[0]), _int(row[1])

    # 出片口径：条数 + 真实秒数 + 实扣积分，全部来自成功结算的预扣单。
    stats = {r["code"]: r for r in conn.execute(
        "SELECT tier_code AS code, COUNT(*) AS n, COALESCE(SUM(seconds),0) AS secs, "
        "COALESCE(SUM(points_cost),0) AS pts FROM reservations "
        "WHERE status='succeeded' GROUP BY tier_code")}
    # 真实云账单：cloud_lipsync_costs 只有 job_id，按 job 的档位归集。
    # 台账里的 job_id 可能是 job id 的前缀（长 id 截断过），所以用前缀匹配，
    # 完整 id 时等价于等值匹配，历史短 id 也能归到档位。
    actual_milli = {r[0]: _int(r[1]) for r in conn.execute(
        "SELECT COALESCE(j.tier_code,''), COALESCE(SUM(c.cost_milli_cny),0) "
        "FROM cloud_lipsync_costs c LEFT JOIN jobs j ON j.id LIKE c.job_id || '%' "
        "GROUP BY COALESCE(j.tier_code,'')")}

    items, est_total, act_total, gen_total, used_total, secs_total = [], 0, 0, 0, 0, 0.0
    for tier in conn.execute(
            "SELECT code, name, enabled, model_cost_cents, unit_price_cents, point_cost, "
            "points_per_minute FROM sale_tiers ORDER BY sort_order, code").fetchall():
        code = tier["code"]
        stat = stats.get(code)
        n = _int(stat["n"]) if stat else 0
        seconds = float(stat["secs"] or 0) if stat else 0.0
        consumed = _int(stat["pts"]) if stat else 0
        cost_pm = _int(tier["model_cost_cents"])
        ppm = _int(tier["points_per_minute"]) or _int(tier["point_cost"])
        # 每秒口径：卖的时候一句话说得清（一秒多少分钱），后台也按这个看毛利
        rev_sec = int(round(ppm * 100 / 60.0 / rate)) if rate > 0 else 0
        cost_sec = int(round(cost_pm / 60.0))
        gross_sec = rev_sec - cost_sec
        act = int(round(actual_milli.get(code, 0) / 10))
        # 没有真实账单时：有秒数按秒估，老数据（无秒数）退回「条数 × 每分钟成本」
        est = int(round(seconds / 60.0 * cost_pm)) if seconds > 0 else n * cost_pm
        cost_cents = act if act > 0 else est
        revenue_cents = _unit_revenue_cents(consumed, rate) if consumed else \
            (int(round(seconds * rev_sec)) if seconds > 0 else n * rev_sec * 60)
        est_total += est
        act_total += act
        gen_total += n
        used_total += consumed
        secs_total += seconds
        items.append({
            "code": code,
            "name": tier["name"],
            "enabled": bool(tier["enabled"]),
            "points_per_minute": ppm,
            "unit_price_cents": _int(tier["unit_price_cents"]),
            "cost_per_second_cents": cost_sec,
            "revenue_per_second_cents": rev_sec,
            "gross_per_second_cents": gross_sec,
            "margin_pct": round(gross_sec / rev_sec * 100, 1) if rev_sec else None,
            "generations": n,
            "seconds": round(seconds, 1),
            "consumed_points": consumed,
            "cost_cents": cost_cents,
            "revenue_cents": revenue_cents,
            "gross_cents": revenue_cents - cost_cents,
        })

    wallets = _int(conn.execute("SELECT COALESCE(SUM(balance),0) FROM points_wallets").fetchone()[0])
    cost_cents = act_total if act_total > 0 else est_total
    gross = paid_cents - cost_cents
    return {
        "rate": rate,
        "summary": {
            "revenue_cents": paid_cents,
            "paid_points": paid_points,
            "generations": gen_total,
            "seconds": round(secs_total, 1),
            "consumed_points": used_total,
            "cost_cents": cost_cents,
            "cost_actual_cents": act_total,
            "cost_estimate_cents": est_total,
            "cost_source": "actual" if act_total > 0 else "estimate",
            "gross_cents": gross,
            "margin_pct": round(gross / paid_cents * 100, 1) if paid_cents else None,
            "unconsumed_points": wallets,
            "unconsumed_cents": _unit_revenue_cents(wallets, rate),
        },
        "tiers": items,
    }
