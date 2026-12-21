"""按条售卖：额度 + 兑换码 单测（ADR-0124 扩展，owner 2026-12-12）。

覆盖：初始额度、核销加减、无效/已用码拒绝、扣条原子性、失败退回、并发不超扣、用户隔离。
"""
import os
import sys
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_tmp = tempfile.mkdtemp(prefix="test-credits-")
os.environ["AIV_DATA_DIR"] = _tmp
os.environ["AIV_CREDITS_INITIAL"] = "0"   # 默认不送，测试里显式控制

from app import credits, db  # noqa: E402


def _new_user(conn, account: str) -> str:
    uid = uuid.uuid4().hex
    conn.execute(
        "INSERT INTO users(id, channel, account, nickname, created_at, last_login_at) "
        "VALUES (?, 'account', ?, ?, ?, ?)",
        (uid, account, account, "2026-01-01T00:00:00+00:00", "2026-01-01T00:00:00+00:00"))
    conn.commit()
    return uid


class TestCredits(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.conn = db.init()

    def test_01_initial_balance_zero(self):
        uid = _new_user(self.conn, f"u{int(time.time()*1000)}")
        self.assertEqual(credits.get_balance(self.conn, uid), 0)

    def test_02_initial_grant_once(self):
        # 临时调高初始值验证只发一次
        credits._INITIAL = 5
        try:
            uid = _new_user(self.conn, f"g{int(time.time()*1000)}")
            self.assertEqual(credits.get_balance(self.conn, uid), 5)
            self.assertEqual(credits.get_balance(self.conn, uid), 5)  # 再读不重复发
        finally:
            credits._INITIAL = 0

    def test_03_redeem_adds_value(self):
        uid = _new_user(self.conn, f"r{int(time.time()*1000)}")
        code = credits.issue_codes(self.conn, value=10, count=1)[0]
        before = credits.get_balance(self.conn, uid)
        r = credits.redeem(self.conn, uid, code)
        self.assertEqual(r["value"], 10)
        self.assertEqual(credits.get_balance(self.conn, uid), before + 10)
        # 已用码再次核销被拒，余额不变
        with self.assertRaises(Exception):
            credits.redeem(self.conn, uid, code)
        self.assertEqual(credits.get_balance(self.conn, uid), before + 10)

    def test_04_invalid_code_rejected(self):
        uid = _new_user(self.conn, f"i{int(time.time()*1000)}")
        before = credits.get_balance(self.conn, uid)
        for bad in ["", "AIV-XXXX", "NOT-A-CODE"]:
            with self.assertRaises(Exception):
                credits.redeem(self.conn, uid, bad)
        self.assertEqual(credits.get_balance(self.conn, uid), before)

    def test_05_consume_success_and_insufficient(self):
        uid = _new_user(self.conn, f"c{int(time.time()*1000)}")
        code = credits.issue_codes(self.conn, value=2, count=1)[0]
        credits.redeem(self.conn, uid, code)
        self.assertEqual(credits.get_balance(self.conn, uid), 2)
        self.assertTrue(credits.try_consume(self.conn, uid, 1))
        self.assertEqual(credits.get_balance(self.conn, uid), 1)
        self.assertTrue(credits.try_consume(self.conn, uid, 1))
        self.assertEqual(credits.get_balance(self.conn, uid), 0)
        # 余额不足：不扣、返回 False
        self.assertFalse(credits.try_consume(self.conn, uid, 1))
        self.assertEqual(credits.get_balance(self.conn, uid), 0)

    def test_06_refund(self):
        uid = _new_user(self.conn, f"f{int(time.time()*1000)}")
        code = credits.issue_codes(self.conn, value=1, count=1)[0]
        credits.redeem(self.conn, uid, code)
        credits.try_consume(self.conn, uid, 1)
        self.assertEqual(credits.get_balance(self.conn, uid), 0)
        credits.refund(self.conn, uid, 1)  # 模拟生成失败退回
        self.assertEqual(credits.get_balance(self.conn, uid), 1)

    def test_07_concurrent_no_over_consume(self):
        """AC-10：余额 1，两个线程并发扣，至多一个成功，余额不为负。"""
        uid = _new_user(self.conn, f"x{int(time.time()*1000)}")
        code = credits.issue_codes(self.conn, value=1, count=1)[0]
        credits.redeem(self.conn, uid, code)
        results = []

        def worker():
            c = db.connect()  # 每个线程独立连接，模拟多请求
            ok = credits.try_consume(c, uid, 1)
            results.append(ok)

        ts = [threading.Thread(target=worker) for _ in range(2)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.assertEqual(sum(1 for r in results if r), 1)
        self.assertEqual(credits.get_balance(self.conn, uid), 0)

    def test_08_user_isolation(self):
        a = _new_user(self.conn, f"a{int(time.time()*1000)}")
        b = _new_user(self.conn, f"b{int(time.time()*1000)}")
        code = credits.issue_codes(self.conn, value=7, count=1)[0]
        credits.redeem(self.conn, a, code)
        self.assertEqual(credits.get_balance(self.conn, a), 7)
        self.assertEqual(credits.get_balance(self.conn, b), 0)

    def test_09_admin_list_codes(self):
        codes = credits.issue_codes(self.conn, value=100, count=3, batch_id="batch-test")
        self.assertEqual(len(codes), 3)
        rows = credits.list_codes(self.conn, status="unused", batch_id="batch-test")
        self.assertEqual(len(rows), 3)
        self.assertTrue(all(r["status"] == "unused" for r in rows))


if __name__ == "__main__":
    unittest.main()
