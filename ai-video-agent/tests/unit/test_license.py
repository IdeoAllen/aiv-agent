"""M5 授权闭环单测：E1–E5 + 真码激活 + 公钥注入 + 发码台账 + 凭证加密。

全程隔离：把 license 模块的磁盘路径 patch 到临时目录，绝不污染真实 data/；
verify.PUBLIC_KEY_B64 用 monkey-patch 注入开发态公钥，不改写源码占位符。
不联网、不发请求、不写源码。
"""
from __future__ import annotations

import base64
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from license import issue, ledger_admin, verify, keyring, machine_id  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="aiv-license-test-"))
FP = "a" * 32                       # 模拟稳定机器码
OTHER_FP = "b" * 32

# ---- 把所有落盘路径重定向到临时目录 ----
issue.ADMIN_DIR = TMP / "admin"
issue.PRIVATE_KEY_PATH = issue.ADMIN_DIR / "ed25519_private.pem"
issue.PUBLIC_KEY_PATH = issue.ADMIN_DIR / "ed25519_public.b64"
ledger_admin.LEDGER = issue.ADMIN_DIR / "ledger.json"
keyring._STORE = TMP / "keystore.json"

# verify 模块内的机器码引用替换为确定性桩，避免真调 CIM（也验证解耦）
verify.machine_fingerprint = lambda: FP


def make_payload(**over):
    p = {
        "license_id": "LIC-T", "machine_fp": FP, "role": "admin",
        "tier": "buyout", "issued_at": "2026-01-01T00:00:00",
        "expire_at": "2099-12-31T00:00:00",
        "features": {"profile": ["local", "cloud"], "buyout": True},
    }
    p.update(over)
    return p


def raw_code(payload: dict, sig_valid: bool = True) -> str:
    """用真实私钥签 payload；sig_valid=False 时故意用错签名。"""
    from cryptography.hazmat.primitives import serialization
    key = serialization.load_pem_private_key(
        issue.PRIVATE_KEY_PATH.read_bytes(), password=None)
    pb = base64.urlsafe_b64encode(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        .encode("utf-8")).decode("ascii").rstrip("=")
    sig = key.sign(pb.encode("ascii"))
    if not sig_valid:
        sig = bytes([sig[0] ^ 0xFF]) + sig[1:]
    return pb + "." + base64.urlsafe_b64encode(sig).decode("ascii").rstrip("=")


class TestLicenseFlow(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        issue.ensure_keypair()
        verify.PUBLIC_KEY_B64 = issue.public_key_b64()

    # ---------- 真码 ----------
    def test_01_valid_code_activates(self):
        code = issue.issue(machine_fp=FP, license_id="LIC-001", days=3650)
        ok, msg, payload = verify.verify(code)
        self.assertTrue(ok, msg)
        self.assertEqual(payload["license_id"], "LIC-001")
        self.assertEqual(payload["tier"], "buyout")
        self.assertNotIn("error_code", payload)

    def test_02_signature_is_over_payload_b64(self):
        code = issue.issue(machine_fp=FP, license_id="LIC-002")
        pb, sig = code.split(".", 1)
        self.assertTrue(pb)
        self.assertTrue(sig)
        # payload 可被解回（签名原文即 pb 本身）
        parsed = json.loads(base64.urlsafe_b64decode(
            pb + "=" * (-len(pb) % 4)).decode("utf-8"))
        self.assertEqual(parsed["machine_fp"], FP)

    # ---------- E1–E5 ----------
    def test_03_E1_bad_format(self):
        ok, msg, p = verify.verify("this-is-not-a-code")
        self.assertFalse(ok)
        self.assertEqual(p["error_code"], "E1")

    def test_04_E1_missing_field(self):
        p = make_payload()
        p.pop("features")
        ok, _, out = verify.verify(raw_code(p))
        self.assertFalse(ok)
        self.assertEqual(out["error_code"], "E1")

    def test_05_E2_bad_signature(self):
        ok, _, p = verify.verify(raw_code(make_payload(), sig_valid=False))
        self.assertFalse(ok)
        self.assertEqual(p["error_code"], "E2")

    def test_06_E3_wrong_machine(self):
        ok, _, p = verify.verify(raw_code(make_payload(machine_fp=OTHER_FP)))
        self.assertFalse(ok)
        self.assertEqual(p["error_code"], "E3")

    def test_07_E4_expired(self):
        ok, _, p = verify.verify(raw_code(
            make_payload(expire_at="2000-01-01T00:00:00")))
        self.assertFalse(ok)
        self.assertEqual(p["error_code"], "E4")

    def test_08_E5_not_admin(self):
        ok, _, p = verify.verify(raw_code(make_payload(role="user")))
        self.assertFalse(ok)
        self.assertEqual(p["error_code"], "E5")

    def test_09_E2_placeholder_pubkey_rejected(self):
        saved = verify.PUBLIC_KEY_B64
        verify.PUBLIC_KEY_B64 = "__BUILD_TIME_PUBLIC_KEY__"
        try:
            code = issue.issue(machine_fp=FP, license_id="LIC-003")
            ok, msg, p = verify.verify(code)
            self.assertFalse(ok)
            self.assertEqual(p["error_code"], "E2")
            self.assertIn("尚未写入正式公钥", msg)
        finally:
            verify.PUBLIC_KEY_B64 = saved

    def test_10_no_wildcard_machine(self):
        # '*' 万能码必须被拒（旧实现漏洞）
        ok, _, p = verify.verify(raw_code(make_payload(machine_fp="*")))
        self.assertFalse(ok)
        self.assertEqual(p["error_code"], "E3")

    # ---------- 公钥注入脚本 ----------
    def test_11_build_public_key_injection(self):
        import scripts.build_public_key as bp
        fake = TMP / "verify_copy.py"
        fake.write_text(
            'PUBLIC_KEY_B64 = "__BUILD_TIME_PUBLIC_KEY__"\n'
            'def x():\n    return 1\n', encoding="utf-8")
        bp.VERIFY = fake                    # 只改副本，不碰源码
        rc = bp.main()
        self.assertEqual(rc, 0)
        text = fake.read_text(encoding="utf-8")
        self.assertIn(issue.public_key_b64(), text)
        self.assertNotIn("__BUILD_TIME_PUBLIC_KEY__", text)
        self.assertIn("def x()", text)      # 其余内容不受影响

    # ---------- 发码台账 ----------
    def test_12_ledger_record_revoke(self):
        ledger_admin.record(machine_fp=FP, license_id="LIC-100", tier="buyout")
        rows = ledger_admin.list_all()
        self.assertTrue(any(r["license_id"] == "LIC-100" and
                            r["status"] == "active" for r in rows))
        self.assertTrue(ledger_admin.revoke("LIC-100"))
        self.assertTrue(all(r["status"] == "revoked"
                            for r in ledger_admin.list_all()
                            if r["license_id"] == "LIC-100"))
        self.assertFalse(ledger_admin.revoke("LIC-100"))   # 重复作废返回 False
        self.assertEqual(len(ledger_admin.find_by_machine(OTHER_FP)), 0)

    # ---------- 凭证加密 ----------
    def test_13_keyring_roundtrip_and_keep(self):
        keyring.save_api_key("volcengine", "sk-test-123")
        self.assertEqual(keyring.get_api_key("volcengine"), "sk-test-123")
        self.assertTrue(keyring.has_secret("api_key.volcengine"))
        keyring.save_api_key("volcengine", "")             # 留空不覆盖
        self.assertEqual(keyring.get_api_key("volcengine"), "sk-test-123")
        code = issue.issue(machine_fp=FP, license_id="LIC-101")
        keyring.save_license(code)
        self.assertEqual(keyring.get_license(), code)
        # 密文不含明文片段
        raw = keyring._STORE.read_text(encoding="utf-8")
        self.assertNotIn("sk-test-123", raw)

    # ---------- 机器码稳定性 ----------
    def test_14_machine_fp_stable_32hex(self):
        a = machine_id.machine_fingerprint()
        b = machine_id.machine_fingerprint()
        self.assertEqual(a, b)
        self.assertEqual(len(a), 32)
        self.assertTrue(all(c in "0123456789abcdef" for c in a))

    # ---------- 离线保证 ----------
    def test_15_license_api_has_no_network_imports(self):
        import ast
        tree = ast.parse((ROOT / "license" / "verify.py").read_text(encoding="utf-8"))
        banned = {"requests", "httpx", "urllib.request", "socket", "aiohttp"}
        imports = set()
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                imports.update(a.name for a in n.names)
            elif isinstance(n, ast.ImportFrom) and n.module:
                imports.add(n.module)
        self.assertFalse(imports & banned, f"发现联网依赖: {imports & banned}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
