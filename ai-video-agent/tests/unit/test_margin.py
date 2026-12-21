"""毛利看板：单条经济与累计口径（已确认收入 − 已消耗成本）。"""
import os
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_tmp = tempfile.mkdtemp(prefix="test-margin-")
os.environ["AIV_DATA_DIR"] = _tmp

from app import db  # noqa: E402
from app.services import margin, points  # noqa: E402


def _user(conn):
    uid = uuid.uuid4().hex
    conn.execute(
        "INSERT INTO users(id, channel, account, nickname, created_at, last_login_at) "
        "VALUES (?, 'account', ?, ?, '2026-01-01', '2026-01-01')", (uid, uid, uid))
    conn.execute(
        "INSERT INTO points_wallets(user_id, balance, updated_at) VALUES (?, 500, datetime('now'))",
        (uid,))
    conn.commit()
    return uid


def _order(conn, uid, status, cents, pts, product_type="credits"):
    oid = uuid.uuid4().hex
    conn.execute(
        "INSERT INTO orders(id, user_id, tier_code, package_id, credit_count, validity_days, "
        "quantity, unit_price_cents, total_amount_cents, status, payment_provider, created_at, "
        "points, product_type) VALUES (?,?,?,?,0,0,1,?,?,?,?,?,?,?)",
        (oid, uid, "ordinary", None, cents, cents, status, "wechat", "2026-12-17", pts,
         product_type))
    conn.commit()
    return oid


class TestMargin(unittest.TestCase):
    def setUp(self):
        self.conn = db.init()
        # 各用例共用同一个库：先清干净，避免上一条用例的出片记录串味
        for table in ("reservations", "cloud_lipsync_costs", "jobs", "orders",
                      "points_wallets"):
            self.conn.execute(f"DELETE FROM {table}")
        self.conn.commit()
        self.uid = _user(self.conn)

    def test_unit_economics_follow_points_per_minute_and_rate(self):
        data = margin.overview(self.conn, 10)
        tier = {t["code"]: t for t in data["tiers"]}["ordinary"]
        # 标准档：一秒一毛三（13 分），成本一秒八分（8 分），毛利 5 分（38.5%）
        self.assertEqual(tier["revenue_per_second_cents"], 13)
        self.assertEqual(tier["cost_per_second_cents"], 8)
        self.assertEqual(tier["gross_per_second_cents"], 5)
        self.assertEqual(tier["margin_pct"], 38.5)

    def test_rate_change_moves_revenue_without_touching_cost(self):
        data = margin.overview(self.conn, 20)  # 1 元 = 20 积分：每秒实收腰斩
        tier = {t["code"]: t for t in data["tiers"]}["ordinary"]
        self.assertEqual(data["rate"], 20)
        self.assertEqual(tier["revenue_per_second_cents"], 6)
        self.assertEqual(tier["gross_per_second_cents"], -2)

    def test_revenue_counts_paid_credits_only_and_cost_prefers_real_bill(self):
        _order(self.conn, self.uid, "paid", 20000, 2000)
        _order(self.conn, self.uid, "pending", 20000, 2000)
        _order(self.conn, self.uid, "paid", 9900, 990, product_type="license")
        # 一条成功出片 + 一条失败退款，不产生成本
        self.conn.execute(
            "INSERT INTO reservations(id, user_id, tier_code, status, created_at, points_cost) "
            "VALUES (?,?,?,?,?,?)",
            (uuid.uuid4().hex, self.uid, "ordinary", "succeeded", "2026-12-17", 80))
        self.conn.execute(
            "INSERT INTO reservations(id, user_id, tier_code, status, created_at, points_cost) "
            "VALUES (?,?,?,?,?,?)",
            (uuid.uuid4().hex, self.uid, "ordinary", "refunded", "2026-12-17", 80))
        job = uuid.uuid4().hex
        self.conn.execute(
            "INSERT INTO jobs(id, project_id, stage, state, tier_code) VALUES (?,?,?,?,?)",
            (job, "p1", "avatar", "succeeded", "ordinary"))
        self.conn.execute(
            "INSERT INTO cloud_lipsync_costs(id, job_id, provider, duration_ms, cost_milli_cny, "
            "billing_day, created_at) VALUES (?,?,?,?,?,?,?)",
            (uuid.uuid4().hex, job, "dashscope", 12000, 960, "2026-12-17", "2026-12-17"))
        self.conn.commit()

        data = margin.overview(self.conn, 10)
        s = data["summary"]
        self.assertEqual(s["revenue_cents"], 20000)      # 未付款与买断都不算收入
        self.assertEqual(s["generations"], 1)            # 退款那条不算出片
        self.assertEqual(s["cost_source"], "actual")
        self.assertEqual(s["cost_cents"], 96)            # 真实账单 960 毫元
        self.assertEqual(s["gross_cents"], 20000 - 96)
        self.assertEqual(s["unconsumed_points"], 500)

    def test_estimate_used_when_no_cloud_bill(self):
        self.conn.execute(
            "INSERT INTO reservations(id, user_id, tier_code, status, created_at, points_cost) "
            "VALUES (?,?,?,?,?,?)",
            (uuid.uuid4().hex, self.uid, "ordinary", "succeeded", "2026-12-17", 80))
        self.conn.commit()
        s = margin.overview(self.conn, 10)["summary"]
        self.assertEqual(s["cost_source"], "estimate")
        self.assertEqual(s["cost_cents"], 480)           # 1 条 × 60 秒成本 4.8 元

    def test_points_rate_defaults_to_ten(self):
        self.assertEqual(points.get_rate(self.conn), 10)


if __name__ == "__main__":
    unittest.main()
