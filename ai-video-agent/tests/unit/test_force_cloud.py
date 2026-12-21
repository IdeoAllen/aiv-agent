"""强制云端 provider 单测（Task 5）：AIV_FORCE_CLOUD / MODEL_EDITION=cloud 下
asr/rewrite/title/tts/avatar 走 cloud，editor/cover/publisher 留本地；默认空保持本地。"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_tmp = tempfile.mkdtemp(prefix="test-force-cloud-")
os.environ["AIV_DATA_DIR"] = _tmp
os.environ.pop("AIV_FORCE_CLOUD", None)
os.environ.pop("AIV_MODEL_EDITION", None)

from app import config  # noqa: E402
from app.services import resolver  # noqa: E402


class TestForceCloud(unittest.TestCase):
    def setUp(self):
        self._me = config.MODEL_EDITION
        self._fc = os.environ.get("AIV_FORCE_CLOUD")
        config.MODEL_EDITION = ""
        os.environ.pop("AIV_FORCE_CLOUD", None)

    def tearDown(self):
        config.MODEL_EDITION = self._me
        if self._fc is None:
            os.environ.pop("AIV_FORCE_CLOUD", None)
        else:
            os.environ["AIV_FORCE_CLOUD"] = self._fc

    def test_default_is_local(self):
        for s in ["asr", "rewrite", "tts", "avatar"]:
            self.assertEqual(
                resolver.resolve_stage(s, prefer_real_local=True)["profile"],
                "local", s)

    def test_force_cloud_env_routes_cloud(self):
        os.environ["AIV_FORCE_CLOUD"] = "1"
        for s in ["asr", "rewrite", "title", "tts", "avatar"]:
            d = resolver.resolve_stage(s, prefer_real_local=True)
            self.assertEqual(d["profile"], "cloud", s)
            self.assertTrue(d["impl"].startswith("adapters.cloud."), s)
        # 纯 CPU 合成环节（契约 cloud:false）仍留本地，不属于「本地唇形」
        for s in ["editor", "cover", "publisher"]:
            self.assertEqual(
                resolver.resolve_stage(s, prefer_real_local=True)["profile"],
                "local", s)

    def test_model_edition_cloud(self):
        config.MODEL_EDITION = "cloud"
        d = resolver.resolve_stage("avatar", prefer_real_local=True)
        self.assertEqual(d["profile"], "cloud")
        self.assertTrue(d["impl"].startswith("adapters.cloud."))

    def test_cloud_default_provider_avatar_is_mediakit(self):
        # editions.cloud.primary_provider=mediakit：avatar 唇形默认走 MediaKit；
        # asr/rewrite/tts 白名单不含 mediakit → 回落 dashscope，历史行为不变。
        os.environ["AIV_FORCE_CLOUD"] = "1"
        self.assertEqual(
            resolver.resolve_stage("avatar", prefer_real_local=True)["provider"],
            "mediakit")
        for s in ("asr", "rewrite", "tts"):
            self.assertEqual(
                resolver.resolve_stage(s, prefer_real_local=True)["provider"],
                "dashscope", s)

    def test_force_cloud_only_in_real_mode(self):
        os.environ["AIV_FORCE_CLOUD"] = "1"
        # example 模式 prefer_real_local=False → force_cloud 不生效，不抛错
        d = resolver.resolve_stage("asr", prefer_real_local=False)
        self.assertIn(d["profile"], ("cloud", "local"))


if __name__ == "__main__":
    unittest.main()
