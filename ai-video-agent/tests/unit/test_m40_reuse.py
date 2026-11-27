"""ADR-0014 回归保护：4.0 提示词/Skill/规则复用。

覆盖：标题提示词对齐、4.0 原始输出格式兼容、自定义改写模式、
合规扫描、字幕样式映射与路径白名单。全部离线，不连 LLM / 不连 4.0。
"""
from __future__ import annotations

import os
import unittest
from pathlib import Path
from unittest.mock import patch

from adapters.contracts.rules import compliance, m40_style
from adapters.local import rewrite

PROMPTS = Path(__file__).resolve().parents[2] / "adapters" / "contracts" / "prompts"

M40_TITLE_SYSTEM = (
    "你是一名抖音爆款文案标题和话题总结工程师，根据我给你的文案，"
    "总结文案的主题和话题标签，严格遵循以下协议执行总结：")


class TestTitlePrompt(unittest.TestCase):
    def test_system_verbatim_from_4o(self):
        sys_p, user_p = rewrite._load_prompt("title.md")
        self.assertIn(M40_TITLE_SYSTEM, sys_p)
        self.assertIn("字数不超过20个字", sys_p)
        self.assertIn("3-5个相关的话题标签", sys_p)
        self.assertIn("标题和话题之间用空格分隔", sys_p)
        # 输出协议适配：User 段覆盖为 JSON 契约
        self.assertIn('"titles"', user_p)
        self.assertIn('"topics"', user_p)
        self.assertNotIn("{{platform}}", user_p)

    def test_parse_4o_space_format(self):
        r = rewrite._parse_titles(
            "锁车后车窗自动降一半 用车技巧 车窗故障 汽车知识 车主必看 用车干货")
        self.assertEqual(r["titles"], ["锁车后车窗自动降一半"])
        self.assertEqual(len(r["topics"]), 5)
        self.assertIn("车窗故障", r["topics"])

    def test_parse_json_contract(self):
        r = rewrite._parse_titles(
            '{"titles":["A","B"],"topics":["t1","t2","t3","t4","t5"]}')
        self.assertEqual(r["titles"], ["A", "B"])
        self.assertEqual(len(r["topics"]), 5)


class TestCustomRewriteSkill(unittest.TestCase):
    def test_smart_ignores_custom_prompt(self):
        self.assertIsNone(rewrite._custom_system(
            {"rewrite_mode": "smart", "custom_prompt": "X"}))

    def test_custom_returns_user_prompt(self):
        self.assertEqual(rewrite._custom_system(
            {"rewrite_mode": "custom", "custom_prompt": "  X  "}), "X")

    def test_custom_empty_falls_back_to_smart(self):
        self.assertIsNone(rewrite._custom_system(
            {"rewrite_mode": "custom", "custom_prompt": "  "}))

    def test_clean_custom_preserves_newlines(self):
        raw = "```\n第一句。\n第二句。\n```"
        self.assertEqual(rewrite._clean_custom(raw), "第一句。\n第二句。")

    def test_run_custom_uses_custom_system(self):
        """真跑 rewrite.run，mock LLM 调用，断言 System 被替换且不清洗格式。"""
        seen = {}

        def fake_llm(system, user, **kw):
            seen["system"] = system
            seen["user"] = user
            return {"text": "第一行。\n第二行。", "provider": "local",
                    "engine_source": "local", "base_url": "http://127.0.0.1:11434",
                    "model": "qwen2.5vl:7b", "elapsed_sec": 0.1}

        with patch.object(rewrite, "_llm_call", side_effect=fake_llm):
            art = rewrite.run({
                "job_id": "t", "stage": "rewrite",
                "params": {"source_text": "今天讲一下怎么用录音出短视频。",
                           "persona_info": "身份：【女】，【小吃店老板兼主厨】。",
                           "rewrite_mode": "custom",
                           "custom_prompt": "你是口播编辑，输出两行短句。"},
                "artifacts_dir": "data/test_m40_reuse"})
        self.assertIsNone(art.error)
        p = art.payload or {}
        self.assertEqual(seen["system"], "你是口播编辑，输出两行短句。")
        self.assertIn("小吃店老板兼主厨", seen["user"])  # 人设照常注入
        self.assertEqual(p["rewrite_mode"], "custom")
        self.assertEqual(p["prompt"], "compat/custom（兼容引擎增强）")
        self.assertEqual(p["rewritten_text"], "第一行。\n第二行。")
        self.assertIn("compliance", p)


class TestCompliance(unittest.TestCase):
    def test_flags_absolute_and_sensitive(self):
        r = compliance.scan("这是最好的产品，100%有效，稳赚不赔")
        self.assertFalse(r["passed"])
        self.assertIn("最好", r["absolute_terms"])
        self.assertIn("100%", r["absolute_terms"])
        self.assertIn("稳赚", r["sensitive_terms"])
        self.assertEqual(r["rules_version"], compliance.RULES_VERSION)

    def test_clean_text_passes(self):
        self.assertTrue(compliance.scan("今天讲一下怎么用录音自动出短视频")["passed"])

    def test_smart_run_carries_compliance(self):
        def fake_llm(system, user, **kw):
            return {"text": "这是一段干净的改写文案，讲清楚怎么用录音出片。",
                    "provider": "local", "engine_source": "local",
                    "base_url": "http://127.0.0.1:11434",
                    "model": "qwen2.5vl:7b", "elapsed_sec": 0.1}

        with patch.object(rewrite, "_llm_call", side_effect=fake_llm):
            art = rewrite.run({
                "job_id": "t2", "stage": "rewrite",
                "params": {"source_text": "今天讲一下怎么用录音出短视频。",
                           "rewrite_mode": "smart"},
                "artifacts_dir": "data/test_m40_reuse"})
        p = art.payload or {}
        self.assertEqual(p["prompt"], "compat/prompt1（兼容引擎增强）")
        self.assertEqual(p["rewrite_mode"], "smart")
        self.assertTrue(p["compliance"]["passed"])


class TestM40Style(unittest.TestCase):
    def test_mapping(self):
        s = m40_style.ass_style("template3/subtitle.json")
        self.assertIsNotNone(s)
        self.assertEqual(s["fontname"], "XiangcuiDengcusong")
        self.assertEqual(s["fontsize"], 83)
        self.assertEqual(s["alignment"], 8)          # TopCenter
        self.assertTrue(s["primary"].startswith("&H00"))
        self.assertTrue(s["source"].startswith("compat/"))

    def test_path_whitelist(self):
        self.assertIsNone(m40_style.ass_style("../../etc/passwd"))
        self.assertIsNone(m40_style.ass_style(""))
        self.assertIsNone(m40_style.ass_style("no-such.json"))

    def test_style_line(self):
        s = m40_style.ass_style("template1/subtitle.json")
        line = m40_style.style_line(s)
        self.assertTrue(line.startswith("Style: Default,"))
        self.assertEqual(len(line.split(",")), 23)


if __name__ == "__main__":
    unittest.main()
