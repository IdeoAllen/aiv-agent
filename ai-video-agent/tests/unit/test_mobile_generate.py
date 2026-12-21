"""移动端一键生成单测（TR-7.x）：注入假 executor，不触网；验证扣条/退回/状态/视频。"""
import json
import os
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

_tmp = tempfile.mkdtemp(prefix="test-mobile-gen-")
os.environ["AIV_DATA_DIR"] = _tmp
os.environ["AIV_MULTI_USER"] = "1"
os.environ["AIV_CREDITS_INITIAL"] = "0"

from fastapi.testclient import TestClient  # noqa: E402
from app import db  # noqa: E402
from app.main import app  # noqa: E402
import app.routers.mobile_api as mapi  # noqa: E402
from app.services import points  # noqa: E402
from app.services.scheduler import Scheduler  # noqa: E402

_GOOD = json.dumps([
    {"title": "钩子一", "script": "口播文案第一条"},
    {"title": "钩子二", "script": "口播文案第二条"},
    {"title": "钩子三", "script": "口播文案第三条"},
    {"title": "钩子四", "script": "口播文案第四条"},
], ensure_ascii=False)


def _acc():
    return f"u{int(time.time()*1000)}_{os.getpid()}_{uuid.uuid4().hex[:6]}"


def _login(client):
    u = _acc()
    client.post("/api/auth/register-account", json={
        "username": u, "password": "TestPass12345", "confirm": "TestPass12345"})
    tok = client.post("/api/auth/login-account", json={
        "username": u, "password": "TestPass12345"}).json()["token"]
    headers = {"Authorization": f"Bearer {tok}"}
    _zero_trials(client, headers)
    return headers, u


def _zero_trials(client, headers):
    """本文件按「零余额」场景断言：建一个 0 积分钱包，压掉新用户赠送。"""
    conn = db.init()
    uid = client.get("/api/auth/me", headers=headers).json()["user"]["id"]
    conn.execute(
        "INSERT INTO points_wallets(user_id, balance, updated_at) "
        "VALUES (?, 0, datetime('now')) ON CONFLICT(user_id) DO UPDATE SET balance=0",
        (uid,))
    conn.commit()


def _unit_points() -> int:
    """一条成片的额度（标准档 × 预估下限 15 秒）；测试里「1 条」就按它算。"""
    from app.services import sale_tiers
    conn = db.init()
    tier = sale_tiers.get_tier(conn, "ordinary")
    return sale_tiers.cost_of(sale_tiers.points_per_minute(tier),
                              sale_tiers.MIN_ESTIMATE_SECONDS)


def _grant(client, headers, n):
    """给账号充 n 条额度（按标准档一条成片的积分折算）。"""
    conn = db.init()
    uid = client.get("/api/auth/me", headers=headers).json()["user"]["id"]
    points.credit(conn, uid, n * _unit_points(), "adjust", "admin",
                  uuid.uuid4().hex, "测试充值")


def _make_batch(client, headers, n=3):
    with patch("app.services.mobile_drafts._llm_text", return_value=_GOOD):
        r = client.post("/api/mobile/batches",
                        json={"source": "咖啡店获客", "count": n},
                        headers=headers)
    assert r.status_code == 200, r.text
    body = r.json()
    return body["batch"]["id"], body["items"]


def _balance(client, headers):
    """按标准档一条成片的额度折算成条数，保持原断言口径。"""
    return client.get("/api/points", headers=headers).json()["points"] // _unit_points()


def _add_user_media(client, headers):
    avatar = client.post("/api/media/avatars", headers=headers, json={
        "name": "我的形象",
        "extra": {"kind": "免训练数字人",
                  "video": "/media-uploads/assets/my-avatar.mp4"},
    })
    assert avatar.status_code == 200, avatar.text
    voice = client.post("/api/media/voices", headers=headers, json={
        "name": "我的声音",
        "extra": {"source": "本地声音", "kind": "默认音色",
                  "url": "/media-uploads/assets/my-voice.wav"},
    })
    assert voice.status_code == 200, voice.text
    return avatar.json()["avatars"][-1]["id"], voice.json()["voices"][-1]["id"]


def _wait_status(client, headers, iid, expected, tries=400):
    for _ in range(tries):
        st = client.get(f"/api/mobile/items/{iid}",
                        headers=headers).json().get("status")
        if st == expected:
            return True
        time.sleep(0.05)
    return False


def _wait_balance(client, headers, expected, tries=400):
    for _ in range(tries):
        if _balance(client, headers) == expected:
            return True
        time.sleep(0.05)
    return False


class _FakeExec:
    """替换 scheduler executor：成功返回带 files 的 dict；指定 stage 抛错。"""
    def __init__(self, fail_stage=None, mp4_path=None):
        self.fail_stage = fail_stage
        self.mp4_path = mp4_path
        self.calls = []

    def __call__(self, ctx, decision):
        stage = ctx["stage"]
        self.calls.append(stage)
        if self.fail_stage and stage == self.fail_stage:
            raise RuntimeError("boom " + stage)
        out = {"metadata": {"stage": stage}, "payload": {"v": 1}, "files": {}}
        if stage == "editor" and self.mp4_path:
            p = Path(self.mp4_path)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"\x00\x00\x00\x18ftypmp42fake")
            out["files"] = {"mp4": str(p)}
        return out


def _patched_make(fail_stage=None, mp4_path=None):
    fake = _FakeExec(fail_stage=fail_stage, mp4_path=mp4_path)
    return patch.object(mapi, "_make_scheduler",
                        lambda conn: Scheduler(
                            conn, emit=lambda e: None, executor=fake,
                            sleep=lambda _: None, key_configured=True,
                            step_ms=0))


class TestMobileGenerate(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.headers, self.username = _login(self.client)

    def test_generate_charge_then_refund_on_failure(self):
        bid, items = _make_batch(self.client, self.headers, n=3)
        _grant(self.client, self.headers, 1)
        self.assertEqual(_balance(self.client, self.headers), 1)
        iid = items[0]["id"]
        with _patched_make(fail_stage="tts"):
            r = self.client.post(f"/api/mobile/items/{iid}/generate",
                                 headers=self.headers)
            self.assertEqual(r.status_code, 200, r.text)
            # 预扣在请求线程同步发生；断言查流水而不是余额快照——链条可能
            # 已在这几毫秒内失败退款，余额回落成 1 属正常，消费流水必须留下。
            ledger = self.client.get("/api/points/ledger",
                                     headers=self.headers).json()
            self.assertTrue(any(x["reason"] == "consume"
                                for x in ledger["items"]), ledger)
            # 链条失败 → scheduler finally 退回
            self.assertTrue(_wait_status(self.client, self.headers, iid, "failed"))
            self.assertTrue(_wait_balance(self.client, self.headers, 1))
        one = self.client.get(f"/api/mobile/items/{iid}",
                              headers=self.headers).json()
        self.assertEqual(one["status"], "failed")
        self.assertIsNone(one["video_url"])

    def test_zero_balance_refused(self):
        bid, items = _make_batch(self.client, self.headers, n=2)
        self.assertEqual(_balance(self.client, self.headers), 0)
        iid = items[0]["id"]
        r = self.client.post(f"/api/mobile/items/{iid}/generate",
                             headers=self.headers)
        self.assertEqual(r.status_code, 400)
        # 未扣款、未建项目、条目保持 pending
        self.assertEqual(_balance(self.client, self.headers), 0)
        one = self.client.get(f"/api/mobile/items/{iid}",
                              headers=self.headers).json()
        self.assertEqual(one["status"], "pending")
        self.assertIsNone(one["project_id"])

    def test_generate_uses_selected_user_media(self):
        bid, items = _make_batch(self.client, self.headers, n=1)
        avatar_id, voice_id = _add_user_media(self.client, self.headers)
        _grant(self.client, self.headers, 1)
        iid = items[0]["id"]
        with _patched_make():
            r = self.client.post(
                f"/api/mobile/items/{iid}/generate", headers=self.headers,
                json={"avatar_id": avatar_id, "voice_id": voice_id})
            self.assertEqual(r.status_code, 200, r.text)
        pid = r.json()["project_id"]
        project = db.init().execute(
            "SELECT avatar_id, voice_id FROM projects WHERE id=?", (pid,)).fetchone()
        self.assertEqual(project["avatar_id"], avatar_id)
        self.assertEqual(project["voice_id"], voice_id)
        item = db.init().execute(
            "SELECT avatar_id, voice_id FROM mobile_items WHERE id=?", (iid,)).fetchone()
        self.assertEqual(item["avatar_id"], avatar_id)
        self.assertEqual(item["voice_id"], voice_id)

    def test_generate_defaults_to_current_user_media(self):
        bid, items = _make_batch(self.client, self.headers, n=1)
        seeded = self.client.get("/api/media/state", headers=self.headers)
        self.assertEqual(seeded.status_code, 200, seeded.text)
        avatar_id, voice_id = _add_user_media(self.client, self.headers)
        _grant(self.client, self.headers, 1)
        with _patched_make():
            r = self.client.post(f"/api/mobile/items/{items[0]['id']}/generate",
                                 headers=self.headers)
            self.assertEqual(r.status_code, 200, r.text)
        project = db.init().execute(
            "SELECT avatar_id, voice_id FROM projects WHERE id=?",
            (r.json()["project_id"],)).fetchone()
        self.assertEqual(project["avatar_id"], avatar_id)
        self.assertEqual(project["voice_id"], voice_id)

    def test_unknown_media_rejected_before_charge(self):
        bid, items = _make_batch(self.client, self.headers, n=1)
        _grant(self.client, self.headers, 1)
        iid = items[0]["id"]
        r = self.client.post(
            f"/api/mobile/items/{iid}/generate", headers=self.headers,
            json={"avatar_id": "avatar-u-other-user", "voice_id": ""})
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(_balance(self.client, self.headers), 1)
        one = self.client.get(f"/api/mobile/items/{iid}",
                              headers=self.headers).json()
        self.assertEqual(one["status"], "pending")
        self.assertIsNone(one["project_id"])

    def test_generating_then_409(self):
        bid, items = _make_batch(self.client, self.headers, n=1)
        iid = items[0]["id"]
        conn = db.init()
        conn.execute("UPDATE mobile_items SET status='generating' WHERE id=?",
                     (iid,))
        conn.commit()
        r = self.client.post(f"/api/mobile/items/{iid}/generate",
                             headers=self.headers)
        self.assertEqual(r.status_code, 409)

    def test_generate_batch_respects_balance(self):
        bid, items = _make_batch(self.client, self.headers, n=4)
        _grant(self.client, self.headers, 2)
        with _patched_make():
            r = self.client.post(f"/api/mobile/batches/{bid}/generate-batch",
                                 headers=self.headers)
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(body["started"], 2)
        self.assertEqual(body["skipped"], 0)
        self.assertEqual(body["balance"], 0)
        # 剩余 2 条仍 pending（余额耗尽即停）
        lst = self.client.get(f"/api/mobile/batches/{bid}/items",
                              headers=self.headers).json()["items"]
        pending = [it for it in lst if it["status"] == "pending"]
        self.assertEqual(len(pending), 2)

    def test_isolation_cross_user_404(self):
        bid, items = _make_batch(self.client, self.headers, n=1)
        iid = items[0]["id"]
        b_client = TestClient(app)
        b_headers, _ = _login(b_client)
        self.assertEqual(b_client.post(
            f"/api/mobile/items/{iid}/generate",
            headers=b_headers).status_code, 404)
        self.assertEqual(b_client.post(
            f"/api/mobile/batches/{bid}/generate-batch",
            headers=b_headers).status_code, 404)

    def test_delete_pending(self):
        bid, items = _make_batch(self.client, self.headers, n=2)
        iid = items[0]["id"]
        r = self.client.delete(f"/api/mobile/items/{iid}", headers=self.headers)
        self.assertEqual(r.status_code, 200, r.text)
        lst = self.client.get(f"/api/mobile/batches/{bid}/items",
                              headers=self.headers).json()["items"]
        self.assertEqual(len(lst), 1)
        self.assertNotIn(iid, [x["id"] for x in lst])

    def test_delete_generating_409(self):
        bid, items = _make_batch(self.client, self.headers, n=1)
        iid = items[0]["id"]
        conn = db.init()
        conn.execute("UPDATE mobile_items SET status='generating' WHERE id=?",
                     (iid,))
        conn.commit()
        r = self.client.delete(f"/api/mobile/items/{iid}", headers=self.headers)
        self.assertEqual(r.status_code, 409)

    def test_delete_cross_user_404(self):
        bid, items = _make_batch(self.client, self.headers, n=1)
        iid = items[0]["id"]
        b_client = TestClient(app)
        b_headers, _ = _login(b_client)
        self.assertEqual(b_client.delete(
            f"/api/mobile/items/{iid}", headers=b_headers).status_code, 404)


class TestItemStatusAndVideo(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.headers, _ = _login(self.client)
        self.uid = self.client.get(
            "/api/auth/me", headers=self.headers).json()["user"]["id"]

    def _seed_done_item(self):
        bid, items = _make_batch(self.client, self.headers, n=1)
        iid = items[0]["id"]
        pid = "proj_" + uuid.uuid4().hex[:8]
        art_dir = Path(_tmp) / "users" / self.uid / "artifacts"
        art_dir.mkdir(parents=True, exist_ok=True)
        mp4 = art_dir / "done.mp4"
        mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42fake")
        conn = db.init()
        now = "2026-01-01T00:00:00+00:00"
        conn.execute(
            "INSERT INTO projects(id,title,source_text,rewritten_text,created_at,"
            "updated_at,owner_user_id) VALUES (?,?,?,?,?,?,?)",
            (pid, "t", "s", "s", now, now, self.uid))
        conn.execute(
            "UPDATE mobile_items SET project_id=?, status='generating' WHERE id=?",
            (pid, iid))
        res = json.dumps({"files": {"mp4": str(mp4)},
                          "metadata": {}, "payload": {}}, ensure_ascii=False)
        for stage, sj in (("editor", "succeeded"), ("publisher", "succeeded")):
            conn.execute(
                "INSERT INTO jobs(id,project_id,stage,state,mode,result_json,"
                "created_at,finished_at,owner_user_id) VALUES (?,?,?,?,?,?,?,?,?)",
                (stage + "_" + iid, pid, stage, sj, "normal",
                 res if stage == "editor" else "{}", now, now, self.uid))
        conn.commit()
        return iid, str(mp4)

    def test_status_done_and_video_stream(self):
        iid, mp4 = self._seed_done_item()
        one = self.client.get(f"/api/mobile/items/{iid}",
                              headers=self.headers).json()
        self.assertEqual(one["status"], "done")
        self.assertEqual(one["video_url"], f"/api/mobile/items/{iid}/video")
        r = self.client.get(one["video_url"], headers=self.headers)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.content, Path(mp4).read_bytes())

    def test_video_not_ready_404(self):
        bid, items = _make_batch(self.client, self.headers, n=1)
        iid = items[0]["id"]
        # pending，无 project → 404
        self.assertEqual(self.client.get(
            f"/api/mobile/items/{iid}/video",
            headers=self.headers).status_code, 404)


if __name__ == "__main__":
    unittest.main()
