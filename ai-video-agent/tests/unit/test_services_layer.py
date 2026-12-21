"""独立音频 / 视频服务层单测（ADR-0137 · 选项 A）。

纯离线：不发网络请求、不启动任何引擎。覆盖：
- 服务状态快照：未配置即 degraded，不伪造在线；
- 提交降级 / 失败路径：通道未启用、契约非法时如实返回，不抛到编排层；
- 4.0 提交 / 健康路由已注册；
- 形象名 → 形象视频解析；
- 红线：新服务源码不出现禁调用对象字面量 / 35005 / 闭源扩展导入。
"""
from __future__ import annotations

import base64
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app import identity
from adapters.local.services import audio_service, discovery, video_service
from adapters.local import core_modules as cm


class TestDiscoverySnapshot(unittest.TestCase):
    def test_unconfigured_is_degraded_offline(self):
        for kind in ("audio", "video"):
            snap = discovery.snapshot(kind)
            self.assertFalse(snap["enabled"])
            self.assertTrue(snap["degraded"])
            self.assertFalse(snap["online"])
            self.assertEqual(snap["provider"], "")
            self.assertIsInstance(snap["last_error"], str)

    def test_all_snapshots_shape(self):
        snap = discovery.all_snapshots()
        self.assertEqual(set(snap.keys()), {"audio", "video"})
        for kind, v in snap.items():
            self.assertEqual(v["kind"], kind)


class TestAudioSubmit(unittest.TestCase):
    def test_unconfigured_returns_degraded(self):
        res = audio_service.submit(
            {"text": "测试配音", "tts_type": "direct", "emo": "正常"},
            out_wav="", ref_audio="")
        self.assertEqual(res["status"], "degraded")
        self.assertTrue(res["degraded"])
        self.assertIsNone(res["data"])
        self.assertTrue(res["reason"])

    def test_invalid_contract_returns_failed(self):
        res = audio_service.submit(
            {"text": "测试", "tts_type": "auto"},  # 非法 tts_type
            out_wav="", ref_audio="")
        self.assertEqual(res["status"], "failed")
        self.assertTrue(res["degraded"])
        self.assertIn("契约校验失败", res["error"])

    def test_empty_body_fails_loudly(self):
        res = audio_service.submit({}, out_wav="", ref_audio="")
        self.assertEqual(res["status"], "failed")


class TestVideoSubmit(unittest.TestCase):
    def test_unconfigured_returns_degraded(self):
        res = video_service.submit(
            {"type": "sync", "audio_file": "a.wav", "meta_human_name": "形象"},
            video_path="", audio_path="", out_mp4="")
        self.assertEqual(res["status"], "degraded")
        self.assertTrue(res["degraded"])
        self.assertIsNone(res["data"])
        self.assertTrue(res["reason"])

    def test_invalid_contract_returns_failed(self):
        res = video_service.submit(
            {"type": "video", "audio_file": "a.wav", "meta_human_name": "形象"},
            video_path="", audio_path="", out_mp4="")
        self.assertEqual(res["status"], "failed")
        self.assertIn("契约校验失败", res["error"])

    def test_missing_audio_degraded_even_when_enabled(self):
        # 模拟连接器已启用，但缺配音 → 仍如实降级，不伪造真唇形。
        class _Stub:
            enabled = lambda self: True  # noqa: E731
            provider = lambda self: "api"  # noqa: E731
            online = lambda self: True  # noqa: E731
            last_error = lambda self: ""  # noqa: E731
            base_url = lambda self: "http://example.test"  # noqa: E731

        with patch.object(discovery, "snapshot",
                          return_value={"kind": "video", "enabled": True,
                                        "provider": "api", "online": True,
                                        "last_error": "", "base_url": "",
                                        "degraded": False}):
            res = video_service.submit(
                {"type": "sync", "audio_file": "no_such.wav",
                 "meta_human_name": "形象"},
                video_path="", audio_path="", out_mp4="")
        self.assertEqual(res["status"], "degraded")
        self.assertTrue(res["degraded"])


class TestRoutesRegistered(unittest.TestCase):
    def test_400_paths_present(self):
        from app.main import app
        # OpenAPI 汇总所有已注册路由（_IncludedRouter 包装不直接暴露子路由）。
        paths = set(app.openapi()["paths"].keys())
        for p in ("/audio/generate/", "/video/meta_human_video/",
                  "/audio/health", "/video/meta_human_video/health"):
            self.assertIn(p, paths)


class TestAvatarResolution(unittest.TestCase):
    def test_resolve_known_avatar_video(self):
        from app.routers import audio_video_service as svc
        # 素材库内置形象名（manifest group=avatars）
        path = svc._resolve_avatar("成哥坐姿", "")
        self.assertTrue(path.endswith(".mp4"), path)
        self.assertTrue(Path(path).is_file(), path)

    def test_resolve_unknown_avatar_empty(self):
        from app.routers import audio_video_service as svc
        self.assertEqual(svc._resolve_avatar("不存在的形象", ""), "")

    def test_explicit_video_wins(self):
        from app.routers import audio_video_service as svc
        self.assertEqual(svc._resolve_avatar("", "/tmp/explicit.mp4"),
                         "/tmp/explicit.mp4")


class TestUploadedAvatarVoice(unittest.TestCase):
    """上传任意形象视频 / 参考音频都能被门面解析，形象与音色不写死。"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.uploads = self.tmp / "uploads" / "assets"
        self.uploads.mkdir(parents=True)
        self.state = self.tmp / "media_state" / "state.json"
        self.state.parent.mkdir(parents=True)
        # 从内置素材复制一份到上传目录作探针文件
        av_dir = ROOT / "app" / "static_media" / "avatars"
        src_mp4 = next(p for p in av_dir.rglob("*.mp4") if p.is_file())
        self.up_mp4 = self.uploads / "上传形象.mp4"
        shutil.copy2(src_mp4, self.up_mp4)
        vc_dir = ROOT / "app" / "static_media" / "voice_samples"
        src_wav = next(p for p in vc_dir.glob("*") if p.is_file())
        self.up_wav = self.uploads / "上传音色.m4a"
        shutil.copy2(src_wav, self.up_wav)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _seed_state(self):
        self.state.write_text(
            '{"avatars":[{"id":"avatar-u-1","name":"上传形象",'
            '"video":"/media-uploads/assets/上传形象.mp4"}],'
            '"voices":[{"id":"voice-u-1","url":"/media-uploads/assets/上传音色.m4a",'
            '"ref_text":"你好，欢迎收听"}]}',
            encoding="utf-8")

    def test_resolve_uploaded_avatar(self):
        from app.routers import audio_video_service as svc
        self._seed_state()
        with patch.multiple(identity, state_file=lambda: self.state,
                            data_dir=lambda: self.tmp):
            name, path = "", ""
            path = svc._resolve_avatar("avatar-u-1", "")
        self.assertTrue(path.endswith(".mp4"), path)
        self.assertTrue(Path(path).is_file(), path)

    def test_resolve_uploaded_voice_ref(self):
        from app.routers import audio_video_service as svc
        self._seed_state()
        with patch.multiple(identity, state_file=lambda: self.state,
                            data_dir=lambda: self.tmp):
            ref = svc._resolve_voice_ref("voice-u-1", "")
        self.assertTrue(ref.endswith(".m4a"), ref)
        self.assertTrue(Path(ref).is_file(), ref)


class TestImportWhitelist(unittest.TestCase):
    def setUp(self):
        self.tmp_uploads = Path(tempfile.mkdtemp()) / "assets"
        self.tmp_uploads.mkdir(parents=True)

    def tearDown(self):
        shutil.rmtree(self.tmp_uploads.parent, ignore_errors=True)

    def test_block_executable_or_unknown_binary(self):
        from app.routers import media
        body = media.ImportIn(
            name="evil.exe",
            data_b64=base64.b64encode(b"MZ\x90\x00 stub").decode())
        with self.assertRaises(HTTPException) as ctx:
            media.import_asset(body)
        self.assertEqual(ctx.exception.status_code, 400)

    def test_accept_audio_extension(self):
        from app.routers import media
        body = media.ImportIn(
            name="voice.wav",
            data_b64=base64.b64encode(b"wav-stub").decode())
        with patch.object(media, "_upload_dir", lambda: self.tmp_uploads):
            media.import_asset(body)
        self.assertTrue((self.tmp_uploads / "voice.wav").is_file())


class TestRedlineSource(unittest.TestCase):
    """新服务源码不得出现禁调用对象字面量 / 35005 / 闭源扩展导入。"""

    FILES = [
        "adapters/local/services/__init__.py",
        "adapters/local/services/discovery.py",
        "adapters/local/services/audio_service.py",
        "adapters/local/services/video_service.py",
        "app/routers/audio_video_service.py",
    ]

    def test_no_forbidden_literal_or_port(self):
        forbidden = cm.redline_constants()
        for rel in self.FILES:
            src = (ROOT / rel).read_text(encoding="utf-8")
            self.assertNotIn(forbidden["forbidden_process"], src, rel)
            for port in forbidden["forbidden_ports"]:
                self.assertNotIn(port, src, rel)
            for suf in forbidden["forbidden_import_suffix"]:
                self.assertNotIn(suf, src, rel)


if __name__ == "__main__":
    unittest.main()
