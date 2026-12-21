"""预检回归：我方 cloud.avatar（默认形象底片 + VideoRetalk）不应被
reference_required / ratio_supported 误拦；其他云数字人模型仍按原口径拦截。

背景：云端一键生成（含移动端）不带 avatar_id，cloud 档曾被判「此模型需要参考图片」
直接失败。ADR-0055 已为 local 兜底处理，此处延伸到 cloud.avatar 封装。
"""
import os
import sys
import tempfile
import unittest

os.environ["AIV_DATA_DIR"] = tempfile.mkdtemp(prefix="aiv_preflight_")
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)

from app.services import resolver  # noqa: E402


class TestAvatarPreflight(unittest.TestCase):
    def test_cloud_avatar_default_media_passes_without_ref(self):
        d = {"profile": "cloud", "impl": "adapters.cloud.avatar"}
        self.assertIsNone(resolver.preflight("avatar", d, key_configured=True,
                                             params={"resolution": "1080x1920"}))

    def test_cloud_avatar_default_media_ignores_ratio(self):
        d = {"profile": "cloud", "impl": "adapters.cloud.avatar"}
        self.assertIsNone(resolver.preflight("avatar", d, key_configured=True,
                                             params={"resolution": "720x1280"}))

    def test_other_cloud_model_still_requires_reference(self):
        d = {"profile": "cloud", "impl": "adapters.cloud.avatar_4_0"}
        r = resolver.preflight("avatar", d, key_configured=True, params={})
        self.assertEqual((r or {}).get("code"), "reference_required")

    def test_other_cloud_model_still_blocks_ratio(self):
        d = {"profile": "cloud", "impl": "adapters.cloud.avatar_4_0"}
        r = resolver.preflight("avatar", d, key_configured=True,
                               params={"resolution": "720x1280"})
        self.assertEqual((r or {}).get("code"), "ratio_supported")

    def test_local_profile_never_blocked(self):
        d = {"profile": "local", "impl": "adapters.local.avatar"}
        self.assertIsNone(resolver.preflight("avatar", d, key_configured=True,
                                             params={}))


if __name__ == "__main__":
    unittest.main()
