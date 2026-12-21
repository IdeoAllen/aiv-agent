"""ADR-0018 控件接实与能力真值表单测。

不依赖真实 ffmpeg / 网络 / 4.0；验证「控件值 → 后端参数」的映射正确，
以及能力真值表能真正抓出「说接了其实没接」。
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import contract_audit
from adapters.contracts.rules import m40_style
from adapters.local import editor, engines


class TestUiStyleMapping(unittest.TestCase):
    def test_none_or_empty_falls_back_to_default(self):
        self.assertIsNone(m40_style.ass_style_from_ui({}))
        self.assertIsNone(m40_style.ass_style_from_ui(None))

    def test_hex_color_is_bgr_and_align_is_numpad(self):
        s = m40_style.ass_style_from_ui({
            "font": "AlibabaPuHuiTi-3-105-Heavy.ttf", "size": 72,
            "color": "#FF0000", "outline": "#00FF00", "shadow": "#0000FF",
            "outlineW": 4, "shadowX": 1, "shadowY": 3,
            "align": "右对齐", "margin": 90})
        self.assertEqual(s["fontname"], "AlibabaPuHuiTi-3-105-Heavy")
        self.assertEqual(s["fontsize"], 72)
        self.assertEqual(s["primary"], "&H000000FF")       # 红 → BGR
        self.assertEqual(s["outline_colour"], "&H0000FF00")  # 绿 → BGR
        self.assertEqual(s["alignment"], 3)
        self.assertEqual(s["outline"], 4)
        self.assertEqual(s["shadow"], 3)
        # ADR-0096：界面「左右边距」映射 MarginL/MarginR；垂直 MarginV 固定 180。
        self.assertEqual(s["margin_lr"], 90)
        self.assertEqual(s["margin_v"], 180)
        self.assertTrue(s["back"].startswith("&H80"))      # 保留半透明
        self.assertEqual(s["source"], "ui/style")

    def test_style_line_consumes_ui_style(self):
        s = m40_style.ass_style_from_ui({"size": 50, "color": "#123456"})
        line = m40_style.style_line(s)
        self.assertIn("Microsoft YaHei,50,&H00563412", line)

    def test_weird_values_are_clamped_not_crash(self):
        s = m40_style.ass_style_from_ui({"size": "abc", "outlineW": 999,
                                         "align": "未知"})
        self.assertEqual(s["fontsize"], 64)
        self.assertEqual(s["outline"], 20)
        self.assertEqual(s["alignment"], 2)

    def test_default_style_line_unchanged(self):
        self.assertIn("Microsoft YaHei,64", m40_style.DEFAULT_STYLE_LINE)


class TestEditorParamMapping(unittest.TestCase):
    def test_quality_default_keeps_historical_crf(self):
        self.assertEqual(editor._crf("中档", 21), 21)
        self.assertEqual(editor._crf(None, 23), 23)
        self.assertEqual(editor._crf("低档", 21), 28)
        self.assertEqual(editor._crf("高档", 21), 18)

    def test_volume_is_percent_and_clamped(self):
        self.assertEqual(editor._volume(25, 0.25), 0.25)
        self.assertEqual(editor._volume(100, 1.0), 1.0)
        self.assertEqual(editor._volume(999, 1.0), 2.0)
        self.assertEqual(editor._volume("bad", 0.25), 0.25)

    def test_cover_user_titles_override_auto_titles(self):
        self.assertEqual(editor._titles({"titles": ["自动1", "自动2"]}),
                         ("自动1", "自动2"))
        self.assertEqual(editor._titles({"titles": ["自动1", "自动2"],
                                         "title1": "我写的", "title2": "副标题"}),
                         ("我写的", "副标题"))
        self.assertEqual(editor._titles({"titles": ["自动1", "自动2"],
                                         "title2": "只有副标题"}),
                         ("", "只有副标题"))

    def test_lgpl_codec_quality_changes_bitrate(self):
        with patch.dict("os.environ", {"AIV_FFMPEG_VCODEC": "mpeg4"}):
            low = engines.ffmpeg_video_opts(28)
            mid = engines.ffmpeg_video_opts(21)
            high = engines.ffmpeg_video_opts(18)
        self.assertIn("1800k", low)
        self.assertIn("3500k", mid)
        self.assertIn("5500k", high)
        for o in (low, mid, high):
            self.assertNotIn("-crf", o)
            self.assertNotIn("-preset", o)


class TestContractAudit(unittest.TestCase):
    def test_real_table_passes(self):
        r = contract_audit.audit()
        self.assertTrue(r["ok"], r.get("issues"))
        self.assertEqual(r["broken"], [])
        self.assertEqual(r["wired_verified"], r["by_status"]["wired"])
        self.assertTrue(r["ui_annotated"])
        self.assertGreater(r["ui_only_count"], 0)

    def test_broken_wired_entry_is_detected(self):
        """注入一个不存在的 wired 项 → 必须判 FAIL（这是门禁的意义）。"""
        cap = json.loads(contract_audit.CAP.read_text(encoding="utf-8"))
        cap["controls"].append({
            "path": "fake.control", "status": "wired",
            "frontend_key": "__NO_SUCH_FRONTEND_KEY__",
            "backend_key": "__NO_SUCH_BACKEND_KEY__"})
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "cap.json"
            p.write_text(json.dumps(cap, ensure_ascii=False), encoding="utf-8")
            with patch.object(contract_audit, "CAP", p):
                r = contract_audit.audit()
        self.assertFalse(r["ok"])
        self.assertEqual(len(r["broken"]), 1)
        self.assertEqual(r["broken"][0]["path"], "fake.control")
        self.assertEqual(len(r["broken"][0]["missing"]), 2)


if __name__ == "__main__":
    unittest.main()
