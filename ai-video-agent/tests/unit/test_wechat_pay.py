"""微信支付 v3：下单参数、回调验签解密、买断订单到账幂等。"""
import base64
import json
import os
import sys
import tempfile
import time
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_tmp = tempfile.mkdtemp(prefix="test-wxpay-")
os.environ["AIV_DATA_DIR"] = _tmp

from cryptography import x509  # noqa: E402
from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import padding, rsa  # noqa: E402
from cryptography.hazmat.primitives.ciphers.aead import AESGCM  # noqa: E402
from cryptography.x509.oid import NameOID  # noqa: E402

from app import db  # noqa: E402
from app.services import sale_tiers, wechat_pay  # noqa: E402

API_V3_KEY = "0123456789abcdef0123456789abcdef"


def _write_key(path: Path):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    path.write_bytes(key.private_bytes(serialization.Encoding.PEM,
                                       serialization.PrivateFormat.PKCS8,
                                       serialization.NoEncryption()))
    return key


def _write_cert(path: Path, key):
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Tenpay.com Root CA")])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(0x1234ABCD)
            .not_valid_before(now - timedelta(days=1))
            .not_valid_after(now + timedelta(days=30)).sign(key, hashes.SHA256()))
    path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))


def _sign_with(key, message: bytes) -> str:
    return base64.b64encode(key.sign(message, padding.PKCS1v15(), hashes.SHA256())).decode()


class TestWeChatPay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        d = Path(_tmp)
        cls.merchant_key = _write_key(d / "apiclient_key.pem")
        cls.platform_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        _write_cert(d / "platform_cert.pem", cls.platform_key)
        os.environ.update({
            "AIV_WECHAT_APPID": "wx_test_appid",
            "AIV_WECHAT_MCHID": "1900000001",
            "AIV_WECHAT_SERIAL_NO": "MCHSERIAL",
            "AIV_WECHAT_PRIVATE_KEY_PATH": str(d / "apiclient_key.pem"),
            "AIV_WECHAT_API_V3_KEY": API_V3_KEY,
            "AIV_WECHAT_NOTIFY_URL": "https://pay.example.com/api/pay/wechat/notify",
            "AIV_WECHAT_PLATFORM_CERT_PATH": str(d / "platform_cert.pem"),
        })

    def test_available(self):
        ok, reason = wechat_pay.available()
        self.assertTrue(ok, reason)

    def test_sign_matches_merchant_key(self):
        auth = wechat_pay._sign("POST", "/v3/pay/transactions/native", b'{"a":1}')
        self.assertTrue(auth.startswith("WECHATPAY2-SHA256-RSA2048 "))
        fields = dict(part.split("=", 1) for part in auth.split(" ")[1].split(","))
        fields = {k: v.strip('"') for k, v in fields.items()}
        msg = f"POST\n/v3/pay/transactions/native\n{fields['timestamp']}\n{fields['nonce_str']}\n{{\"a\":1}}\n".encode()
        self.merchant_key.public_key().verify(
            base64.b64decode(fields["signature"]), msg, padding.PKCS1v15(), hashes.SHA256())

    def test_create_native_payload(self):
        captured = {}

        def fake_http(method, path, payload=None):
            captured.update({"method": method, "path": path, "payload": payload})
            return {"code_url": "weixin://wxpay/bizpayurl?pr=abc"}

        original = wechat_pay._http
        wechat_pay._http = fake_http
        try:
            out = wechat_pay.create_native(
                {"id": "order123", "total_amount_cents": 500}, "测试-单条")
        finally:
            wechat_pay._http = original
        self.assertEqual(out["code_url"], "weixin://wxpay/bizpayurl?pr=abc")
        self.assertEqual(captured["path"], "/v3/pay/transactions/native")
        self.assertEqual(captured["payload"]["amount"], {"total": 500, "currency": "CNY"})
        self.assertEqual(captured["payload"]["out_trade_no"], "order123")

    def test_parse_notify_roundtrip(self):
        tx = {"out_trade_no": "order123", "transaction_id": "4200001",
              "trade_state": "SUCCESS", "mchid": "1900000001",
              "appid": "wx_test_appid", "amount": {"total": 500}}
        nonce = "nonce1234567"
        aad = "transaction"
        cipher = AESGCM(API_V3_KEY.encode()).encrypt(
            nonce.encode(), json.dumps(tx).encode(), aad.encode())
        body = json.dumps({"id": "evt1", "event_type": "TRANSACTION.SUCCESS",
                           "resource": {"algorithm": "AEAD_AES_256_GCM",
                                        "nonce": nonce, "associated_data": aad,
                                        "ciphertext": base64.b64encode(cipher).decode()}}).encode()
        ts = str(int(time.time()))
        nonce_h = "headernonce"
        msg = f"{ts}\n{nonce_h}\n{body.decode()}\n".encode()
        headers = {"wechatpay-timestamp": ts, "wechatpay-nonce": nonce_h,
                   "wechatpay-serial": "1234ABCD",
                   "wechatpay-signature": _sign_with(self.platform_key, msg)}
        out = wechat_pay.parse_notify(headers, body)
        self.assertEqual(out["out_trade_no"], "order123")
        self.assertEqual(out["amount"]["total"], 500)

    def test_parse_notify_rejects_bad_signature(self):
        body = b'{"id":"e1","resource":{}}'
        headers = {"wechatpay-timestamp": str(int(time.time())), "wechatpay-nonce": "n",
                   "wechatpay-serial": "1234ABCD", "wechatpay-signature": "AAAA"}
        with self.assertRaises(wechat_pay.WeChatPayError):
            wechat_pay.parse_notify(headers, body)


class TestLicenseOrder(unittest.TestCase):
    def setUp(self):
        self.conn = db.init()
        uid = uuid.uuid4().hex
        self.conn.execute(
            "INSERT INTO users(id, channel, account, nickname, created_at, last_login_at) "
            "VALUES (?, 'account', ?, ?, '2026-01-01', '2026-01-01')",
            (uid, uid, uid))
        self.conn.commit()
        self.uid = uid

    def test_license_order_fulfill_is_idempotent(self):
        oid = uuid.uuid4().hex
        self.conn.execute(
            "INSERT INTO orders(id, user_id, tier_code, package_id, credit_count, validity_days, "
            "quantity, unit_price_cents, total_amount_cents, status, payment_provider, created_at, "
            "product_type, machine_fp) VALUES (?,?,?,?,?,?,?,?,?,'pending','wechat',?,?,?)",
            (oid, self.uid, "ordinary", None, 0, 3650, 1, 79800, 79800,
             "2026-01-01", "license", "MACHINE-FP"))
        self.conn.commit()
        self.assertTrue(sale_tiers.fulfill_paid_order(self.conn, oid, "wx:4200001", "4200001"))
        row = self.conn.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
        self.assertEqual(row["status"], "paid")
        self.assertTrue(row["license_code"])
        # 重复回调不重复发码
        self.assertFalse(sale_tiers.fulfill_paid_order(self.conn, oid, "wx:4200001", "4200001"))
        batches = self.conn.execute(
            "SELECT COUNT(*) FROM credit_batches WHERE source_id=?", (oid,)).fetchone()[0]
        self.assertEqual(batches, 0)


if __name__ == "__main__":
    unittest.main()
