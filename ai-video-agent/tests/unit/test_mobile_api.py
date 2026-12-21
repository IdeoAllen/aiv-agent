"""移动端成片库 API 单测（TR-6.x）：多用户态 TestClient，LLM 调用打桩，不触网。"""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_tmp = tempfile.mkdtemp(prefix="test-mobile-api-")
os.environ["AIV_DATA_DIR"] = _tmp
os.environ["AIV_MULTI_USER"] = "1"
os.environ["AIV_CREDITS_INITIAL"] = "0"

from fastapi.testclient import TestClient  # noqa: E402
from app.main import app  # noqa: E402
from app.services import mobile_drafts  # noqa: E402

_GOOD = json.dumps([
    {"title": "钩子一", "script": "口播文案第一条内容"},
    {"title": "钩子二", "script": "口播文案第二条内容"},
    {"title": "钩子三", "script": "口播文案第三条内容"},
], ensure_ascii=False)


def _acc():
    return f"u{int(time.time()*1000)}_{os.getpid()}"


def _login(client, username):
    client.post("/api/auth/register-account", json={
        "username": username, "password": "TestPass12345",
        "confirm": "TestPass12345"})
    r = client.post("/api/auth/login-account", json={
        "username": username, "password": "TestPass12345"})
    return {"Authorization": f"Bearer {r.json()['token']}"}


class TestMobileAPI(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.headers = _login(self.client, _acc())

    @patch("app.services.mobile_drafts._llm_text", return_value=_GOOD)
    def test_create_batch_generates_drafts(self, _m):
        r = self.client.post("/api/mobile/batches",
                             json={"source": "咖啡店获客", "count": 3},
                             headers=self.headers)
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(body["batch"]["item_count"], 3)
        self.assertEqual(body["batch"]["source_kind"], "keyword")
        items = body["items"]
        self.assertEqual(len(items), 3)
        for it in items:
            self.assertEqual(it["status"], "pending")
            self.assertTrue(it["title"])
            self.assertTrue(it["script"])
            self.assertIsNone(it["video_path"])
        self.bid = body["batch"]["id"]

    def test_empty_source_400(self):
        r = self.client.post("/api/mobile/batches",
                             json={"source": "  ", "count": 3},
                             headers=self.headers)
        self.assertEqual(r.status_code, 400)

    @patch("app.services.mobile_drafts._llm_text",
           side_effect=mobile_drafts.DraftError("未配置 Key"))
    def test_llm_failure_no_leak_batch(self, _m):
        r = self.client.post("/api/mobile/batches",
                             json={"source": "x", "count": 3},
                             headers=self.headers)
        self.assertEqual(r.status_code, 400)
        # 失败时不保留空 batch
        lst = self.client.get("/api/mobile/batches", headers=self.headers).json()
        self.assertEqual(lst["items"], [])

    def test_unauthenticated_401(self):
        fresh = TestClient(app)
        self.assertEqual(fresh.get("/api/mobile/batches").status_code, 401)
        self.assertEqual(fresh.post("/api/mobile/batches",
                                    json={"source": "x"}).status_code, 401)

    @patch("app.services.mobile_drafts._llm_text", return_value=_GOOD)
    def test_list_and_items(self, _m):
        c = self.client.post("/api/mobile/batches",
                             json={"source": "健身打卡", "count": 3},
                             headers=self.headers).json()
        bid = c["batch"]["id"]
        lst = self.client.get("/api/mobile/batches", headers=self.headers).json()
        self.assertEqual(len(lst["items"]), 1)
        self.assertEqual(lst["items"][0]["counts"],
                         {"pending": 3, "generating": 0, "done": 0, "failed": 0})
        items = self.client.get(f"/api/mobile/batches/{bid}/items",
                                headers=self.headers).json()
        self.assertEqual(len(items["items"]), 3)
        iid = items["items"][0]["id"]
        one = self.client.get(f"/api/mobile/items/{iid}",
                              headers=self.headers).json()
        self.assertEqual(one["id"], iid)
        self.assertEqual(one["status"], "pending")

    @patch("app.services.mobile_drafts._llm_text", return_value=_GOOD)
    def test_isolation_cross_user_404(self, _m):
        a = self.client.post("/api/mobile/batches",
                             json={"source": "A 的主题", "count": 2},
                             headers=self.headers).json()
        bid = a["batch"]["id"]
        iid = a["items"][0]["id"]
        # 用户 B 登录
        b_client = TestClient(app)
        b_headers = _login(b_client, _acc())
        # B 的列表为空
        self.assertEqual(b_client.get("/api/mobile/batches",
                                      headers=b_headers).json()["items"], [])
        # B 访问 A 的 batch / item → 404
        self.assertEqual(b_client.get(f"/api/mobile/batches/{bid}/items",
                                      headers=b_headers).status_code, 404)
        self.assertEqual(b_client.get(f"/api/mobile/items/{iid}",
                                      headers=b_headers).status_code, 404)


class TestDraftParsing(unittest.TestCase):
    def test_parse_json_array(self):
        raw = '[{"title":"t1","script":"s1"},{"title":"t2","script":"s2"}]'
        out = mobile_drafts._parse_drafts(raw)
        self.assertEqual(len(out), 2)
        self.assertEqual(out[0]["title"], "t1")

    def test_parse_markdown_fenced(self):
        raw = "```json\n[{\"title\":\"t\",\"script\":\"s\"}]\n```"
        out = mobile_drafts._parse_drafts(raw)
        self.assertEqual(len(out), 1)

    def test_parse_regex_fallback(self):
        raw = '噪声 {"title":"ta","script":"sa"} 中间 {"title":"tb","script":"sb"} 尾'
        out = mobile_drafts._parse_drafts(raw)
        self.assertEqual(len(out), 2)

    def test_parse_empty(self):
        self.assertEqual(mobile_drafts._parse_drafts(""), [])
        self.assertEqual(mobile_drafts._parse_drafts("没有结构的纯文本"), [])

    @patch("app.services.mobile_drafts._llm_text", return_value=_GOOD)
    def test_generate_drafts_count_cap(self, _m):
        out = mobile_drafts.generate_drafts("x", count=999)
        self.assertLessEqual(len(out), 20)
        out2 = mobile_drafts.generate_drafts("x", count=0)
        self.assertEqual(len(out2), 1)


if __name__ == "__main__":
    unittest.main()
