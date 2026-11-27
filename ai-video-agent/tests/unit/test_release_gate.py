"""ADR-0017 发布前合规门禁单测。

全部用伪造的 ffmpeg 输出注入，不依赖真实 ffmpeg、不发网络请求、
不修改用户环境。重点覆盖「换 LGPL exe 但忘改编码器」这个真实陷阱。
"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import release_gate
from adapters.local import engines

GPLV3 = ("ffmpeg version 8.1.2-full_build-www.gyan.dev\n"
         "configuration: --enable-gpl --enable-version3 --enable-libx264 "
         "--enable-libass --enable-static\n"
         "libavutil 60.26.102")
GPLV2 = ("ffmpeg version N-123\n"
         "configuration: --enable-gpl --enable-libx264\n")
NONFREE = ("ffmpeg version N-123\n"
           "configuration: --enable-nonfree --enable-gpl --enable-libfdk-aac\n")
LGPL_EXPLICIT = ("ffmpeg version N-123-gpl-none\n"
                 "configuration: --enable-lgplv3 --enable-libopenh264 "
                 "--enable-libass --enable-static\n")
LGPL_INFERRED = ("ffmpeg version N-123\n"
                 "configuration: --enable-shared --enable-libopenh264\n")
NO_CONFIG = "ffmpeg version N-123\nbuilt with gcc 12\n"

ENCODERS_GPL = ("Encoders:\n"
                " V....D libx264           H.264 encoder (codec h264)\n"
                " V....D libx265           H.265 encoder (codec hevc)\n"
                " V....D mpeg4             MPEG-4 part 2\n"
                " A..... aac               AAC (Advanced Audio Coding)\n")
ENCODERS_LGPL = ("Encoders:\n"
                 " V....D libopenh264       OpenH264 H.264\n"
                 " V....D mpeg4             MPEG-4 part 2\n"
                 " A..... aac               AAC\n")


class TestLicenseClassification(unittest.TestCase):
    def test_gplv3_not_redistributable(self):
        r = release_gate.classify_license(GPLV3)
        self.assertEqual(r["license_class"], "gplv3")
        self.assertFalse(r["redistributable"])
        self.assertEqual(r["confidence"], "explicit")
        self.assertIn("--enable-version3", r["flags"])

    def test_gpl_without_version3_is_gplv2plus(self):
        self.assertEqual(release_gate.classify_license(GPLV2)["license_class"],
                         "gplv2+")

    def test_nonfree_is_hard_block(self):
        r = release_gate.classify_license(NONFREE)
        self.assertEqual(r["license_class"], "nonfree")
        self.assertFalse(r["redistributable"])

    def test_lgpl_explicit(self):
        r = release_gate.classify_license(LGPL_EXPLICIT)
        self.assertEqual(r["license_class"], "lgpl")
        self.assertTrue(r["redistributable"])
        self.assertEqual(r["confidence"], "explicit")

    def test_lgpl_inferred_is_honest_about_evidence(self):
        r = release_gate.classify_license(LGPL_INFERRED)
        self.assertEqual(r["license_class"], "lgpl")
        self.assertEqual(r["confidence"], "inferred")
        self.assertIn("人工复核", r["reason"])

    def test_missing_output_is_unknown(self):
        for t in (None, "", NO_CONFIG):
            self.assertEqual(release_gate.classify_license(t)["license_class"],
                             "unknown")


class TestEncoderParsing(unittest.TestCase):
    def test_parses_real_layout(self):
        self.assertIn("libx264", release_gate.parse_encoders(ENCODERS_GPL))
        self.assertIn("aac", release_gate.parse_encoders(ENCODERS_GPL))

    def test_empty_output(self):
        self.assertEqual(release_gate.parse_encoders(None), set())
        self.assertEqual(release_gate.parse_encoders(""), set())


class TestVcodecConfig(unittest.TestCase):
    """默认行为逐字不变；LGPL 场景参数必须一起换。"""

    def test_default_is_historical_command(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AIV_FFMPEG_VCODEC", None)
            self.assertEqual(engines.ffmpeg_vcodec(), "libx264")
            self.assertEqual(
                engines.ffmpeg_video_opts(21),
                ["-c:v", "libx264", "-preset", "veryfast",
                 "-crf", "21", "-pix_fmt", "yuv420p"])

    def test_crf_is_passed_through(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AIV_FFMPEG_VCODEC", None)
            opts = engines.ffmpeg_video_opts(23)
            self.assertEqual(opts[opts.index("-crf") + 1], "23")

    def test_lgpl_codec_drops_x264_only_flags(self):
        with patch.dict(os.environ, {"AIV_FFMPEG_VCODEC": "mpeg4"}):
            opts = engines.ffmpeg_video_opts(21)
            self.assertEqual(opts[1], "mpeg4")
            self.assertNotIn("-preset", opts)
            self.assertNotIn("-crf", opts)
            self.assertIn("-b:v", opts)

    def test_x265_keeps_preset_and_crf(self):
        with patch.dict(os.environ, {"AIV_FFMPEG_VCODEC": "libx265"}):
            opts = engines.ffmpeg_video_opts(21)
            self.assertIn("-preset", opts)
            self.assertIn("-crf", opts)

    def test_runtime_switch_after_import(self):
        with patch.dict(os.environ, {"AIV_FFMPEG_VCODEC": "mpeg4"}):
            self.assertEqual(engines.ffmpeg_vcodec(), "mpeg4")
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AIV_FFMPEG_VCODEC", None)
            self.assertEqual(engines.ffmpeg_vcodec(), "libx264")


class TestBuildReport(unittest.TestCase):
    """注入伪造输出，确定性验证门禁逻辑。"""

    def _report(self, *, version, encoders, vcodec=None, allow_gpl=False):
        env = {} if vcodec is None else {"AIV_FFMPEG_VCODEC": vcodec}
        with patch.dict(os.environ, env, clear=False), \
             patch.object(release_gate, "_weights",
                          return_value={"backend": "gguf",
                                        "gguf_exists": True,
                                        "llama_cpp_installed": True}), \
             patch.object(release_gate, "_runtime",
                          return_value={"fastapi": True, "uvicorn": True,
                                        "PIL": True}), \
             patch.object(release_gate, "_blacklist_hits", return_value=[]):
            if vcodec is None:
                os.environ.pop("AIV_FFMPEG_VCODEC", None)
            return release_gate.build_report(
                version_text=version, enc_text=encoders,
                allow_gpl=allow_gpl,
                # 本文件聚焦 ffmpeg 许可证 / 编码器判据；素材授权由
                # test_brand_guard.py 单独覆盖，此处显式放行避免耦合。
                allow_unverified_assets=True)

    def test_lgpl_with_matching_codec_passes(self):
        r = self._report(version=LGPL_EXPLICIT, encoders=ENCODERS_LGPL,
                         vcodec="mpeg4")
        self.assertTrue(r["ok"], r["blocking"])
        self.assertEqual(r["license"]["license_class"], "lgpl")
        self.assertTrue(r["vcodec_available"])

    def test_lgpl_without_x264_blocks_when_codec_not_switched(self):
        """换 LGPL exe 但忘改 AIV_FFMPEG_VCODEC —— 必须拦住。"""
        r = self._report(version=LGPL_EXPLICIT, encoders=ENCODERS_LGPL)
        self.assertFalse(r["ok"])
        self.assertFalse(r["vcodec_available"])
        self.assertTrue(any("不存在" in b for b in r["blocking"]))

    def test_gpl_blocks_by_default_and_can_be_downgraded(self):
        r = self._report(version=GPLV3, encoders=ENCODERS_GPL)
        self.assertFalse(r["ok"])
        self.assertTrue(any("gplv3" in b for b in r["blocking"]))
        r2 = self._report(version=GPLV3, encoders=ENCODERS_GPL,
                          allow_gpl=True)
        self.assertTrue(r2["ok"])
        self.assertTrue(any("gplv3" in w for w in r2["warnings"]))

    def test_unknown_version_blocks(self):
        r = self._report(version=None, encoders=ENCODERS_GPL)
        self.assertFalse(r["ok"])
        self.assertTrue(any("无法判定" in b for b in r["blocking"]))

    def test_fix_plan_requires_e2e_not_just_swapping_binary(self):
        self.assertIn("E2E", release_gate.FIX_PLAN["step_5"])
        self.assertIn("AIV_FFMPEG_VCODEC",
                      release_gate.FIX_PLAN["env_for_lgpl"])


if __name__ == "__main__":
    unittest.main()
