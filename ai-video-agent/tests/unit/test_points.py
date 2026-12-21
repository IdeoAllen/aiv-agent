"""积分钱包：整数校验、余额不为负、流水幂等、并发扣减、汇率可改。"""
import os
import sys
import tempfile
import threading
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_tmp = tempfile.mkdtemp(prefix="test-points-")
os.environ["AIV_DATA_DIR"] = _tmp

from fastapi import HTTPException  # noqa: E402
from app import db  # noqa: E402
from app.services import points  # noqa: E402


def _user(conn):
    uid = uuid.uuid4().hex
    conn.execute(
        "INSERT INTO users(id, channel, account, nickname, created_at, last_login_at) "
        "VALUES (?, 'account', ?, ?, '2026-01-01', '2026-01-01')", (uid, uid, uid))
    conn.commit()
    return uid


class TestPointsWallet(unittest.TestCase):
    def setUp(self):
        self.conn = db.init()
        self.uid = _user(self.conn)

    def test_welcome_grant_is_once_and_positive_integer(self):
        first = points.balance(self.conn, self.uid)
        self.assertEqual(first, 400)  # 5 条 × 80 积分（标准档官方定价）
        self.assertIsInstance(first, int)
        self.assertEqual(points.balance(self.conn, self.uid), first)
        ledger = points.ledger(self.conn, self.uid)
        self.assertEqual([x["reason"] for x in ledger], ["welcome"])

    def test_credit_debit_write_ledger_with_running_balance(self):
        base = points.balance(self.conn, self.uid)
        points.credit(self.conn, self.uid, 1000, "recharge", "order", "o1", "充值")
        self.assertTrue(points.debit(self.conn, self.uid, 150, "consume", "reservation", "r1"))
        self.assertFalse(points.debit(self.conn, self.uid, 10 ** 9, "consume", "reservation", "r2"))
        self.assertEqual(points.balance(self.conn, self.uid), base + 850)
        rows = points.ledger(self.conn, self.uid)
        self.assertEqual([x["balance_after"] for x in rows],
                         [base + 850, base + 1000, base])
        self.assertEqual(rows[0]["reason_label"], "生成消费")

    def test_repeated_ref_is_idempotent(self):
        base = points.balance(self.conn, self.uid)
        points.credit(self.conn, self.uid, 500, "recharge", "order", "same", "到账")
        points.credit(self.conn, self.uid, 500, "recharge", "order", "same", "到账")
        self.assertEqual(points.balance(self.conn, self.uid), base + 500)
        self.assertTrue(points.debit(self.conn, self.uid, 50, "consume", "reservation", "c1"))
        self.assertTrue(points.debit(self.conn, self.uid, 50, "consume", "reservation", "c1"))
        self.assertEqual(points.balance(self.conn, self.uid), base + 450)

    def test_amount_must_be_positive_integer(self):
        for bad in (0, -1, 1.5, True, "10"):
            with self.subTest(bad=bad):
                with self.assertRaises(HTTPException):
                    points.credit(self.conn, self.uid, bad)
                with self.assertRaises(HTTPException):
                    points.debit(self.conn, self.uid, bad)

    def test_concurrent_debit_never_goes_negative(self):
        start = points.balance(self.conn, self.uid)
        results = []

        def worker():
            c = db.connect()
            try:
                results.append(points.debit(c, self.uid, 100, "consume", "reservation",
                                            uuid.uuid4().hex))
            finally:
                c.close()

        threads = [threading.Thread(target=worker) for _ in range(start // 100 + 3)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sum(results), start // 100)
        self.assertEqual(points.balance(self.conn, self.uid), start % 100)

    def test_rate_is_configurable_and_conversion_is_integer(self):
        self.assertEqual(points.get_rate(self.conn), 10)
        self.assertEqual(points.yuan_to_points(self.conn, 500), 50)
        self.assertEqual(points.yuan_to_points(self.conn, 1999), 199)
        points.set_rate(self.conn, 20)
        self.assertEqual(points.get_rate(self.conn), 20)
        self.assertEqual(points.yuan_to_points(self.conn, 500), 100)
        with self.assertRaises(HTTPException):
            points.set_rate(self.conn, 0)
        with self.assertRaises(HTTPException):
            points.set_rate(self.conn, 2.5)

    def test_admin_adjust_cannot_make_balance_negative(self):
        base = points.balance(self.conn, self.uid)
        self.assertEqual(points.adjust(self.conn, "admin1", self.uid, 80), base + 80)
        self.assertEqual(points.adjust(self.conn, "admin1", self.uid, -30), base + 50)
        with self.assertRaises(HTTPException):
            points.adjust(self.conn, "admin1", self.uid, -(base + 51))
        self.assertEqual(points.balance(self.conn, self.uid), base + 50)


if __name__ == "__main__":
    unittest.main()
