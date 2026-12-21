"""即梦 OmniHuman 2.0 适配器：签名、可用性、提交/轮询与上架门禁（全 mock，不触网）。"""
import os
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_tmp = tempfile.mkdtemp(prefix="test-omnihuman-")
os.environ["AIV_DATA_DIR"] = _tmp
os.environ["AIV_CREDITS_INITIAL"] = "0"
for key in ("AIV_VOLC_ACCESS_KEY", "AIV_VOLC_SECRET_KEY", "AIV_PUBLIC_BASE_URL"):
    os.environ.pop(key, None)

from fastapi import HTTPException  # noqa: E402

from adapters.cloud import omnihuman  # noqa: E402
from app import db  # noqa: E402
from app.services import points, sale_tiers  # noqa: E402


class TestOmniHumanAvailability(unittest.TestCase):
    def test_missing_credentials_and_public_url(self):
        self.assertFalse(omnihuman.available()[0])
        self.assertIn("AccessKey", omnihuman.available()[1])
        with patch.object(omnihuman, "access_key", return_value="ak"), \
                patch.object(omnihuman, "secret_key", return_value="sk"), \
                patch.object(omnihuman, "tos_config", return_value=("", "")), \
                patch.object(omnihuman, "public_base_url", return_value=""):
            ok, reason = omnihuman.available()
            self.assertFalse(ok)
            self.assertIn("公网", reason)
        with patch.object(omnihuman, "access_key", return_value="ak"), \
                patch.object(omnihuman, "secret_key", return_value="sk"), \
                patch.object(omnihuman, "tos_config", return_value=("", "")), \
                patch.object(omnihuman, "public_base_url", return_value="https://x.test"):
            self.assertEqual(omnihuman.available(), (True, ""))

    def test_audio_without_public_url_fails_before_paid_call(self):
        work = Path(tempfile.mkdtemp(prefix="omni-work-"))
        with patch.object(omnihuman, "public_base_url", return_value=""), \
                patch.object(omnihuman, "tos_config", return_value=("", "")):
            with self.assertRaises(omnihuman.CloudError) as ctx:
                omnihuman._publish_audio("whatever.wav", work)
        self.assertIn("公网", str(ctx.exception))


class TestOmniHumanProtocol(unittest.TestCase):
    def test_signature_headers_shape(self):
        headers = omnihuman._sign("ak", "sk", {"Action": "A", "Version": "V"},
                                  b'{"x":1}')
        self.assertIn("Credential=ak/", headers["Authorization"])
        self.assertIn("SignedHeaders=content-type;host;x-content-sha256;x-date",
                      headers["Authorization"])
        self.assertRegex(headers["X-Date"], r"^\d{8}T\d{6}Z$")
        self.assertEqual(len(headers["X-Content-Sha256"]), 64)

    def test_submit_and_poll_parse_official_payload(self):
        submitted = {"code": 10000, "data": {"task_id": "task-1"}}
        polled = {"code": 10000, "data": {
            "status": "done", "video_url": "https://cdn.test/a.mp4",
            "resp_data": '{"video_meta":{"Duration":12.5}}'}}
        with patch.object(omnihuman, "_post", side_effect=[submitted, polled]) as post, \
                patch.object(omnihuman, "POLL_INTERVAL", 0):
            task_id = omnihuman.submit("b64", "https://x.test/a.mp3", "ak", "sk")
            self.assertEqual(task_id, "task-1")
            body = post.call_args_list[0].args[1]
            self.assertEqual(body["req_key"], omnihuman.REQ_KEY)
            self.assertEqual(body["binary_data_base64"], ["b64"])
            self.assertTrue(body["enable_watermark"])
            res = omnihuman.poll("task-1", "ak", "sk", timeout=5)
        self.assertEqual(res["video_url"], "https://cdn.test/a.mp4")
        self.assertAlmostEqual(res["duration"], 12.5)

    def test_poll_not_found_raises(self):
        with patch.object(omnihuman, "_post",
                          return_value={"code": 10000, "data": {"status": "not_found"}}), \
                patch.object(omnihuman, "POLL_INTERVAL", 0):
            with self.assertRaises(omnihuman.CloudError):
                omnihuman.poll("task-x", "ak", "sk", timeout=2)


class TestHighQualityTierGate(unittest.TestCase):
    def setUp(self):
        self.conn = db.init()
        self.conn.execute("UPDATE sale_tiers SET enabled=0 WHERE code='high_quality'")
        self.conn.commit()

    def test_high_quality_can_be_listed_once_credentials_ready(self):
        uid = uuid.uuid4().hex
        self.conn.execute(
            "INSERT INTO users(id, channel, account, nickname, created_at, last_login_at) "
            "VALUES (?, 'account', ?, ?, '2026-01-01', '2026-01-01')",
            (uid, uid, uid))
        self.conn.commit()
        with patch("adapters.cloud.omnihuman.available", return_value=(True, "")):
            tier = sale_tiers.update_tier(self.conn, "admin1", "high_quality",
                                          {"enabled": True})
            self.assertTrue(tier["enabled"])
            self.conn.execute(
                "INSERT INTO points_wallets(user_id, balance, updated_at) "
                "VALUES (?, 0, datetime('now')) ON CONFLICT(user_id) DO UPDATE SET balance=0",
                (uid,))
            self.conn.commit()
            points.credit(self.conn, uid, int(tier["point_cost"]), "adjust", "admin",
                          uuid.uuid4().hex, "测试充值")
            self.assertIsNotNone(sale_tiers.reserve(self.conn, uid, "high_quality"))
        # 下架不依赖模型状态，应允许
        tier = sale_tiers.update_tier(self.conn, "admin1", "high_quality",
                                      {"enabled": False})
        self.assertFalse(tier["enabled"])


if __name__ == "__main__":
    unittest.main()
