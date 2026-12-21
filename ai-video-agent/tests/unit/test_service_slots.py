"""外部服务槽位 + 连接器回读 keyring 单测（ADR-0137 配置闭环）。

纯离线：不发网络请求、不启动引擎。覆盖：
- keyring 服务槽位 roundtrip / 留空保留 / 密文不落明文；
- tts_clone / self_lipsync：环境变量优先、加密槽位兜底、零配置恒 off；
- 未配置时 discovery 快照仍为离线降级（不伪造在线）。
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

TMP = Path(tempfile.mkdtemp(prefix="aiv-svc-slot-test-"))

from license import keyring  # noqa: E402
from adapters.local import tts_clone, self_lipsync  # noqa: E402

# 把加密存储重定向到临时目录，绝不污染真实 data/
keyring._STORE = TMP / "keystore.json"

_CLONE_ENV = ["AIV_TTS_CLONE_URL", "AIV_TTS_CLONE_BASE", "AIV_TTS_CLONE_KEY",
              "AIV_TTS_CLONE_PROVIDER"]
_LIP_ENV = ["AIV_LIPSYNC_URL", "AIV_SELF_LIPSYNC_URL", "AIV_LIPSYNC_KEY",
            "AIV_LIPSYNC_PROVIDER"]


class _EnvClean(unittest.TestCase):
    def setUp(self):
        self._saved = {k: os.environ.get(k) for k in _CLONE_ENV + _LIP_ENV}
        for k in _CLONE_ENV + _LIP_ENV:
            os.environ.pop(k, None)
        # 清空临时槽位
        keyring.save_service(keyring.SVC_CLONE_TTS, base_url=" ", key=" ", provider=" ")
        # 上一行仅在槽位写空白占位；直接重建空存储更干净
        keyring._STORE.write_text("{}", encoding="utf-8")

    def tearDown(self):
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        keyring._STORE.write_text("{}", encoding="utf-8")


class TestKeyringServiceSlot(_EnvClean):
    def test_roundtrip_and_keep_empty(self):
        keyring.save_service(keyring.SVC_CLONE_TTS,
                             base_url="https://clone.test/v1",
                             key="sk-clone-1", provider="api")
        d = keyring.get_service(keyring.SVC_CLONE_TTS)
        self.assertEqual(d["base_url"], "https://clone.test/v1")
        self.assertEqual(d["key"], "sk-clone-1")
        self.assertEqual(d["provider"], "api")
        # 留空（None / ""）保留原值，不清空
        keyring.save_service(keyring.SVC_CLONE_TTS, base_url="", key=None, provider="")
        d2 = keyring.get_service(keyring.SVC_CLONE_TTS)
        self.assertEqual(d2["key"], "sk-clone-1")
        self.assertEqual(d2["base_url"], "https://clone.test/v1")
        # 密文不含明文片段
        raw = keyring._STORE.read_text(encoding="utf-8")
        self.assertNotIn("sk-clone-1", raw)
        self.assertNotIn("https://clone.test/v1", raw)

    def test_missing_slot_returns_empty(self):
        d = keyring.get_service(keyring.SVC_LIPSYNC)
        self.assertEqual(d, {"base_url": "", "key": "", "provider": ""})


class TestTtsCloneConnector(_EnvClean):
    def test_zero_config_disabled(self):
        self.assertFalse(tts_clone.enabled())
        self.assertEqual(tts_clone.provider(), "")
        self.assertEqual(tts_clone.base_url(), "")

    def test_keyring_slot_enables_api(self):
        keyring.save_service(keyring.SVC_CLONE_TTS,
                             base_url="https://clone.test/v1",
                             key="sk-x", provider="api")
        self.assertTrue(tts_clone.enabled())
        self.assertEqual(tts_clone.provider(), "api")
        self.assertEqual(tts_clone.base_url(), "https://clone.test/v1")

    def test_keyring_slot_auto_provider_local_without_key(self):
        keyring.save_service(keyring.SVC_CLONE_TTS,
                             base_url="http://127.0.0.1:9100", provider="")
        self.assertTrue(tts_clone.enabled())
        self.assertEqual(tts_clone.provider(), "local")  # 无 Key 默认 local

    def test_env_wins_over_slot(self):
        keyring.save_service(keyring.SVC_CLONE_TTS,
                             base_url="https://slot.test", key="sk-slot",
                             provider="api")
        os.environ["AIV_TTS_CLONE_URL"] = "https://env.test"
        os.environ["AIV_TTS_CLONE_KEY"] = "sk-env"
        os.environ["AIV_TTS_CLONE_PROVIDER"] = "local"
        self.assertEqual(tts_clone.base_url(), "https://env.test")
        self.assertEqual(tts_clone.provider(), "local")
        self.assertEqual(tts_clone._key(), "sk-env")


class TestLipsyncConnector(_EnvClean):
    def test_zero_config_disabled(self):
        self.assertFalse(self_lipsync.enabled())
        self.assertEqual(self_lipsync.provider(), "")

    def test_keyring_slot_enables_api(self):
        keyring.save_service(keyring.SVC_LIPSYNC,
                             base_url="https://lip.test", key="sk-lip",
                             provider="api")
        self.assertTrue(self_lipsync.enabled())
        self.assertEqual(self_lipsync.provider(), "api")
        self.assertEqual(self_lipsync.base_url(), "https://lip.test")

    def test_keyring_slot_auto_api(self):
        # 槽位来自界面（非旧环境变量），未指定渠道时默认云 API
        keyring.save_service(keyring.SVC_LIPSYNC,
                             base_url="https://lip.test", provider="")
        self.assertEqual(self_lipsync.provider(), "api")

    def test_env_wins_over_slot(self):
        keyring.save_service(keyring.SVC_LIPSYNC,
                             base_url="https://slot.test", provider="api")
        os.environ["AIV_LIPSYNC_URL"] = "https://env-lip.test"
        os.environ["AIV_LIPSYNC_PROVIDER"] = "comfy"
        self.assertEqual(self_lipsync.base_url(), "https://env-lip.test")
        self.assertEqual(self_lipsync.provider(), "comfy")


class TestLocalLipsyncConnector(_EnvClean):
    def test_local_ready_enables(self):
        os.environ["AIV_LIPSYNC_PROVIDER"] = "local"
        with patch.object(self_lipsync, "_local_ready", return_value=True):
            self.assertTrue(self_lipsync.enabled())
            self.assertEqual(self_lipsync.provider(), "local")
            self.assertTrue(self_lipsync.online())

    def test_local_missing_disabled(self):
        os.environ["AIV_LIPSYNC_PROVIDER"] = "local"
        with patch.object(self_lipsync, "_local_ready", return_value=False):
            self.assertFalse(self_lipsync.enabled())
            self.assertEqual(self_lipsync.provider(), "")
            self.assertFalse(self_lipsync.online())


class TestLocalTtsConnector(_EnvClean):
    def test_local_engine_ready_enables(self):
        os.environ["AIV_TTS_CLONE_PROVIDER"] = "local-engine"
        with patch.object(tts_clone, "_local_ready", return_value=True):
            self.assertTrue(tts_clone.enabled())
            self.assertEqual(tts_clone.provider(), "local-engine")
            self.assertTrue(tts_clone.online())

    def test_local_engine_missing_disabled(self):
        os.environ["AIV_TTS_CLONE_PROVIDER"] = "local-engine"
        with patch.object(tts_clone, "_local_ready", return_value=False):
            self.assertFalse(tts_clone.enabled())
            self.assertEqual(tts_clone.provider(), "")
            self.assertFalse(tts_clone.online())


class TestLocalModelsInventory(unittest.TestCase):
    """ADR-0138：本地模型清单、快照新字段、本地超时与云通道解耦。"""

    def test_summary_fields_and_gate(self):
        from adapters.local import local_models
        for mk in ("tts", "lipsync"):
            s = local_models.summary(mk)
            self.assertIn(s["quality_gate"], ("pending", "blocked", "passed"))
            self.assertGreater(s["model_size_mb"], 0)
            self.assertEqual(s["runtime_installer"], "standalone")
            self.assertTrue(s["models"])

    def test_discovery_snapshot_new_fields(self):
        from adapters.local.services import discovery
        for kind in ("audio", "video"):
            snap = discovery.snapshot(kind)
            for f in ("local_ready", "model_installed", "download_required",
                      "size_mb", "quality_gate", "gate_note", "runtime_venv",
                      "runtime_installer"):
                self.assertIn(f, snap)
            # 离线干净机：权重未安装，下载需求如实为 True
            self.assertFalse(snap["model_installed"])
            self.assertTrue(snap["download_required"])

    def test_local_timeout_decoupled(self):
        # 本地长超时与云通道 900s 解耦
        self.assertGreaterEqual(self_lipsync._local_timeout_sec(), 600)
        self.assertGreaterEqual(tts_clone._local_timeout(), 300)
        self.assertEqual(self_lipsync.timeout_sec(), 900)


if __name__ == "__main__":
    unittest.main(verbosity=2)
