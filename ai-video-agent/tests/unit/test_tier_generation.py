"""分档生成链路：下架拦截、扣费凭据传递、成功结算与失败原路退款。"""
import os
import sys
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_tmp = tempfile.mkdtemp(prefix="test-tier-generation-")
os.environ["AIV_DATA_DIR"] = _tmp
os.environ["AIV_MULTI_USER"] = "1"
os.environ["AIV_CREDITS_INITIAL"] = "0"

from fastapi.testclient import TestClient  # noqa: E402
from app import db, identity  # noqa: E402
from app.main import app  # noqa: E402
from app.services import points, sale_tiers  # noqa: E402
from app.services.scheduler import Scheduler  # noqa: E402


def _grant(conn, uid, amount):
    conn.execute(
        "INSERT INTO points_wallets(user_id, balance, updated_at) VALUES (?, 0, datetime('now')) "
        "ON CONFLICT(user_id) DO UPDATE SET balance=0", (uid,))
    conn.commit()
    points.credit(conn, uid, amount, "adjust", "admin", uuid.uuid4().hex, "测试充值")


def _points(conn, uid):
    return points.balance(conn, uid)


def _login(client):
    account = "u" + uuid.uuid4().hex[:12]
    client.post("/api/auth/register-account", json={
        "username": account, "password": "TestPass12345", "confirm": "TestPass12345"})
    token = client.post("/api/auth/login-account", json={
        "username": account, "password": "TestPass12345"}).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    uid = client.get("/api/auth/me", headers=headers).json()["user"]["id"]
    return headers, uid


def _project(conn, uid):
    pid = "p" + uuid.uuid4().hex[:12]
    conn.execute(
        "INSERT INTO projects(id,title,source_text,created_at,updated_at,owner_user_id) "
        "VALUES (?,?,?,?,?,?)", (pid, "t", "s", "2026-01-01", "2026-01-01", uid))
    conn.commit()
    return pid


class _Executor:
    def __init__(self, fail=False):
        self.fail = fail

    def __call__(self, ctx, decision):
        if self.fail and ctx["stage"] == "asr":
            raise RuntimeError("expected test failure")
        return {"files": {}, "metadata": {}, "payload": {}}


class TestTierGeneration(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.headers, self.uid = _login(self.client)
        self.conn = db.init()
        self.conn.execute("UPDATE sale_tiers SET enabled=CASE code WHEN 'ordinary' THEN 1 ELSE 0 END")
        self.conn.commit()

    def test_desktop_disabled_tier_rejected_even_with_balance(self):
        pid = _project(self.conn, self.uid)
        _grant(self.conn, self.uid, 300)
        r = self.client.post("/api/jobs", headers=self.headers,
                             json={"project_id": pid, "tier_code": "enhanced"})
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(_points(self.conn, self.uid), 300)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) c FROM jobs WHERE project_id=?", (pid,)).fetchone()["c"], 0)

    def test_mobile_disabled_tier_rejected_even_with_balance(self):
        good = '[{"title":"t","script":"s"}]'
        with patch("app.services.mobile_drafts._llm_text", return_value=good):
            r = self.client.post("/api/mobile/batches", headers=self.headers,
                                 json={"source": "test", "count": 1})
        iid = r.json()["items"][0]["id"]
        _grant(self.conn, self.uid, 300)
        r = self.client.post(f"/api/mobile/items/{iid}/generate", headers=self.headers,
                             json={"tier_code": "enhanced"})
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(_points(self.conn, self.uid), 300)

    def _run_charge(self, fail):
        pid = _project(self.conn, self.uid)
        self.conn.execute("UPDATE sale_tiers SET enabled=1 WHERE code='enhanced'")
        self.conn.commit()
        tier = sale_tiers.get_tier(self.conn, "enhanced")
        # 按分钟标价后，一次生成先按预估下限 15 秒扣费
        cost = sale_tiers.cost_of(sale_tiers.points_per_minute(tier),
                                  sale_tiers.MIN_ESTIMATE_SECONDS)
        _grant(self.conn, self.uid, cost)
        charge = sale_tiers.reserve(self.conn, self.uid, "enhanced")
        self.assertIsNotNone(charge)
        identity.bind(self.uid)
        scheduler = Scheduler(self.conn, emit=lambda e: None,
                              executor=_Executor(fail=fail), sleep=lambda _: None,
                              key_configured=True, step_ms=0)
        # 本用例验证扣费结算，不验证云 Key 预检：显式放行预检后注入假 executor。
        with patch("app.services.scheduler._key_ok_for_stage", return_value=True):
            scheduler.run_project(pid, charge_ref=charge, tier_code="enhanced")
            expected = "refunded" if fail else "succeeded"
            for _ in range(400):
                row = self.conn.execute("SELECT status FROM reservations WHERE id=?",
                                        (charge,)).fetchone()
                if row["status"] == expected:
                    break
                time.sleep(0.01)
        self.assertEqual(row["status"], expected)
        job = self.conn.execute("SELECT tier_code, charge_id FROM jobs WHERE project_id=?",
                                (pid,)).fetchone()
        self.assertEqual(job["tier_code"], "enhanced")
        self.assertEqual(job["charge_id"], charge)
        self.assertEqual(_points(self.conn, self.uid), cost if fail else 0)

    def test_scheduler_failed_charge_refunds_original_trial(self):
        self._run_charge(fail=True)

    def test_scheduler_success_settles_charge_without_refund(self):
        self._run_charge(fail=False)


if __name__ == "__main__":
    unittest.main()
