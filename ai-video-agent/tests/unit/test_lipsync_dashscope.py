"""百炼 VideoRetalk 云唇形适配器单测（ADR-0131）。

纯离线：不发网络请求、不启动引擎。覆盖：
- provider 识别 dashscope：有 Key 才启用，无 Key 回落关闭；
- Key 读取优先级（env > keyring.api_key.dashscope > 唇形服务槽位）；
- 适配器编排：临时上传 -> 提交 -> 轮询 -> 下载（外部调用全部 mock）；
- 轮询 FAILED / 提交缺 task_id 时显式抛 CloudError，不伪造云产物。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

TMP = Path(tempfile.mkdtemp(prefix="aiv-ds-lip-test-"))

from license import keyring  # noqa: E402
from adapters.cloud import lipsync_dashscope as ds  # noqa: E402
from adapters.local import self_lipsync  # noqa: E402

keyring._STORE = TMP / "keystore.json"


def _touch(name: str, payload: bytes = b"x" * 200) -> str:
    p = TMP / name
    p.write_bytes(payload)
    return str(p)


class TestProvider(unittest.TestCase):
    def setUp(self):
        keyring._STORE.write_text("{}", encoding="utf-8")
        for v in ("AIV_LIPSYNC_URL", "AIV_LIPSYNC_KEY", "AIV_LIPSYNC_PROVIDER",
                  "AIV_SELF_LIPSYNC_URL", "AIV_MODEL_EDITION", "AIV_FORCE_CLOUD",
                  "AIV_MEDIAKIT_KEY"):
            os.environ.pop(v, None)

    def tearDown(self):
        keyring._STORE.write_text("{}", encoding="utf-8")
        for v in ("AIV_LIPSYNC_URL", "AIV_LIPSYNC_KEY", "AIV_LIPSYNC_PROVIDER",
                  "AIV_SELF_LIPSYNC_URL", "AIV_MODEL_EDITION", "AIV_FORCE_CLOUD",
                  "AIV_MEDIAKIT_KEY"):
            os.environ.pop(v, None)

    def test_dashscope_enabled_with_key(self):
        os.environ["AIV_LIPSYNC_PROVIDER"] = "dashscope"
        os.environ["AIV_LIPSYNC_KEY"] = "sk-cred"
        self.assertEqual(self_lipsync.provider(), "dashscope")
        self.assertTrue(self_lipsync.enabled())
        self.assertTrue(self_lipsync.online())

    def test_dashscope_disabled_without_key(self):
        os.environ["AIV_LIPSYNC_PROVIDER"] = "dashscope"
        self.assertEqual(self_lipsync.provider(), "")
        self.assertFalse(self_lipsync.enabled())

    def test_key_priority_env_first(self):
        keyring.save_api_key("dashscope", "sk-slot")
        os.environ["AIV_LIPSYNC_KEY"] = "sk-env"
        self.assertEqual(self_lipsync._dashscope_key(), "sk-env")

    def test_key_fallback_api_key_slot(self):
        keyring.save_api_key("dashscope", "sk-slot")
        self.assertEqual(self_lipsync._dashscope_key(), "sk-slot")

    def test_key_fallback_service_slot(self):
        keyring.save_service(keyring.SVC_LIPSYNC, key="sk-svc")
        self.assertEqual(self_lipsync._dashscope_key(), "sk-svc")

    def test_explicit_ctx_key_wins(self):
        # 调度器注入 ctx['credentials'].api_key 时优先，供云发行包透传。
        os.environ["AIV_LIPSYNC_KEY"] = "sk-env"
        self.assertEqual(self_lipsync._dashscope_key("sk-ctx"), "sk-ctx")

    def test_cloud_edition_auto_dashscope_with_key(self):
        # 云端发行包未显式配 AIV_LIPSYNC_PROVIDER，也默认走百炼真唇形，
        # 避免落到「静态底片 + 配音」导致嘴部像马赛克。
        os.environ["AIV_MODEL_EDITION"] = "cloud"
        os.environ["AIV_LIPSYNC_KEY"] = "sk-cloud"
        self.assertEqual(self_lipsync.provider(), "dashscope")
        self.assertTrue(self_lipsync.enabled())

    def test_cloud_edition_no_key_stays_off(self):
        os.environ["AIV_MODEL_EDITION"] = "cloud"
        self.assertEqual(self_lipsync.provider(), "")

    def test_non_cloud_edition_no_config_stays_off(self):
        # 本地版零配置行为逐字不变：不因本改动偷偷开云端调用。
        self.assertEqual(self_lipsync.provider(), "")

    def test_injected_dashscope_key_not_misread_as_mediakit(self):
        # 回归：resolver 选 dashscope 时调度器把百炼 Key 注入 ctx 并透传给
        # provider(api_key)；自动优选不得把这把 Key 当成 MediaKit Key（跨厂商
        # 污染 → 401 → 401 不可降级 → 唇形整条失败回落静态底片）。
        os.environ["AIV_MODEL_EDITION"] = "cloud"
        os.environ["AIV_LIPSYNC_KEY"] = "sk-dashscope-only"
        self.assertEqual(self_lipsync.provider("sk-dashscope-only"), "dashscope")

    def test_cloud_edition_auto_prefers_mediakit_over_dashscope(self):
        # 云端自动优选：两把 Key 都在时，MediaKit 优先（效果/成本更优）。
        os.environ["AIV_MODEL_EDITION"] = "cloud"
        os.environ["AIV_MEDIAKIT_KEY"] = "sk-mk"
        os.environ["AIV_LIPSYNC_KEY"] = "sk-ds"
        self.assertEqual(self_lipsync.provider(), "mediakit")

    def test_explicit_provider_env_still_wins_over_auto(self):
        # AIV_LIPSYNC_PROVIDER 显式指定优先于自动优选，便于回滚/灰度。
        os.environ["AIV_MODEL_EDITION"] = "cloud"
        os.environ["AIV_MEDIAKIT_KEY"] = "sk-mk"
        os.environ["AIV_LIPSYNC_PROVIDER"] = "dashscope"
        os.environ["AIV_LIPSYNC_KEY"] = "sk-ds"
        self.assertEqual(self_lipsync.provider(), "dashscope")


class TestAdapterRun(unittest.TestCase):
    def setUp(self):
        keyring._STORE.write_text("{}", encoding="utf-8")

    def _happy_path(self):
        video = _touch("avatar.mp4")
        audio = _touch("voice.wav")
        return video, audio

    def test_run_success_path(self):
        video, audio = self._happy_path()
        with patch.object(ds, "_probe_video", return_value={
                "width": 720, "height": 1280, "fps": 24, "duration": 10.0}), \
             patch.object(ds, "_probe_audio", return_value={
                 "duration": 13.0, "size": 626460}), \
             patch.object(ds, "normalize_video", return_value=video), \
             patch.object(ds, "_pad_video_to_audio",
                          side_effect=lambda v, *a, **k: v), \
             patch.object(ds, "_get_policy", return_value={
                "upload_host": "https://x.oss-cn-beijing.aliyuncs.com",
                "upload_dir": "dashscope-instant/x/2026",
                "policy": "p", "signature": "s", "oss_access_key_id": "k",
                "x_oss_object_acl": "private",
                "x_oss_forbid_overwrite": "true"}), \
             patch.object(ds, "_oss_upload", side_effect=[
                 "oss://dashscope-instant/x/2026/avatar.mp4",
                 "oss://dashscope-instant/x/2026/voice.wav"]), \
             patch.object(ds, "submit", return_value="task-123"), \
             patch.object(ds, "poll", return_value={
                 "video_url": "https://oss/result.mp4", "duration": 13.0}), \
             patch.object(ds, "_download", return_value=b"f" * 20000):
            res = ds.run(video, audio, "sk-123")
        self.assertEqual(res["model"], "videoretalk")
        self.assertEqual(res["duration"], 13.0)
        self.assertTrue(Path(res["raw_mp4"]).is_file())

    def test_low_resolution_upscaled_not_rejected(self):
        # 短边 <640 不再被预检拦截：适配器内 normalize_video 自动上采样到 720×1280。
        video, audio = self._happy_path()
        with patch.object(ds, "_probe_video", return_value={
                "width": 320, "height": 568, "fps": 24, "duration": 8.0}), \
             patch.object(ds, "_probe_audio", return_value={
                 "duration": 13.0, "size": 626460}), \
             patch.object(ds, "_pad_video_to_audio",
                          side_effect=lambda v, *a, **k: v), \
             patch.object(ds, "_upscale_video", return_value="tmp/avatar_up.mp4") as up, \
             patch.object(ds, "upload_local", side_effect=[
                 "oss://dashscope-instant/x/2026/avatar_up.mp4",
                 "oss://dashscope-instant/x/2026/voice.wav"]), \
             patch.object(ds, "submit", return_value="task-123"), \
             patch.object(ds, "poll", return_value={
                 "video_url": "https://oss/result.mp4", "duration": 13.0}), \
             patch.object(ds, "_download", return_value=b"f" * 20000):
            res = ds.run(video, audio, "sk-1")
        up.assert_called_once()
        self.assertTrue(Path(res["raw_mp4"]).is_file())

    def test_check_input_rejects_bad_duration(self):
        video, audio = self._happy_path()
        with patch.object(ds, "_probe_video", return_value={
                "width": 720, "height": 1280, "fps": 24, "duration": 300.0}), \
             patch.object(ds, "_probe_audio", return_value={
                 "duration": 13.0, "size": 626460}):
            with self.assertRaises(ds.CloudError) as cm:
                ds._check_input(video, audio)
        self.assertIn("时长", str(cm.exception))

    def test_check_input_rejects_bad_fps(self):
        video, audio = self._happy_path()
        with patch.object(ds, "_probe_video", return_value={
                "width": 720, "height": 1280, "fps": 10, "duration": 8.0}), \
             patch.object(ds, "_probe_audio", return_value={
                 "duration": 13.0, "size": 626460}):
            with self.assertRaises(ds.CloudError) as cm:
                ds._check_input(video, audio)
        self.assertIn("帧率", str(cm.exception))

    def test_run_raises_without_key(self):
        video, audio = self._happy_path()
        with self.assertRaises(ds.CloudError):
            ds.run(video, audio, "")

    def test_poll_failed_raises(self):
        with patch.object(ds, "_http_json", return_value={
                "output": {"task_status": "FAILED", "code": "E1",
                           "message": "人脸未检出"}}):
            with self.assertRaises(ds.CloudError) as cm:
                ds.poll("task-1", "sk-1")
        self.assertIn("人脸未检出", str(cm.exception))

    def test_submit_missing_task_id(self):
        with patch.object(ds, "_http_json", return_value={"output": {}}):
            with self.assertRaises(ds.CloudError):
                ds.submit("oss://v", "oss://a", "sk-1")

    def test_image_extension_detection(self):
        self.assertTrue(ds._is_image("a/photo.PNG"))
        self.assertTrue(ds._is_image("a/photo.jpg"))
        self.assertFalse(ds._is_image("a/avatar.mp4"))


class TestPadVideoToAudio(unittest.TestCase):
    """正向循环补齐（假牙根因修复）单测：纯离线，subprocess 全 mock。

    核心守护：绝不倒放（用 -stream_loop -1 正向循环）、输出去音轨(-an)、
    优先 -c copy 零重编码、copy 失败回落重编码、目标封顶 <120s、双失败抛错。
    """

    def setUp(self):
        keyring._STORE.write_text("{}", encoding="utf-8")

    def _fake_ok(self):
        return subprocess.CompletedProcess(args=[], returncode=0)

    def _fake_fail(self, stderr="boom"):
        return subprocess.CompletedProcess(args=[], returncode=1, stderr=stderr)

    def _touch_pad(self):
        p = TMP / "avatar_pad.mp4"
        p.write_bytes(b"x")
        return p

    def test_no_pad_when_audio_empty(self):
        with patch.object(ds, "_probe_video") as pv, \
             patch.object(ds.subprocess, "run") as run:
            out = ds._pad_video_to_audio("in.mp4", 0.0, TMP)
        self.assertEqual(out, "in.mp4")
        pv.assert_not_called()
        run.assert_not_called()

    def test_no_pad_when_video_long_enough(self):
        with patch.object(ds, "_probe_video", return_value={"duration": 15.0}), \
             patch.object(ds.subprocess, "run") as run:
            out = ds._pad_video_to_audio("in.mp4", 13.0, TMP)
        self.assertEqual(out, "in.mp4")
        run.assert_not_called()

    def test_pad_uses_forward_stream_loop_no_reverse(self):
        self._touch_pad()
        with patch.object(ds, "_probe_video", return_value={"duration": 8.0}), \
             patch.object(ds.subprocess, "run", return_value=self._fake_ok()) as run:
            out = ds._pad_video_to_audio("in.mp4", 13.0, TMP)
        self.assertTrue(run.called)
        cmd = run.call_args[0][0]
        self.assertIn("-stream_loop", cmd)
        self.assertIn("-1", cmd)
        self.assertIn("-an", cmd)                 # 输出去音轨，音轨由产品 TTS 注入
        self.assertEqual(cmd[cmd.index("-c") + 1], "copy")  # 优先零重编码
        self.assertEqual(Path(out).name, "avatar_pad.mp4")

    def test_pad_fallback_to_reencode_when_copy_fails(self):
        self._touch_pad()
        with patch.object(ds, "_probe_video", return_value={"duration": 8.0}), \
             patch.object(ds.subprocess, "run",
                          side_effect=[self._fake_fail("copy error"),
                                       self._fake_ok()]) as run:
            out = ds._pad_video_to_audio("in.mp4", 13.0, TMP)
        self.assertEqual(run.call_count, 2)
        second = run.call_args_list[1][0][0]
        self.assertIn("libx264", second)          # 回落 veryfast 重编码
        self.assertIn("-an", second)
        self.assertEqual(Path(out).name, "avatar_pad.mp4")

    def test_pad_raises_when_both_attempts_fail(self):
        with patch.object(ds, "_probe_video", return_value={"duration": 8.0}), \
             patch.object(ds.subprocess, "run", return_value=self._fake_fail()):
            with self.assertRaises(ds.CloudError):
                ds._pad_video_to_audio("in.mp4", 13.0, TMP)

    def test_pad_target_capped_under_120s(self):
        # 百炼视频上限 120s，补齐目标封顶 119.5s 留余量：音频再长也不超。
        self._touch_pad()
        with patch.object(ds, "_probe_video", return_value={"duration": 8.0}), \
             patch.object(ds.subprocess, "run", return_value=self._fake_ok()) as run:
            ds._pad_video_to_audio("in.mp4", 500.0, TMP)
        cmd = run.call_args[0][0]
        t_val = float(cmd[cmd.index("-t") + 1])
        self.assertLess(t_val, 120.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
