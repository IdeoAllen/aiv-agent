"""本地模型下载执行器单测（ADR-0138）。

纯离线：mock 掉 ``_fetch``，不发真实网络请求。覆盖：
- 初始进度态 / 清单总量；
- 后台下载完成 → done / 100%；
- 已存在文件跳过；
- 渠道依次兜底；
- 未知能力抛 ValueError；
- 下载直链拼接。
"""
from __future__ import annotations

import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from adapters.local import local_models, model_downloader as dl


def _wait_done(kind: str, timeout: float = 5.0) -> dict:
    """轮询等待后台线程到达终态（done / error）。"""
    deadline = threading.Event()
    import time
    end = time.time() + timeout
    while time.time() < end:
        prog = dl.status(kind)
        if prog["status"] in (dl._DONE, dl._ERROR):
            return prog
        deadline.wait(0.02)
    return dl.status(kind)


class TestDownloaderBaseline(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        dl._PROGRESS.clear()
        self._root_patch = patch.object(dl, "models_root", return_value=Path(self.tmp))
        self._root_patch.start()

    def tearDown(self):
        self._root_patch.stop()

    def test_status_idle_and_total(self):
        prog = dl.status("tts")
        self.assertEqual(prog["status"], dl._IDLE)
        self.assertGreater(prog["total_mb"], 0)
        self.assertEqual(prog["files_total"], len(local_models.get("tts")["models"]))

    def test_unknown_kind_raises(self):
        with self.assertRaises(ValueError):
            dl.status("nope")
        with self.assertRaises(ValueError):
            dl.start("nope")

    def test_download_completes_offline(self):
        def fake_fetch(url, part):
            part.write_bytes(b"x" * 1024)

        with patch.object(dl, "_fetch", side_effect=fake_fetch):
            dl.start("tts")
            prog = _wait_done("tts")
        self.assertEqual(prog["status"], dl._DONE)
        self.assertEqual(prog["pct"], 100.0)
        self.assertEqual(prog["files_done"], prog["files_total"])

    def test_existing_file_skipped(self):
        # 所有权重预先就位，下载器应全部跳过、不触发 _fetch。
        for model in local_models.get("tts")["models"]:
            dst = dl.models_root() / model["remote"]
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(b"already")
        calls = []

        def fake_fetch(url, part):
            calls.append(url)
            part.write_bytes(b"x")

        with patch.object(dl, "_fetch", side_effect=fake_fetch):
            dl.start("tts")
            prog = _wait_done("tts")
        self.assertEqual(prog["status"], dl._DONE)
        self.assertEqual(calls, [])  # 已就位文件不触发下载

    def test_channel_fallback(self):
        def fake_fetch(url, part):
            if "modelscope" in url:
                raise RuntimeError("modelscope 不可达")
            part.write_bytes(b"ok")

        with patch.object(dl, "_fetch", side_effect=fake_fetch):
            dl.start("lipsync")
            prog = _wait_done("lipsync")
        self.assertEqual(prog["status"], dl._DONE)

    def test_download_urls_template(self):
        model = local_models.get("tts")["models"][0]
        urls = local_models.download_urls(model)
        self.assertEqual(len(urls), 2)
        self.assertIn("modelscope.cn", urls[0])
        self.assertIn("hf-mirror.com", urls[1])
        self.assertIn(model["repo"], urls[0])
        self.assertIn(model["remote"], urls[0])


if __name__ == "__main__":
    unittest.main()
