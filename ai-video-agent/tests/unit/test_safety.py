"""数据安全与授权门禁单测：备份、余额对账、密码哈希升级、激活判定。"""
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_tmp = tempfile.mkdtemp(prefix="test-safety-")
os.environ["AIV_DATA_DIR"] = _tmp

from app import config, db  # noqa: E402
from app.routers import auth, license_api  # noqa: E402
from app.services import points, safety  # noqa: E402


def _license(conn, expire_at, status="active"):
    conn.execute(
        "INSERT INTO licenses(id, license_id, machine_fp, role, tier, features_json, "
        "payload_b64, sig_b64, issued_at, expire_at, activated_at, status) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        ("t1", "L1", "fp", "admin", "pro", "{}", "p", "s",
         "2026-01-01", expire_at, "2026-01-01T00:00:00+00:00", status))
    conn.commit()


class TestSafety(unittest.TestCase):
    def setUp(self):
        self.conn = db.init()

    def test_daily_backup_creates_one_snapshot_per_day(self):
        db.init()
        first = safety.daily_backup()
        if first.startswith("首次启动"):
            # 还没有库文件时不产生空备份目录，属预期
            self.assertFalse(config.BACKUP_DIR.exists() and
                             any(config.BACKUP_DIR.glob("app-*.db")))
            return
        second = safety.daily_backup()
        self.assertIn("今日已有备份", second)
        self.assertEqual(len(list(config.BACKUP_DIR.glob("app-*.db"))), 1)

    def test_wallet_audit_aligns_balance_to_ledger(self):
        uid = "u-audit"
        self.conn.execute(
            "INSERT INTO users(id, channel, account, nickname, created_at) "
            "VALUES (?,?,?,?,?)", (uid, "account", "audit", "audit", "2026-01-01"))
        # 故意造一个「余额 999 但流水只有 100」的坏账
        self.conn.execute(
            "INSERT INTO points_wallets(user_id, balance, updated_at) VALUES (?,?,?)",
            (uid, 999, "2026-01-01"))
        self.conn.execute(
            "INSERT INTO points_ledger(user_id, delta, balance_after, reason, ref_type, "
            "ref_id, note, created_at) VALUES (?,?,?,?,?,?,?,?)",
            (uid, 100, 999, "adjust", "test", "seed", "造账", "2026-01-01"))
        self.conn.commit()
        result = safety.wallet_audit(self.conn)
        fixed = [f for f in result["fixed"] if f["user_id"] == uid]
        self.assertEqual(fixed, [{"user_id": uid, "before": 999, "after": 100}])
        self.assertEqual(points.balance(self.conn, uid), 100)


class TestPasswordHash(unittest.TestCase):
    def test_pbkdf2_roundtrip_and_legacy_upgrade_flag(self):
        salt = "abc123"
        saved = f"{salt}${auth._hash_password('Passw0rd!2026', salt)}"
        self.assertTrue(saved.split("$", 1)[1].startswith("pbkdf2$"))
        ok, upgrade = auth._verify_password("Passw0rd!2026", salt, saved.split("$", 1)[1])
        self.assertTrue(ok)
        self.assertFalse(upgrade)
        # 旧 sha256 摘要仍能登录，并标记为需要升级
        import hashlib
        legacy = hashlib.sha256(f"{salt}:Passw0rd!2026".encode()).hexdigest()
        ok2, upgrade2 = auth._verify_password("Passw0rd!2026", salt, legacy)
        self.assertTrue(ok2)
        self.assertTrue(upgrade2)
        # 错密码一律拒绝
        self.assertFalse(auth._verify_password("wrong-pass", salt, legacy)[0])


class TestLicenseGate(unittest.TestCase):
    def setUp(self):
        self.conn = db.init()
        self.conn.execute("DELETE FROM licenses")
        self.conn.commit()

    def test_no_license_means_not_activated(self):
        self.assertFalse(license_api.is_activated(self.conn))

    def test_future_expiry_is_activated(self):
        _license(self.conn, (date.today() + timedelta(days=30)).isoformat())
        self.assertTrue(license_api.is_activated(self.conn))

    def test_past_expiry_is_rejected(self):
        _license(self.conn, (date.today() - timedelta(days=1)).isoformat())
        self.assertFalse(license_api.is_activated(self.conn))
        self.assertFalse(license_api.status().activated)

    def test_today_expiry_still_valid(self):
        _license(self.conn, date.today().isoformat())
        self.assertTrue(license_api.is_activated(self.conn))

    def test_revoked_license_is_rejected(self):
        _license(self.conn, "", status="revoked")
        self.assertFalse(license_api.is_activated(self.conn))


if __name__ == "__main__":
    unittest.main()
