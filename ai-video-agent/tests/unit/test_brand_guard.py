"""品牌门禁单测（ADR-0019）· 不依赖真实 ffmpeg / 真实品牌资产。

覆盖：
  1. 禁用词表不误伤兼容引擎协议字段与版本号
  2. 真品牌词必被拦截（注入临时目录）
  3. 白名单文件按设计排除
  4. 当前仓库实际状态 PASS、manifest / 隔离状态合规
  5. 注入品牌违规时 release_gate 会把它变成硬阻断
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import brand_guard  # noqa: E402
import release_gate  # noqa: E402


class TestBannedWords(unittest.TestCase):
    def test_protocol_fields_are_not_banned(self):
        """接口字段名 / 环境变量名 / 版本代号必须保留，不能误伤。"""
        safe = (
            "metahuman_name AIV_METAHUMAN_URL DEFAULT_METAHUMAN_URL "
            "meta_human_video metaHumanVideo metahuman_proxy metahuman_avatar "
            "AIV_M40_DISABLE 4.0 ADR-0004 v4.0 "
            "抖音 instagram MiniMax 阿里云 ElevenLabs"
        )
        self.assertEqual(brand_guard.hits_in(safe), [])

    def test_real_brand_words_are_banned(self):
        for word in ("KrLongAI", "qiboshi", "创舰", "metahuman4",
                     "口播智能体", "星际控制台", "灵感成片", "ChunriCanvas"):
            with self.subTest(word=word):
                hits = brand_guard.hits_in(f"// 注释里出现 {word} 用于测试")
                self.assertTrue(hits, f"{word} 未被拦截")
                self.assertEqual(hits[0]["word"].lower(), word.lower())

    def test_case_insensitive(self):
        self.assertTrue(brand_guard.hits_in("KRLONGAI.EXE"))
        self.assertTrue(brand_guard.hits_in("METAHUMAN4"))


class TestScan(unittest.TestCase):
    def test_injected_brand_word_is_detected(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            (tmp / "adapters").mkdir()
            f = tmp / "adapters" / "leak.py"
            f.write_text("# KrLongAI 残留\n", encoding="utf-8")
            with mock.patch.object(brand_guard, "ROOT", tmp):
                hits = brand_guard.scan(["adapters"])
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0]["file"], "adapters/leak.py")
            self.assertEqual(hits[0]["word"].lower(), "krlongai")

    def test_whitelist_file_is_excluded(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            (tmp / "scripts").mkdir()
            (tmp / "scripts" / "brand_guard.py").write_text(
                "# KrLongAI 词表持有者\n", encoding="utf-8")
            (tmp / "docs").mkdir()
            (tmp / "docs" / "x.md").write_text("创舰", encoding="utf-8")
            with mock.patch.object(brand_guard, "ROOT", tmp):
                self.assertEqual(brand_guard.scan(["scripts"]), [])
                self.assertEqual(len(brand_guard.scan(["docs"])), 1)

    def test_binary_like_files_are_skipped(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            (tmp / "app").mkdir()
            (tmp / "app" / "x.png").write_bytes(b"\x89PNG\r\n")
            with mock.patch.object(brand_guard, "ROOT", tmp):
                self.assertEqual(brand_guard.scan(["app"]), [])


class TestCurrentRepo(unittest.TestCase):
    def test_audit_passes(self):
        rep = brand_guard.audit()
        # 发布阻断口径：Tier1 随包代码 / 公开目录 logo / manifest / 隔离状态为空。
        self.assertTrue(rep["ok"], rep["violations"])
        self.assertEqual(rep["tier1_text_hits"], [])
        self.assertEqual(rep["filename_hits"], [])
        self.assertTrue(rep["manifest"]["ok"], rep["manifest"])
        self.assertTrue(rep["quarantine"].get("ok"), rep["quarantine"])
        # Tier2（docs/scripts/tests 历史溯源文档）属告警层，不进 violations、不阻断；
        # 命中仅在报告里登记，故不要求 tier2_text_hits 为空。
        self.assertIsInstance(rep["tier2_text_hits"], list)

    def test_manifest_is_clean(self):
        mf = brand_guard.manifest_check()
        self.assertTrue(mf["ok"], mf)
        self.assertTrue(mf["all_items_have_license"])
        self.assertTrue(mf["source_neutral"])
        self.assertEqual(mf["brand_icon_items"], [])

    def test_quarantine_is_done(self):
        self.assertTrue(brand_guard.quarantine_check().get("ok"))


class TestReleaseGateIntegration(unittest.TestCase):
    def test_brand_violation_becomes_blocking(self):
        fake = {"ok": False, "manifest": {"license_summary": {}},
                "tier1_text_hits": [{"file": "x", "word": "krlongai", "count": 1}],
                "tier2_text_hits": [], "filename_hits": [],
                "quarantine": {"ok": True},
                "violations": [{"file": "x", "word": "krlongai", "count": 1}]}
        with mock.patch.object(release_gate.brand_guard, "audit", return_value=fake):
            rep = release_gate.build_report(allow_gpl=True,
                                            allow_unverified_assets=True,
                                            version_text="configuration: --enable-gpl",
                                            enc_text=" V..... libx264")
        self.assertFalse(rep["ok"])
        self.assertTrue(any("品牌门禁未通过" in b for b in rep["blocking"]))

    def test_unverified_assets_block_by_default_but_can_be_allowed(self):
        kwargs = dict(version_text="configuration: --enable-gpl",
                      enc_text=" V..... libx264", allow_gpl=True)
        blocked = release_gate.build_report(**kwargs)
        self.assertTrue(any("授权未核实" in b for b in blocked["blocking"]))
        allowed = release_gate.build_report(allow_unverified_assets=True, **kwargs)
        self.assertFalse(any("授权未核实" in b for b in allowed["blocking"]))
        self.assertTrue(any("授权未核实" in w for w in allowed["warnings"]))


if __name__ == "__main__":
    unittest.main()
