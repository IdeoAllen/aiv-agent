"""额度 HTTP 接口单测：多用户态 TestClient 走真实鉴权链路（TR-2.1 ~ TR-2.4）。"""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_tmp = tempfile.mkdtemp(prefix="test-credits-api-")
os.environ["AIV_DATA_DIR"] = _tmp
os.environ["AIV_MULTI_USER"] = "1"
os.environ["AIV_CREDITS_INITIAL"] = "0"
# 不设 AIV_CLOUD_REQUIRE_LICENSE → 只测登录鉴权，不引入授权码门禁

from fastapi.testclient import TestClient  # noqa: E402
from app import credits, db  # noqa: E402
from app.main import app  # noqa: E402


def _acc():
    return f"u{int(time.time()*1000)}_{os.getpid()}"


class TestCreditsAPI(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.username = _acc()
        r = self.client.post("/api/auth/register-account", json={
            "username": self.username, "password": "TestPass12345", "confirm": "TestPass12345"})
        self.assertEqual(r.status_code, 200)
        r2 = self.client.post("/api/auth/login-account", json={
            "username": self.username, "password": "TestPass12345"})
        self.assertEqual(r2.status_code, 200)
        self.token = r2.json()["token"]
        self.headers = {"Authorization": f"Bearer {self.token}"}

    def test_unauthenticated_401(self):
        # 全新 client（无登录 cookie / token）→ 必须 401
        fresh = TestClient(app)
        r = fresh.get("/api/credits")
        self.assertEqual(r.status_code, 401)

    def test_balance_query(self):
        r = self.client.get("/api/credits", headers=self.headers)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["balance"], 0)

    def test_redeem_flow(self):
        conn = db.connect()
        code = credits.issue_codes(conn, value=5, count=1)[0]
        # 核销 → 余额 +5
        r = self.client.post("/api/credits/redeem", json={"code": code}, headers=self.headers)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["value"], 5)
        self.assertEqual(r.json()["balance"], 5)
        # 查余额确认
        r2 = self.client.get("/api/credits", headers=self.headers)
        self.assertEqual(r2.json()["balance"], 5)
        # 已用码重复核销 → 400，余额不变
        r3 = self.client.post("/api/credits/redeem", json={"code": code}, headers=self.headers)
        self.assertEqual(r3.status_code, 400)
        self.assertEqual(self.client.get("/api/credits", headers=self.headers).json()["balance"], 5)
        # 无效码 → 400
        r4 = self.client.post("/api/credits/redeem", json={"code": "BAD-CODE"}, headers=self.headers)
        self.assertEqual(r4.status_code, 400)
        self.assertEqual(self.client.get("/api/credits", headers=self.headers).json()["balance"], 5)


if __name__ == "__main__":
    unittest.main()
