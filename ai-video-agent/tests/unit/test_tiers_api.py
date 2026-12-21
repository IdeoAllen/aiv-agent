"""三档用户/管理员 API：权限、价格成本、套餐、试用和支付 fail-closed。"""
import os
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_tmp = tempfile.mkdtemp(prefix="test-tiers-api-")
os.environ["AIV_DATA_DIR"] = _tmp
os.environ["AIV_MULTI_USER"] = "1"
os.environ["AIV_CREDITS_INITIAL"] = "0"
for key in list(os.environ):
    if key.startswith(("AIV_WECHAT_", "AIV_ALIPAY_")):
        os.environ.pop(key, None)

from fastapi.testclient import TestClient  # noqa: E402
from app import db  # noqa: E402
from app.main import app  # noqa: E402


def _login(client, account):
    client.post("/api/auth/register-account", json={
        "username": account, "password": "TestPass12345", "confirm": "TestPass12345"})
    r = client.post("/api/auth/login-account", json={
        "username": account, "password": "TestPass12345"})
    assert r.status_code == 200, r.text
    headers = {"Authorization": f"Bearer {r.json()['token']}"}
    me = client.get("/api/auth/me", headers=headers).json()["user"]
    return headers, me["id"]


class TestTierAPI(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.admin_headers, self.admin_uid = _login(
            self.client, "admin" + uuid.uuid4().hex[:8])
        self.user_headers, self.user_uid = _login(
            self.client, "user" + uuid.uuid4().hex[:8])
        conn = db.init()
        conn.execute("UPDATE users SET role='admin' WHERE id=?", (self.admin_uid,))
        conn.execute("UPDATE sale_tiers SET enabled=CASE code WHEN 'ordinary' THEN 1 ELSE 0 END")
        conn.execute("DELETE FROM sale_packages")
        conn.execute("DELETE FROM payment_events")
        conn.execute("DELETE FROM orders")
        conn.commit()

    def test_admin_permissions_prices_and_points_audit(self):
        self.assertEqual(self.client.get(
            "/api/admin/tiers", headers=self.user_headers).status_code, 403)
        r = self.client.get("/api/admin/tiers", headers=self.admin_headers)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn("model_cost_cents", r.json()["items"][0])
        self.assertEqual(r.json()["rate"], 10)

        r = self.client.patch("/api/admin/tiers/ordinary", headers=self.admin_headers,
                              json={"name": "标准", "model_cost_cents": 120,
                                    "unit_price_cents": 680, "point_cost": 68,
                                    "default_trial_count": 0, "enabled": True})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["tier"]["unit_price_cents"], 680)
        self.assertEqual(r.json()["tier"]["point_cost"], 68)

        before = self.client.get("/api/points", headers=self.user_headers).json()["points"]
        r = self.client.put(
            f"/api/admin/accounts/{self.user_uid}/points",
            headers=self.admin_headers, json={"delta": 600, "note": "线下收款"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["points"], before + 600)
        r = self.client.put(
            f"/api/admin/accounts/{self.user_uid}/points",
            headers=self.admin_headers, json={"delta": -100})
        self.assertEqual(r.json()["points"], before + 500)
        public = self.client.get("/api/tiers", headers=self.user_headers).json()["items"]
        self.assertNotIn("enhanced", [x["code"] for x in public])
        self.assertNotIn("model_cost_cents", public[0])
        me = self.client.get("/api/auth/me", headers=self.admin_headers).json()["user"]
        self.assertEqual(me["role"], "admin")

    def test_packages_are_global_and_priced_in_points(self):
        r = self.client.post("/api/admin/packages", headers=self.admin_headers, json={
            "name": "2000 积分包", "point_amount": 2000, "price_cents": 20000,
            "enabled": True})
        self.assertEqual(r.status_code, 200, r.text)
        package_id = r.json()["package"]["id"]
        public = self.client.get("/api/tiers", headers=self.user_headers).json()
        package = next(p for p in public["packages"] if p["id"] == package_id)
        self.assertEqual(package["point_amount"], 2000)
        self.assertEqual(package["price_cents"], 20000)
        # 积分充值套餐与档位无关：即使增强档下架也能充值
        self.assertNotIn("enhanced", [x["code"] for x in public["items"]])

    def test_unconfigured_payment_cannot_create_order_or_grant_points(self):
        r = self.client.post("/api/admin/packages", headers=self.admin_headers, json={
            "name": "普通 500 积分包", "point_amount": 500, "price_cents": 3990,
            "enabled": True})
        package_id = r.json()["package"]["id"]
        before = self.client.get("/api/tiers", headers=self.user_headers).json()["points"]
        r = self.client.post("/api/tiers/orders", headers=self.user_headers,
                             json={"package_id": package_id, "payment_provider": "wechat"})
        self.assertEqual(r.status_code, 503, r.text)
        self.assertIn("未配置", r.json()["detail"])
        after = self.client.get("/api/tiers", headers=self.user_headers).json()["points"]
        self.assertEqual(before, after)
        conn = db.init()
        self.assertEqual(conn.execute("SELECT COUNT(*) c FROM orders").fetchone()["c"], 0)

    def test_disabled_tier_rejects_single_and_package_order_before_payment(self):
        r = self.client.post("/api/tiers/orders", headers=self.user_headers,
                             json={"tier_code": "enhanced", "payment_provider": "wechat"})
        self.assertEqual(r.status_code, 409, r.text)
        r = self.client.post("/api/admin/packages", headers=self.admin_headers, json={
            "name": "普通 500 积分包", "point_amount": 500, "price_cents": 3990,
            "enabled": True})
        package_id = r.json()["package"]["id"]
        self.client.patch("/api/admin/tiers/ordinary", headers=self.admin_headers,
                          json={"enabled": False})
        r = self.client.post("/api/tiers/orders", headers=self.user_headers,
                             json={"package_id": package_id, "payment_provider": "wechat"})
        self.assertEqual(r.status_code, 409, r.text)


if __name__ == "__main__":
    unittest.main()
