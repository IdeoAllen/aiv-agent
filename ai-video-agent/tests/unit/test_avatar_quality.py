"""形象上传质检：ffprobe/PIL 打桩，不触网、不调用真实 ffmpeg。"""
import base64
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_tmp = tempfile.mkdtemp(prefix="test-avatar-quality-")
os.environ["AIV_DATA_DIR"] = _tmp
os.environ["AIV_MULTI_USER"] = "1"

from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402
from app.main import app  # noqa: E402


def _login(client):
    account = f"q{int(time.time()*1000)}_{uuid.uuid4().hex[:6]}"
    client.post("/api/auth/register-account", json={
        "username": account, "password": "TestPass12345",
        "confirm": "TestPass12345"})
    token = client.post("/api/auth/login-account", json={
        "username": account, "password": "TestPass12345"}).json()["token"]
    return {"Authorization": f"Bearer {token}"}


def _fake_video(client, headers):
    r = client.post("/api/media/import", headers=headers, json={
        "name": "avatar.mp4",
        "data_b64": base64.b64encode(b"fake-video-for-probe").decode("ascii"),
    })
    assert r.status_code == 200, r.text
    return r.json()["item"]["url"]


def _probe_result(width, height, brightness):
    buf = io.BytesIO()
    Image.new("L", (12, 12), color=brightness).save(buf, format="PNG")

    def _run(cmd, **kwargs):
        exe = Path(str(cmd[0])).name.lower()
        if exe.startswith("ffprobe"):
            out = json.dumps({"streams": [{"width": width, "height": height}]})
        else:
            out = buf.getvalue()
        return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")
    return _run


class TestAvatarQuality(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.headers = _login(self.client)
        self.video_url = _fake_video(self.client, self.headers)

    def _add_with_probe(self, width, height, brightness):
        with patch("subprocess.run", side_effect=_probe_result(
                width, height, brightness)):
            r = self.client.post("/api/media/avatars", headers=self.headers, json={
                "name": "我的形象", "extra": {
                    "kind": "免训练数字人", "video": self.video_url}})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["avatars"][-1]

    def test_hd_even_lighting_passes(self):
        avatar = self._add_with_probe(1080, 1920, 128)
        self.assertIn("quality", avatar)
        quality = avatar["quality"]
        self.assertEqual(quality["status"], "pass")
        self.assertEqual((quality["width"], quality["height"]), (1080, 1920))
        self.assertTrue(quality["resolution_ok"])
        self.assertTrue(quality["lighting_ok"])
        self.assertEqual(quality["face_angle_status"], "unavailable")
        self.assertEqual(quality["warnings"], [])

    def test_low_resolution_dark_video_warns_but_saves(self):
        avatar = self._add_with_probe(540, 960, 30)
        self.assertIn("quality", avatar)
        quality = avatar["quality"]
        self.assertEqual(avatar["video"], self.video_url)
        self.assertEqual(quality["status"], "warning")
        self.assertFalse(quality["resolution_ok"])
        self.assertFalse(quality["lighting_ok"])
        self.assertEqual(len(quality["warnings"]), 2)

    def test_probe_unavailable_still_saves_with_explicit_status(self):
        with patch("subprocess.run", side_effect=OSError("ffprobe missing")):
            r = self.client.post("/api/media/avatars", headers=self.headers, json={
                "name": "我的形象", "extra": {
                    "kind": "免训练数字人", "video": self.video_url}})
        self.assertEqual(r.status_code, 200, r.text)
        avatar = r.json()["avatars"][-1]
        self.assertEqual(avatar["video"], self.video_url)
        self.assertIn("quality", avatar)
        self.assertEqual(avatar["quality"]["status"], "unavailable")
        self.assertEqual(avatar["quality"]["face_angle_status"], "unavailable")


if __name__ == "__main__":
    unittest.main()
