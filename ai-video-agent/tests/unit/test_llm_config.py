"""内置 Key 三级解析与 4.0 prompt1 照搬的单测（ADR-0011）。"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from adapters.local import engines, rewrite
from license import keyring


class TestBuiltinLLM(unittest.TestCase):
    def setUp(self):
        self.env_patch = patch.dict(os.environ, {}, clear=False)
        self.env_patch.start()
        for k in engines.BUILTIN_LLM_ENV.values():
            os.environ.pop(k, None)

    def tearDown(self):
        self.env_patch.stop()

    def test_builtin_key_priority(self):
        os.environ["AIV_BUILTIN_LLM_BASE"] = "http://127.0.0.1:9999/v1"
        os.environ["AIV_BUILTIN_LLM_KEY"] = "sk-unit"
        os.environ["AIV_BUILTIN_LLM_MODEL"] = "unit-model"
        cfg = engines.llm_byok()
        self.assertIsNotNone(cfg)
        self.assertEqual(cfg["provider"], "builtin")
        self.assertEqual(cfg["model"], "unit-model")

    def test_no_builtin_by_default(self):
        self.assertIsNone(engines.llm_builtin())

    def test_partial_builtin_not_enabled(self):
        os.environ["AIV_BUILTIN_LLM_KEY"] = "sk-only-key"
        self.assertIsNone(engines.llm_builtin())

    def test_builtin_from_keystore(self):
        with tempfile.TemporaryDirectory() as d:
            with patch.object(keyring, "_STORE", Path(d) / "keystore.json"):
                keyring.save_builtin_llm("http://x/v1", "sk-x", "m")
                cfg = engines.llm_builtin()
                self.assertIsNotNone(cfg)
                self.assertEqual(cfg["provider"], "builtin")
                self.assertEqual(cfg["api_key"], "sk-x")
                self.assertEqual(cfg["model"], "m")

    def test_partial_keystore_not_written(self):
        with tempfile.TemporaryDirectory() as d:
            with patch.object(keyring, "_STORE", Path(d) / "keystore.json"):
                keyring.save_builtin_llm("", "", "")
                self.assertIsNone(keyring.get_builtin_llm())


class TestPrompt1(unittest.TestCase):
    def test_prompt1_intact(self):
        s, u = rewrite._load_prompt("rewrite.md")
        for frag in ("# 角色", "# 技能", "## 技能1：降低重复度",
                     "黄金三秒", "重复度低于 40%", "# 限制：",
                     "抖音违禁词库V2026.5"):
            self.assertIn(frag, s)
        self.assertIn("{{content}}", u)

    def test_render_no_placeholder(self):
        _, u = rewrite._load_prompt("rewrite.md")
        out = rewrite._render(u, {"persona": "老板", "content": "原文"})
        self.assertNotIn("{{", out)
        self.assertIn("老板", out)
        self.assertIn("原文", out)

    def test_clean_rewrite_single_paragraph(self):
        raw = "```text\n1. 你有没有想过，为什么有的人开店就火？\n2、其实就三点，选品，位置，回头客。\n```"
        out = rewrite._clean_rewrite(raw)
        self.assertNotIn("\n", out)
        self.assertNotIn("？", out)
        self.assertNotIn("```", out)
        self.assertIn("，", out)

    def test_no_backend_falls_back_to_rule_engine(self):
        """ADR-0043：无任何本地后端、无云 Key 时回落到随包零依赖规则引擎。

        规则结果如实标注 provider=local-rule / engine_source=local_rule，
        不冒充大模型生成；后端配置存在但调用失败时仍走 ENGINE_UNAVAILABLE 明确报错。
        探测入口为可插拔的 local_llm_config（gguf / openai 兼容 / ollama）。
        """
        with patch.dict(os.environ, {}, clear=False):
            for k in engines.BUILTIN_LLM_ENV.values():
                os.environ.pop(k, None)
            with patch.object(engines, "local_llm_config", return_value=None), \
                 patch.object(engines, "llm_byok", return_value=None):
                art = rewrite.run({
                    "job_id": "t", "stage": "rewrite",
                    "params": {"source_text": "今天教大家一个小技巧"},
                })
        self.assertIsNone(art.error)
        payload = art.payload or {}
        self.assertEqual(payload.get("engine_source"), "local_rule")
        self.assertEqual(payload.get("llm_provider"), "local-rule")
        self.assertTrue(payload.get("rewritten_text"))

    def test_local_llm_is_default_without_key(self):
        """ADR-0013：本地可用时无需任何云 Key 即可改写，且标注 engine_source=local。"""
        cfg = {"provider": "local", "base_url": "http://127.0.0.1:11434",
               "api_key": "", "model": "qwen-local"}
        fake = {"text": "今天教大家一个小技巧，学会了能省不少事。",
                "provider": "local", "base_url": "http://127.0.0.1:11434",
                "model": "qwen-local", "elapsed_sec": 1.0}
        with patch.object(engines, "resolve_llm", return_value=cfg), \
             patch.object(engines, "llm_local", return_value=dict(fake)):
            art = rewrite.run({
                "job_id": "t", "stage": "rewrite",
                "params": {"source_text": "今天教大家一个小技巧"},
            })
        self.assertIsNone(art.error)
        self.assertEqual((art.payload or {}).get("engine_source"), "local")
        self.assertEqual((art.payload or {}).get("llm_provider"), "local")
        self.assertTrue((art.payload or {}).get("rewritten_text"))


if __name__ == "__main__":
    unittest.main()
