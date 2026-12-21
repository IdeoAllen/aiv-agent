"""MiniMax 云 TTS 适配器单测（ADR-0130）。

纯离线：不发网络请求、不启动引擎。覆盖：
- 模型 / provider 归一化为 MiniMax；
- 无 Key 时显式回落错误 Artifact，不抛异常、不伪造云产物；
- 情感枚举映射；Key 读取优先级（credentials > keyring）；
- cloud.tts / local.tts 分派判定。
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

TMP = Path(tempfile.mkdtemp(prefix="aiv-minimax-test-"))

from license import keyring  # noqa: E402
from adapters.cloud import minimax_tts  # noqa: E402
from adapters.cloud import tts as cloud_tts  # noqa: E402
from adapters.local import tts as local_tts  # noqa: E402

keyring._STORE = TMP / "keystore.json"


def _ctx(**params) -> dict:
    return {"job_id": "t", "stage": "tts",
            "params": {"tts_model": "MiniMax", **params}}


class TestNormalize(unittest.TestCase):
    def test_is_minimax_model(self):
        self.assertTrue(cloud_tts._is_minimax(_ctx(), {"tts_model": "MiniMax"}))
        self.assertTrue(cloud_tts._is_minimax(_ctx(), {"tts_model": "海螺"}))
        self.assertTrue(local_tts._is_minimax({"tts_model": "minimax"}))
        self.assertFalse(cloud_tts._is_minimax(_ctx(), {"tts_model": "dashscope"}))
        self.assertFalse(local_tts._is_minimax({"tts_model": ""}))

    def test_provider_explicit_minimax(self):
        ctx = {"credentials": {"provider": "minimax", "api_key": "sk-x"}}
        self.assertTrue(cloud_tts._is_minimax(ctx, {}))


class TestEmotion(unittest.TestCase):
    def test_map(self):
        self.assertEqual(minimax_tts._emotion("中性"), "neutral")
        self.assertEqual(minimax_tts._emotion("开心"), "happy")
        self.assertEqual(minimax_tts._emotion("sad"), "sad")
        self.assertEqual(minimax_tts._emotion("不存在的情绪"), "neutral")


class TestKeyRead(unittest.TestCase):
    def setUp(self):
        keyring._STORE.write_text("{}", encoding="utf-8")

    def tearDown(self):
        keyring._STORE.write_text("{}", encoding="utf-8")

    def test_credentials_take_precedence(self):
        keyring.save_api_key("minimax", "sk-slot")
        ctx = {"credentials": {"provider": "minimax", "api_key": "sk-cred"}}
        self.assertEqual(minimax_tts._key(ctx), "sk-cred")

    def test_dashscope_labelled_key_not_used_as_minimax(self):
        # 回归：scheduler 给 tts 注入 dashscope-labelled Key（resolver 默认），
        # 不得误投给 MiniMax → 401；应回落 keyring 的 minimax Key（独立取）。
        keyring.save_api_key("minimax", "sk-real-minimax")
        keyring.save_api_key("dashscope", "sk-dashscope")
        ctx = {"credentials": {"provider": "dashscope", "api_key": "sk-dashscope"}}
        self.assertEqual(minimax_tts._key(ctx), "sk-real-minimax")

    def test_fallback_keyring(self):
        keyring.save_api_key("minimax", "sk-slot")
        self.assertEqual(minimax_tts._key({}), "sk-slot")

    def test_local_helper_reads_keyring(self):
        self.assertEqual(local_tts._minimax_key(), "")
        keyring.save_api_key("minimax", "sk-123")
        self.assertEqual(local_tts._minimax_key(), "sk-123")


class TestNoKeyFallback(unittest.TestCase):
    def setUp(self):
        keyring._STORE.write_text("{}", encoding="utf-8")

    def tearDown(self):
        keyring._STORE.write_text("{}", encoding="utf-8")

    def test_run_returns_error_artifact_without_key(self):
        art = minimax_tts.run(_ctx(text="测试配音文本"))
        self.assertIsNotNone(art.error)
        self.assertEqual(art.error.code, "CLOUD_UNAVAILABLE")
        self.assertEqual(art.provider, "minimax")
        self.assertEqual(art.files.wav, None)

    def test_synthesize_raises_without_key(self):
        with self.assertRaises(minimax_tts.CloudError):
            minimax_tts.synthesize("测试", {"params": {}}, str(TMP / "x.wav"))

    def test_input_missing(self):
        art = minimax_tts.run({"params": {"tts_model": "MiniMax"}})
        self.assertEqual(art.error.code, "INPUT_MISSING")


if __name__ == "__main__":
    unittest.main(verbosity=2)
