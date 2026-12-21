"""发布包素材净化单测（ADR-0019 · 素材授权闭环第 1 步）。

不碰真实 app/static_media、不写项目目录，全部在临时目录里跑。
重点验证：
  - 白名单只放行 self-owned / free-commercial
  - 发布目录实测能拦住「夹带文件 / 篡改 / manifest 回潮」
  - 门禁检查对象切换为真分发的目录（不是放宽，未指定时仍阻断）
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

import build_release_media as brm  # noqa: E402
import release_gate  # noqa: E402

GPLV3 = ("ffmpeg version 8.1.2-full_build-www.gyan.dev\n"
         "configuration: --enable-gpl --enable-version3 --enable-libx264\n")
ENCODERS_GPL = ("Encoders:\n"
                " V....D libx264           H.264 encoder\n"
                " V....D mpeg4             MPEG-4 part 2\n")


class TestClassifyAndPlan(unittest.TestCase):
    def test_whitelist_is_9_and_excluded_is_22(self):
        allowed, excluded = brm.classify()
        # 白名单 11 = 原 9 项自有素材 + 成哥坐姿HD 的封面与影像（高清默认形象）
        self.assertEqual(len(allowed), 11)
        self.assertEqual(len(excluded), 22)
        self.assertTrue(all(i["license"] in brm.ALLOWED_LICENSES
                            for i in allowed))
        self.assertTrue(all(i["license"] == "unverified" for i in excluded))

    def test_plan_is_readonly(self):
        before = {str(p): p.stat().st_mtime
                  for p in (ROOT / "app" / "static_media").rglob("*")
                  if p.is_file()}
        rep = brm.plan()
        self.assertTrue(rep["source_files_untouched"])
        self.assertEqual(rep["will_bundle"], 11)
        self.assertEqual(rep["will_exclude"], 22)
        after = {str(p): p.stat().st_mtime
                 for p in (ROOT / "app" / "static_media").rglob("*")
                 if p.is_file()}
        self.assertEqual(before, after)


class TestBuildAndVerify(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out = Path(self.tmp.name) / "release_media"

    def test_build_then_verify_pass(self):
        brm.build(self.out)
        rep = brm.verify_dir(self.out)
        self.assertTrue(rep["ok"], rep["issues"])
        self.assertEqual(rep["files"], 11)
        self.assertEqual(rep["bundled"], 11)
        self.assertEqual(rep["excluded"], 22)

    def test_verify_rejects_extra_file(self):
        brm.build(self.out)
        (self.out / "bgm" / "培训欢快BGM.mp3").parent.mkdir(
            parents=True, exist_ok=True)
        (self.out / "bgm" / "培训欢快BGM.mp3").write_bytes(b"leaked")
        rep = brm.verify_dir(self.out)
        self.assertFalse(rep["ok"])
        self.assertTrue(any("白名单之外" in i for i in rep["issues"]))

    def test_verify_rejects_tampered_file(self):
        brm.build(self.out)
        target = self.out / "fonts" / "得意黑.otf"
        with target.open("ab") as f:
            f.write(b"tampered")
        rep = brm.verify_dir(self.out)
        self.assertFalse(rep["ok"])
        self.assertTrue(any("校验不匹配" in i for i in rep["issues"]))

    def test_verify_rejects_unverified_in_clean_manifest(self):
        brm.build(self.out)
        mf = self.out / "manifest.json"
        m = json.loads(mf.read_text(encoding="utf-8"))
        m["items"][0]["license"] = "unverified"
        mf.write_text(json.dumps(m, ensure_ascii=False), encoding="utf-8")
        rep = brm.verify_dir(self.out)
        self.assertFalse(rep["ok"])
        self.assertTrue(any("仍含 unverified" in i for i in rep["issues"]))

    def test_source_dir_untouched_after_build(self):
        before = {str(p): (p.stat().st_size, p.stat().st_mtime)
                  for p in (ROOT / "app" / "static_media").rglob("*")
                  if p.is_file()}
        brm.build(self.out)
        after = {str(p): (p.stat().st_size, p.stat().st_mtime)
                 for p in (ROOT / "app" / "static_media").rglob("*")
                 if p.is_file()}
        self.assertEqual(before, after)


class TestGateBundleMedia(unittest.TestCase):
    def _gate(self, bundle_media: str = ""):
        with patch.object(release_gate, "_weights",
                          return_value={"backend": "gguf",
                                        "gguf_exists": True,
                                        "llama_cpp_installed": True}), \
             patch.object(release_gate, "_runtime",
                          return_value={"fastapi": True, "uvicorn": True,
                                        "PIL": True}), \
             patch.object(release_gate, "_blacklist_hits", return_value=[]):
            return release_gate.build_report(
                version_text=GPLV3, enc_text=ENCODERS_GPL,
                allow_gpl=True, bundle_media=bundle_media)

    def test_without_bundle_still_blocks(self):
        rep = self._gate()
        unverified = rep["assets"]["unverified"]
        self.assertTrue(any("素材" in b and f"{unverified} 项" in b
                            for b in rep["blocking"]))
        self.assertFalse(rep["ok"])

    def test_clean_bundle_clears_asset_block(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        out = Path(tmp.name) / "release_media"
        brm.build(out)
        rep = self._gate(bundle_media=str(out))
        self.assertTrue(rep["ok"], rep["blocking"])
        self.assertTrue(any("发布目录实测 PASS" in w for w in rep["warnings"]))
        self.assertTrue(rep["assets"]["bundle_media"]["ok"])

    def test_bad_bundle_adds_hard_block(self):
        rep = self._gate(bundle_media="no_such_release_dir_xyz")
        self.assertFalse(rep["ok"])
        self.assertTrue(any("发布目录素材实测未通过" in b
                            for b in rep["blocking"]))


if __name__ == "__main__":
    unittest.main()
