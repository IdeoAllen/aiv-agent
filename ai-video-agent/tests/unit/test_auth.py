"""登录注册 + 账号 API 单测（直接调用路由函数，随机账号避免污染）。"""
import os
import sys
import tempfile
import unittest
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 隔离数据目录：不碰真实 app.db，也避免与前序模块在默认库上的残留写连接争用。
_tmp_auth = tempfile.mkdtemp(prefix="test-auth-")
os.environ["AIV_DATA_DIR"] = _tmp_auth

from fastapi import Response  # noqa: E402

from app.routers import auth  # noqa: E402


def _rand_phone():
    return "1" + random.choice("356789") + "".join(
        random.choice("0123456789") for _ in range(9))


class _FakeRequest:
    """免起 HTTP 服务：token 解析只读取 query/header/cookie 三类映射。"""
    query_params = {}
    headers = {}
    cookies = {}


class TestAuth(unittest.TestCase):
    def test_send_code_and_login_roundtrip(self):
        account = _rand_phone()
        r = auth.send_code(auth.SendCodeIn(channel="phone", account=account))
        self.assertTrue(r["ok"])
        code = r["dev_code"]
        self.assertIsNotNone(code)
        # 错码拒绝
        with self.assertRaises(Exception):
            auth.login(auth.LoginIn(channel="phone", account=account,
                                    code="000000"), Response())
        # 正码 → 自动注册
        r2 = auth.login(auth.LoginIn(channel="phone", account=account, code=code),
                        Response())
        self.assertTrue(r2["ok"] and r2["registered"])
        # me 会话
        me = auth.me(_FakeRequest(), token=r2["token"])
        self.assertEqual(me["user"]["account"], account)
        # 再登录 → 不再注册
        r3 = auth.send_code(auth.SendCodeIn(channel="phone", account=account))
        r4 = auth.login(auth.LoginIn(channel="phone", account=account,
                                     code=r3["dev_code"]), Response())
        self.assertFalse(r4["registered"])
        # 登出后会话失效
        auth.logout(_FakeRequest(), Response(), token=r4["token"])
        with self.assertRaises(Exception):
            auth.me(_FakeRequest(), token=r4["token"])

    def test_email_channel_validation(self):
        with self.assertRaises(Exception):
            auth.send_code(auth.SendCodeIn(channel="email", account="bad-email"))
        account = f"test{random.randint(1000,9999)}@aiv.test"
        r = auth.send_code(auth.SendCodeIn(channel="email", account=account))
        self.assertTrue(r["ok"])
        r2 = auth.login(auth.LoginIn(channel="email", account=account,
                                     code=r["dev_code"]), Response())
        self.assertTrue(r2["registered"])


if __name__ == "__main__":
    unittest.main()
