"""云唇形预算台账：纯离线 SQLite 测试，绝不发起云调用。"""
from __future__ import annotations

import importlib
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

TMP = Path(tempfile.mkdtemp(prefix="aiv-cloud-budget-"))
os.environ["AIV_DATA_DIR"] = str(TMP)

from app import db  # noqa: E402
from app.services import cloud_budget, scheduler  # noqa: E402
from adapters.local import avatar, self_lipsync  # noqa: E402


class TestCloudLipsyncBudget(unittest.TestCase):
    def setUp(self):
        try:
            self.budget = importlib.import_module("app.services.cloud_budget")
        except ModuleNotFoundError:
            self.fail("缺少 app.services.cloud_budget 预算模块")
        self.conn = db.init(TMP / f"{self._testMethodName}.db")

    def tearDown(self):
        self.conn.close()

    def test_estimate_uses_conservative_provider_rates(self):
        self.assertEqual(self.budget.estimate_cost_milli("mediakit", 1), 1000)
        self.assertEqual(self.budget.estimate_cost_milli("mediakit", 60), 1000)
        self.assertEqual(self.budget.estimate_cost_milli("mediakit", 61), 2000)
        self.assertEqual(self.budget.estimate_cost_milli("dashscope", 1), 80)
        self.assertEqual(self.budget.estimate_cost_milli("dashscope", 60), 4800)

    def test_single_job_limit_accumulates_all_attempts(self):
        # 单条上限按模块默认值折算能烧满的次数，避免把具体金额写死在用例里
        n = self.budget.JOB_LIMIT_MILLI_CNY // 4800
        for _ in range(n):
            self.budget.authorize(self.conn, "job-1", "dashscope", 60,
                                  billing_day="2026-12-14")
        with self.assertRaises(self.budget.CloudBudgetError) as cm:
            self.budget.authorize(self.conn, "job-1", "mediakit", 60,
                                  billing_day="2026-12-14")
        self.assertEqual(cm.exception.code, "JOB_COST_LIMIT")
        rows = self.conn.execute(
            "SELECT COUNT(*) AS n FROM cloud_lipsync_costs WHERE job_id='job-1'"
        ).fetchone()
        self.assertEqual(rows["n"], n, "被阻断的尝试不得写入台账")

    def test_daily_limit_is_global_across_jobs(self):
        n = self.budget.DAILY_LIMIT_MILLI_CNY // 4800
        for i in range(n):
            self.budget.authorize(self.conn, f"job-{i}", "dashscope", 60,
                                  billing_day="2026-12-14")
        with self.assertRaises(self.budget.CloudBudgetError) as cm:
            self.budget.authorize(self.conn, "job-other-user", "dashscope", 60,
                                  billing_day="2026-12-14")
        self.assertEqual(cm.exception.code, "DAILY_BUDGET_EXCEEDED")

    def test_new_billing_day_allows_spend_again(self):
        n = self.budget.DAILY_LIMIT_MILLI_CNY // 4800
        for i in range(n):
            self.budget.authorize(self.conn, f"job-{i}", "dashscope", 60,
                                  billing_day="2026-12-14")
        result = self.budget.authorize(self.conn, "job-next-day", "dashscope", 60,
                                       billing_day="2026-12-15")
        self.assertEqual(result["cost_milli_cny"], 4800)


class TestPaidCallGuard(unittest.TestCase):
    def test_dashscope_budget_denial_happens_before_adapter_run(self):
        with patch.object(self_lipsync, "_dashscope_key", return_value="sk-test"), \
             patch.object(cloud_budget, "authorize_for_audio",
                          side_effect=cloud_budget.CloudBudgetError(
                              "JOB_COST_LIMIT", "单条预算不足")), \
             patch("adapters.cloud.lipsync_dashscope.run",
                   return_value={"raw_mp4": "raw.mp4"}) as cloud_run, \
             patch.object(self_lipsync, "_transcode"):
            with self.assertRaises(cloud_budget.CloudBudgetError):
                self_lipsync._run_dashscope(
                    "video.mp4", "voice.wav", "out.mp4", "ffmpeg", "job-1", {})
        cloud_run.assert_not_called()

    def test_mediakit_budget_denial_happens_before_adapter_run(self):
        with patch.object(self_lipsync, "_mediakit_key", return_value="mk-test"), \
             patch.object(cloud_budget, "authorize_for_audio",
                          side_effect=cloud_budget.CloudBudgetError(
                              "DAILY_BUDGET_EXCEEDED", "日预算不足")), \
             patch("adapters.cloud.lipsync_mediakit.run",
                   return_value={"raw_mp4": "raw.mp4"}) as cloud_run, \
             patch.object(self_lipsync, "_transcode"):
            with self.assertRaises(cloud_budget.CloudBudgetError):
                self_lipsync._run_mediakit(
                    "video.mp4", "voice.wav", "out.mp4", "ffmpeg", "job-1", {})
        cloud_run.assert_not_called()

    def test_avatar_does_not_swallow_budget_error_into_static_fallback(self):
        err = cloud_budget.CloudBudgetError("JOB_COST_LIMIT", "单条预算不足")
        with patch.object(avatar, "_pick_wav", return_value="voice.wav"), \
             patch.object(self_lipsync, "provider", return_value="mediakit"), \
             patch.object(avatar, "_default_avatar_video", return_value="avatar.mp4"), \
             patch.object(self_lipsync, "run", side_effect=err), \
             patch("adapters.local.m40.ensure_running", return_value=False), \
             patch.object(avatar, "_photo_composite",
                          return_value={"engine": "photo", "duration": 1,
                                        "elapsed_sec": 0}):
            with self.assertRaises(cloud_budget.CloudBudgetError):
                avatar.run({"job_id": "job-1", "stage": "avatar", "params": {}})

    def test_budget_error_never_falls_back_to_another_paid_engine(self):
        video = TMP / "guard-video.mp4"
        audio = TMP / "guard-voice.wav"
        out = TMP / "guard-out.mp4"
        video.write_bytes(b"video")
        audio.write_bytes(b"audio")
        err = cloud_budget.CloudBudgetError(
            "DAILY_BUDGET_EXCEEDED", "日预算不足，请明日重试")

        def unexpected_fallback(video, audio, out_mp4, *args, **kwargs):
            Path(out_mp4).write_bytes(b"x" * 20_000)
            return {"engine": "cloud/dashscope", "frames": 0}

        with patch.object(self_lipsync, "provider", return_value="mediakit"), \
             patch.object(self_lipsync, "_cloud_candidates",
                          return_value=["mediakit", "dashscope"]), \
             patch.object(self_lipsync, "_run_mediakit", side_effect=err), \
             patch.object(self_lipsync, "_run_dashscope",
                          side_effect=unexpected_fallback) as fallback, \
             patch.object(self_lipsync, "_duration_of", return_value=1.0):
            with self.assertRaises(cloud_budget.CloudBudgetError):
                self_lipsync.run(
                    video_path=str(video), audio_path=str(audio),
                    out_mp4=str(out), ffmpeg="ffmpeg", job_tag="job-1")
        fallback.assert_not_called()


class TestLipsyncKeyPreflight(unittest.TestCase):
    def test_unrelated_cloud_key_does_not_pass_lipsync_preflight(self):
        self.assertTrue(hasattr(scheduler, "_key_ok_for_stage"),
                        "缺少 stage 级云唇形 Key 预检")
        decision = {"profile": "cloud", "provider": "mediakit"}
        with patch("license.keyring.get_api_key", return_value=""), \
             patch.object(self_lipsync, "_cloud_candidates", return_value=[]):
            self.assertFalse(scheduler._key_ok_for_stage(
                "avatar", decision, default_key_ok=True))

    def test_available_fallback_lipsync_key_passes_preflight(self):
        self.assertTrue(hasattr(scheduler, "_key_ok_for_stage"),
                        "缺少 stage 级云唇形 Key 预检")
        decision = {"profile": "cloud", "provider": "mediakit"}
        with patch("license.keyring.get_api_key", return_value=""), \
             patch.object(self_lipsync, "provider", return_value="dashscope"), \
             patch.object(self_lipsync, "_cloud_candidates",
                          return_value=["dashscope"]):
            self.assertTrue(scheduler._key_ok_for_stage(
                "avatar", decision, default_key_ok=False))

    def test_explicit_provider_without_key_cannot_use_fallback_to_pass(self):
        decision = {"profile": "cloud", "provider": "dashscope"}
        with patch("license.keyring.get_api_key", return_value=""), \
             patch.object(self_lipsync, "provider", return_value=""), \
             patch.object(self_lipsync, "_cloud_candidates",
                          return_value=["mediakit"]):
            self.assertFalse(scheduler._key_ok_for_stage(
                "avatar", decision, default_key_ok=True))


if __name__ == "__main__":
    unittest.main(verbosity=2)
