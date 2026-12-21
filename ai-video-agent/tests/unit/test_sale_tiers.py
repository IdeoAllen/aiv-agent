"""三档售卖账册：积分单价、原子扣积分、失败原路退回、订单到账与上下架。"""
import os
import sys
import tempfile
import threading
import unittest
import uuid
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_tmp = tempfile.mkdtemp(prefix="test-sale-tiers-")
os.environ["AIV_DATA_DIR"] = _tmp
os.environ["AIV_CREDITS_INITIAL"] = "0"

from fastapi import HTTPException  # noqa: E402
from app import db  # noqa: E402
from app.services import points, sale_tiers  # noqa: E402


def _user(conn, account=None):
    uid = uuid.uuid4().hex
    account = account or uid
    conn.execute(
        "INSERT INTO users(id, channel, account, nickname, created_at, last_login_at) "
        "VALUES (?, 'account', ?, ?, '2026-01-01', '2026-01-01')",
        (uid, account, account))
    conn.execute(
        "INSERT INTO points_wallets(user_id, balance, updated_at) VALUES (?, 0, datetime('now'))",
        (uid,))
    conn.commit()
    return uid


class TestSaleTierLedger(unittest.TestCase):
    def setUp(self):
        self.conn = db.init()
        self.uid = _user(self.conn)

    def _grant(self, n):
        points.credit(self.conn, self.uid, n, "adjust", "admin", uuid.uuid4().hex, "测试充值")

    def _cost(self, code: str = "ordinary") -> int:
        """该档位按「预估下限 15 秒」下单时的实际扣费。"""
        tier = sale_tiers.get_tier(self.conn, code)
        return sale_tiers.cost_of(sale_tiers.points_per_minute(tier),
                                  sale_tiers.MIN_ESTIMATE_SECONDS)

    def test_default_tiers_and_safe_availability(self):
        rows = sale_tiers.list_tiers(self.conn, include_disabled=True)
        self.assertEqual([r["code"] for r in rows],
                         ["ordinary", "enhanced", "high_quality"])
        self.assertEqual([r["name"] for r in rows], ["标准", "增强", "专业"])
        self.assertEqual([r["enabled"] for r in rows], [True, False, False])
        # 官方定价：标准一秒一毛三 / 加强一秒一毛二 / 高品质一秒八毛
        # 等价于 78 / 72 / 480 积分每分钟（1 积分为 10 分）
        self.assertEqual([r["points_per_minute"] for r in rows], [78, 72, 480])
        # 一次 60 秒成片的价 = 每分钟积分（向上取整到分）
        self.assertEqual(
            [sale_tiers.cost_of(r["points_per_minute"], 60) for r in rows], [78, 72, 480])
        # 40 秒成片：5.2 元 / 4.8 元 / 32 元
        self.assertEqual(
            [sale_tiers.cost_of(r["points_per_minute"], 40) for r in rows], [52, 48, 320])
        self.assertEqual(len(sale_tiers.list_tiers(self.conn)), 1)
        with self.assertRaises(HTTPException) as ctx:
            sale_tiers.require_generatable(self.conn, "enhanced")
        self.assertEqual(ctx.exception.status_code, 409)

    def test_same_engine_tier_cannot_be_published(self):
        """增强档与在售标准档同一套引擎：上架只会多收钱、成片不变，必须拒绝。"""
        # 官方托管（saas）下标准档也走云唇形，和增强档同路；
        # 本地终身版标准档走本机管线，两档确实不同，不拦。
        with mock.patch("app.config.DEPLOY_MODE", "saas"):
            self.assertEqual(sale_tiers.engine_of("ordinary"), "dashscope")
            self.assertEqual(sale_tiers.engine_of("enhanced"), "dashscope")
            with self.assertRaises(HTTPException) as ctx:
                sale_tiers.update_tier(self.conn, "admin1", "enhanced", {"enabled": True})
            self.assertEqual(ctx.exception.status_code, 400)
            self.assertIn("同一套生成引擎", ctx.exception.detail)

    def test_reserve_debits_points_and_refund_restores_once(self):
        cost = self._cost()
        self._grant(cost + 20)
        first = sale_tiers.reserve(self.conn, self.uid, "ordinary")
        self.assertIsNotNone(first)
        self.assertEqual(points.balance(self.conn, self.uid), 20)

        self.assertTrue(sale_tiers.refund(self.conn, first))
        self.assertFalse(sale_tiers.refund(self.conn, first))
        self.assertEqual(points.balance(self.conn, self.uid), cost + 20)

        second = sale_tiers.reserve(self.conn, self.uid, "ordinary")
        self.assertTrue(sale_tiers.settle(self.conn, second))
        self.assertFalse(sale_tiers.refund(self.conn, second))
        self.assertEqual(points.balance(self.conn, self.uid), 20)

        reasons = [x["reason"] for x in points.ledger(self.conn, self.uid)]
        self.assertEqual(reasons.count("consume"), 2)
        self.assertEqual(reasons.count("refund"), 1)

    def test_settle_charges_real_seconds_and_only_moves_delta(self):
        """按成片真实秒数结算：先按预估扣，成片长了补差、短了退回，重复结算不动账。"""
        ppm = sale_tiers.points_per_minute(sale_tiers.get_tier(self.conn, "ordinary"))
        self._grant(2000)
        long_ref = sale_tiers.reserve(self.conn, self.uid, "ordinary", 15)
        self.assertEqual(points.balance(self.conn, self.uid),
                         2000 - sale_tiers.cost_of(ppm, 15))
        self.assertTrue(sale_tiers.settle(self.conn, long_ref, 41.2))
        final = sale_tiers.cost_of(ppm, 41.2)
        self.assertEqual(points.balance(self.conn, self.uid), 2000 - final)
        row = self.conn.execute(
            "SELECT status, seconds, points_cost FROM reservations WHERE id=?",
            (long_ref,)).fetchone()
        self.assertEqual(row["status"], "succeeded")
        self.assertAlmostEqual(float(row["seconds"]), 41.2, places=2)
        self.assertEqual(int(row["points_cost"]), final)
        self.assertFalse(sale_tiers.settle(self.conn, long_ref, 41.2))
        self.assertEqual(points.balance(self.conn, self.uid), 2000 - final)

        short_ref = sale_tiers.reserve(self.conn, self.uid, "ordinary", 60)
        before = points.balance(self.conn, self.uid)
        self.assertTrue(sale_tiers.settle(self.conn, short_ref, 20))
        self.assertEqual(points.balance(self.conn, self.uid),
                         before + sale_tiers.cost_of(ppm, 60) - sale_tiers.cost_of(ppm, 20))

    def test_insufficient_points_returns_none_without_change(self):
        short = self._cost() - 1
        self._grant(short)
        self.assertIsNone(sale_tiers.reserve(self.conn, self.uid, "ordinary"))
        self.assertEqual(points.balance(self.conn, self.uid), short)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) c FROM reservations WHERE user_id=?", (self.uid,)).fetchone()["c"], 0)

    def test_concurrent_reservation_never_overdraws(self):
        self._grant(self._cost())
        results = []

        def worker():
            c = db.connect()
            try:
                results.append(sale_tiers.reserve(c, self.uid, "ordinary"))
            finally:
                c.close()

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sum(x is not None for x in results), 1)
        self.assertEqual(points.balance(self.conn, self.uid), 0)

    def test_cost_bands_are_enforced(self):
        for code, invalid in (("ordinary", 500), ("enhanced", 479),
                              ("enhanced", 1001), ("high_quality", 2000)):
            with self.subTest(code=code, invalid=invalid):
                with self.assertRaises(HTTPException):
                    sale_tiers.update_tier(self.conn, "admin1", code,
                                           {"model_cost_cents": invalid})

    def test_point_cost_must_be_positive_integer(self):
        official = int(sale_tiers.get_tier(self.conn, "ordinary")["point_cost"])
        with self.assertRaises(HTTPException):
            sale_tiers.update_tier(self.conn, "admin1", "ordinary", {"point_cost": 0})
        tier = sale_tiers.update_tier(self.conn, "admin1", "ordinary",
                                      {"point_cost": official + 10})
        self.assertEqual(tier["point_cost"], official + 10)
        sale_tiers.update_tier(self.conn, "admin1", "ordinary",
                               {"point_cost": official})

    def test_verified_order_credits_points_once(self):
        oid = uuid.uuid4().hex
        self.conn.execute(
            "INSERT INTO orders(id,user_id,tier_code,package_id,credit_count,validity_days,"
            "quantity,unit_price_cents,total_amount_cents,status,payment_provider,created_at,"
            "points) VALUES (?,?,?,?,0,0,1,20000,20000,'pending','wechat','2026-01-01',2000)",
            (oid, self.uid, "ordinary", None))
        self.conn.commit()
        self.assertTrue(sale_tiers.fulfill_paid_order(self.conn, oid, "event-1", "txn-1"))
        self.assertEqual(points.balance(self.conn, self.uid), 2000)
        # 重复回调 / 换事件号都不得重复到账
        self.assertFalse(sale_tiers.fulfill_paid_order(self.conn, oid, "event-1", "txn-1"))
        self.assertFalse(sale_tiers.fulfill_paid_order(self.conn, oid, "event-2", "txn-1"))
        self.assertEqual(points.balance(self.conn, self.uid), 2000)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) c FROM points_ledger WHERE reason='recharge' AND ref_id=?",
            (oid,)).fetchone()["c"], 1)

    def test_model_route_is_real_and_unvalidated_model_cannot_be_sold(self):
        self.assertEqual(sale_tiers.avatar_route("ordinary"), {})
        self.assertEqual(sale_tiers.avatar_route("enhanced"),
                         {"manual_override": "cloud", "provider": "dashscope"})
        self.assertEqual(sale_tiers.avatar_route("high_quality"),
                         {"manual_override": "cloud", "provider": "omnihuman"})
        # 未配置火山 AK/SK 时高品质模型未就绪，不允许上架。
        with self.assertRaises(HTTPException) as ctx:
            sale_tiers.update_tier(self.conn, "admin1", "high_quality", {"enabled": True})
        self.assertEqual(ctx.exception.status_code, 400)
        self.assertIn("未就绪", ctx.exception.detail)
        self.assertFalse(sale_tiers.get_tier(self.conn, "high_quality")["enabled"])

    def test_disabled_tier_cannot_spend_existing_balance(self):
        cost = self._cost("enhanced")
        self._grant(cost + 150)
        with self.assertRaises(HTTPException):
            sale_tiers.reserve(self.conn, self.uid, "enhanced")
        self.assertEqual(points.balance(self.conn, self.uid), cost + 150)
        sale_tiers.update_tier(self.conn, "admin1", "enhanced", {"enabled": True})
        self.assertIsNotNone(sale_tiers.reserve(self.conn, self.uid, "enhanced"))
        self.assertEqual(points.balance(self.conn, self.uid), 150)

    def test_package_sells_fixed_points(self):
        package = sale_tiers.create_package(self.conn, "admin1", {
            "name": "2000 积分包", "point_amount": 2000, "price_cents": 20000})
        self.assertEqual(package["point_amount"], 2000)
        self.assertEqual(package["price_cents"], 20000)
        with self.assertRaises(HTTPException):
            sale_tiers.create_package(self.conn, "admin1", {
                "name": "坏套餐", "point_amount": 0, "price_cents": 100})
        updated = sale_tiers.update_package(self.conn, "admin1", package["id"],
                                            {"point_amount": 3000})
        self.assertEqual(updated["point_amount"], 3000)


if __name__ == "__main__":
    unittest.main()
