"""嘴部 ROI 只观测门禁：ffmpeg/PIL/numpy 全部离线打桩。"""
from __future__ import annotations

import importlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.services import mouth_roi_quality
from adapters.local import avatar, self_lipsync

TMP = Path(tempfile.mkdtemp(prefix="aiv-mouth-roi-"))


def _png(array: np.ndarray) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(array.astype(np.uint8), mode="L").save(buf, format="PNG")
    return buf.getvalue()


class TestMouthRoiQuality(unittest.TestCase):
    def setUp(self):
        try:
            self.quality = importlib.import_module("app.services.mouth_roi_quality")
        except ModuleNotFoundError:
            self.fail("缺少 app.services.mouth_roi_quality 观测模块")
        self.video = TMP / f"{self._testMethodName}.mp4"
        self.video.write_bytes(b"fake-video")
        os.environ.pop("AIV_MOUTH_ROI", None)

    def tearDown(self):
        os.environ.pop("AIV_MOUTH_ROI", None)

    def test_roi_parser_requires_bounded_normalized_xywh(self):
        self.assertEqual(self.quality.parse_roi("0.1,0.2,0.3,0.4"),
                         (0.1, 0.2, 0.3, 0.4))
        for value in ("", "0.1,0.2,0.3", "0,0,0,0.2",
                      "0.8,0.8,0.3,0.3", "nan,0.2,0.3,0.4"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.quality.parse_roi(value)

    def test_unconfigured_roi_is_unavailable_without_spawning_ffmpeg(self):
        with patch.object(self.quality.subprocess, "run") as run:
            result = self.quality.inspect_video(str(self.video))
        self.assertEqual(result["status"], "unavailable")
        self.assertEqual(result["reason"], "roi_not_configured")
        self.assertEqual(result["action"], "observe_only")
        run.assert_not_called()

    def test_observes_brightness_sharpness_and_temporal_change(self):
        rng = np.random.default_rng(7)
        frames = [_png(rng.integers(40, 210, (1920, 1080), dtype=np.uint16))
                  for _ in range(3)]

        def fake_run(cmd, **kwargs):
            if Path(str(cmd[0])).name.lower().startswith("ffprobe"):
                return subprocess.CompletedProcess(
                    cmd, 0, stdout=json.dumps({"format": {"duration": "3.0"}}),
                    stderr="")
            return subprocess.CompletedProcess(
                cmd, 0, stdout=frames.pop(0), stderr="")

        with patch.object(self.quality.subprocess, "run", side_effect=fake_run):
            result = self.quality.inspect_video(
                str(self.video), roi=[0.25, 0.5, 0.5, 0.3])
        self.assertEqual(result["status"], "observed")
        self.assertEqual(result["frames_observed"], 3)
        self.assertGreater(result["brightness_mean"], 0)
        self.assertGreater(result["sharpness_mean"], 0)
        self.assertGreater(result["frame_change_mean"], 0)
        self.assertEqual(result["action"], "observe_only")

    def test_flat_static_roi_is_flagged_but_not_blocked(self):
        frame = _png(np.zeros((720, 1280), dtype=np.uint8))
        with patch.object(self.quality.subprocess, "run") as run:
            run.side_effect = [
                subprocess.CompletedProcess(
                    [], 0, stdout=json.dumps({"format": {"duration": "2.0"}}),
                    stderr=""),
                subprocess.CompletedProcess([], 0, stdout=frame, stderr=""),
                subprocess.CompletedProcess([], 0, stdout=frame, stderr=""),
                subprocess.CompletedProcess([], 0, stdout=frame, stderr=""),
            ]
            result = self.quality.inspect_video(
                str(self.video), roi="0.25,0.5,0.5,0.3")
        self.assertEqual(result["status"], "observed")
        self.assertIn("brightness_extreme", result["flags"])
        self.assertIn("low_detail", result["flags"])
        self.assertIn("low_temporal_change", result["flags"])
        self.assertEqual(result["action"], "observe_only")


class TestAvatarRoiIntegration(unittest.TestCase):
    def test_avatar_attaches_flags_without_failing_or_retrying(self):
        observed = {
            "status": "observed", "action": "observe_only",
            "frames_observed": 3, "flags": ["low_temporal_change"],
        }
        info = {
            "engine": "cloud/mediakit", "provider": "mediakit", "frames": 0,
            "network": True, "duration": 2.0, "elapsed_sec": 0.1,
        }
        with patch.object(avatar, "_pick_wav", return_value="voice.wav"), \
             patch.object(self_lipsync, "provider", return_value="mediakit"), \
             patch.object(avatar, "_default_avatar_video", return_value="avatar.mp4"), \
             patch.object(self_lipsync, "run", return_value=info) as lipsync_run, \
             patch.object(mouth_roi_quality, "inspect_video",
                          return_value=observed) as inspect:
            art = avatar.run({
                "job_id": "job-roi", "stage": "avatar",
                "params": {"mouth_roi": "0.25,0.5,0.5,0.3"},
            })
        self.assertIsNone(art.error)
        self.assertFalse(art.payload["degraded"])
        self.assertIn("mouth_roi_quality", art.payload)
        self.assertEqual(art.payload["mouth_roi_quality"], observed)
        self.assertEqual(inspect.call_args.kwargs["roi"], "0.25,0.5,0.5,0.3")
        self.assertEqual(lipsync_run.call_count, 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
