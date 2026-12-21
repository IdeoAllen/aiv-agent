"""按条售卖：生成链路扣条/退回/拒付 单测（TR-3.1 ~ TR-3.3，含 AC-10 已由 test_credits 覆盖）。"""
import os
import sys
import tempfile
import time
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_tmp = tempfile.mkdtemp(prefix="test-credits-charge-")
os.environ["AIV_DATA_DIR"] = _tmp
os.environ["AIV_MULTI_USER"] = "1"
os.environ["AIV_CREDITS_INITIAL"] = "0"

from fastapi.testclient import TestClient  # noqa: E402
from app import credits, db, identity  # noqa: E402
from app.main import app  # noqa: E402
from app.services.scheduler import Scheduler  # noqa: E402


def _seed_user_project(conn):
    uid = uuid.uuid4().hex
    conn.execute(
        "INSERT INTO users(id, channel, account, nickname, created_at, last_login_at) "
        "VALUES (?, 'account', ?, ?, ?, ?)",
        (uid, uid, uid, "2026-01-01T00:00:00+00:00", "2026-01-01T00:00:00+00:00"))
    pid = "proj_" + uid[:8]
    conn.execute(
        "INSERT INTO projects(id, title, source_text, created_at, updated_at, owner_user_id) "
        "VALUES (?,?,?,?,?,?)",
        (pid, "t", "src", "2026-01-01", "2026-01-01", uid))
    conn.commit()
    return uid, pid


class _Rec:
    def __init__(self, fail):
        self.fail = fail
        self.calls = []

    def emit(self, e):
        pass

    def executor(self, ctx, decision):
        stage = decision["stage"]
        self.calls.append(stage)
        if self.fail and stage == "asr":
            raise RuntimeError("boom asr")
        return {"files": {stage: "/x"}, "metadata": {}, "payload": {"v": 1}}


def _run(conn, uid, pid, fail):
    identity.bind(uid)
    # 复刻 jobs.start_run：请求线程预扣 1 条，再把 charged_for 交给 scheduler。
    ok = credits.try_consume(conn, uid, 1)
    assert ok, "precondition: balance must be >= 1 for this test"
    rec = _Rec(fail=fail)
    s = Scheduler(conn, emit=rec.emit, executor=rec.executor,
                  sleep=lambda _: None, key_configured=True, step_ms=0)
    s.run_project(pid, mode="normal", charged_for=uid)
    for _ in range(400):
        rows = conn.execute(
            "SELECT state FROM jobs WHERE project_id=?", (pid,)).fetchall()
        if rows and all(r["state"] in ("succeeded", "failed") for r in rows):
            break
        time.sleep(0.01)
    return rec


class TestCharge(unittest.TestCase):
    def setUp(self):
        self.conn = db.init()
        self.uid, self.pid = _seed_user_project(self.conn)
        # 本文件按「零余额」场景断言：建 0 积分钱包，压掉新用户赠送。
        self.conn.execute(
            "INSERT INTO points_wallets(user_id, balance, updated_at) "
            "VALUES (?, 0, datetime('now')) ON CONFLICT(user_id) DO UPDATE SET balance=0",
            (self.uid,))
        self.conn.commit()

    def _grant(self, n):
        code = credits.issue_codes(self.conn, value=n, count=1)[0]
        credits.redeem(self.conn, self.uid, code)

    def _wait_balance(self, expected, tries=400):
        # 轮询余额：给 scheduler _run_chain 的 finally（退款提交）留时间，消除竞态。
        for _ in range(tries):
            if credits.get_balance(self.conn, self.uid) == expected:
                return True
            time.sleep(0.01)
        rows = self.conn.execute(
            "SELECT stage, state, error_code FROM jobs WHERE project_id=? ORDER BY rowid",
            (self.pid,)).fetchall()
        print("DIAG balance=", credits.get_balance(self.conn, self.uid),
              "expected=", expected,
              [(r["stage"], r["state"], r["error_code"]) for r in rows])
        return False

    def test_success_deducts_one(self):
        self._grant(1)  # balance 1
        _run(self.conn, self.uid, self.pid, fail=False)
        self.assertTrue(self._wait_balance(0))  # 成功出片 → 扣 1

    def test_failure_refunds(self):
        self._grant(1)  # balance 1
        _run(self.conn, self.uid, self.pid, fail=True)  # asr 失败
        self.assertTrue(self._wait_balance(1))  # 失败 → 退回

    def test_zero_balance_refused_via_http(self):
        client = TestClient(app)
        username = "z" + uuid.uuid4().hex[:10]
        client.post("/api/auth/register-account", json={
            "username": username, "password": "TestPass12345", "confirm": "TestPass12345"})
        tok = client.post("/api/auth/login-account", json={
            "username": username, "password": "TestPass12345"}).json()["token"]
        headers = {"Authorization": f"Bearer {tok}"}
        uid = client.get("/api/auth/me", headers=headers).json()["user"]["id"]
        self.conn.execute(
            "INSERT INTO points_wallets(user_id, balance, updated_at) "
            "VALUES (?, 0, datetime('now')) ON CONFLICT(user_id) DO UPDATE SET balance=0",
            (uid,))
        self.conn.commit()
        pid = "pp_" + uid[:6]
        self.conn.execute(
            "INSERT INTO projects(id,title,source_text,created_at,updated_at,owner_user_id) "
            "VALUES (?,?,?,?,?,?)",
            (pid, "t", "s", "2026-01-01", "2026-01-01", uid))
        self.conn.commit()
        # 余额 0 → 当场拦下并给出去充值指引，不再「先做后付」、不产生待支付单
        r = client.post("/api/jobs", json={"project_id": pid, "mode": "normal"},
                        headers=headers)
        self.assertEqual(r.status_code, 402)
        self.assertIn("积分不足", r.json()["detail"])
        self.assertIn("请先充值", r.json()["detail"])
        self.assertEqual(credits.get_balance(self.conn, uid), 0)
        pending = self.conn.execute(
            "SELECT COUNT(*) c FROM unpaid_outputs WHERE project_id=? AND state='pending'",
            (pid,)).fetchone()
        self.assertEqual(pending["c"], 0)


if __name__ == "__main__":
    unittest.main()
