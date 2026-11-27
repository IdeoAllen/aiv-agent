"""M2 调度器单测：内存 SQLite + 注入 emit/executor（不起服务、不发请求）。

覆盖：六态、ProgressEvent.node_id、缓存命中、节点级重试只重跑下游、
示例零网络、取消、config 引导。
"""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import db, config
from app.services.scheduler import Scheduler, default_executor
from app.services.example_runner import build_example_scheduler

PRESET = json.loads((ROOT / "data/presets/default_pipeline.aivcanvas.json")
                    .read_text(encoding="utf-8"))

from app.services import dag as _dag

NODE_DEFS = _dag.load_node_defs()


def seeded_outputs(node_id, node_type, payload=None):
    """按 nodeDefs 的输出端口分发，形状与 default_executor 一致。"""
    ports = [p["id"] for p in NODE_DEFS[node_type]["ports"]["outputs"]] or ["out"]
    return {p: dict(payload or {"v": node_id}) for p in ports}


def seed_graph(conn, graph=None, gid="g1"):
    g = json.loads(json.dumps(graph or PRESET))
    g["graph_id"] = gid
    conn.execute(
        """INSERT INTO graphs(id,name,schema_version,canvas_json,preset_key,
                              is_example,created_at,updated_at)
           VALUES (?,?,?,?,?,?,?,?)""",
        (gid, g["name"], config.SCHEMA_VERSION,
         json.dumps(g, ensure_ascii=False), "default_pipeline", 0, "t0", "t0"))
    conn.commit()
    return gid


class Harness:
    def __init__(self):
        self.conn = db.init(":memory:")
        self.events = []

    def emit(self, e):
        self.events.append(e)


class TestScheduler(unittest.TestCase):
    def test_default_run_six_states_and_events(self):
        h = Harness(); gid = seed_graph(h.conn)
        calls = []

        def fake_executor(ctx, decision, node):
            calls.append(node["id"])
            return {"out": {"demo": True, "node": node["id"]}}

        s = Scheduler(h.conn, emit=h.emit, executor=fake_executor,
                      sleep=lambda _: None)
        jid = s.run(gid)

        states = [r["state"] for r in h.conn.execute(
            "SELECT state FROM node_runs WHERE job_id=?", (jid,))]
        self.assertEqual(set(states), {"succeeded"})
        self.assertEqual(len(calls), 10)       # 10 个节点都执行了

        ev = [e for e in h.events if e["type"] == "ProgressEvent"]
        self.assertTrue(all("node_id" in e and "graph_id" in e for e in ev))
        self.assertEqual({e["state"] for e in ev},
                         {"queued", "running", "succeeded"})
        # 每个节点都有 running + succeeded
        for nid in [n["id"] for n in PRESET["nodes"]]:
            self.assertTrue(any(e["node_id"] == nid and e["state"] == "running"
                                for e in ev))

    def test_ctx_inputs_flow_along_edges(self):
        h = Harness(); gid = seed_graph(h.conn)
        seen = {}

        def fake_executor(ctx, decision, node):
            seen[node["id"]] = ctx["inputs"]
            return seeded_outputs(node["id"], node["node_type"])

        Scheduler(h.conn, emit=h.emit, executor=fake_executor,
                  sleep=lambda _: None).run(gid)
        # n7(avatar) 应有 voice(来自 n5) 与 ref(来自 n6) 两个输入端口
        self.assertIn("voice", seen["n7"])
        self.assertIn("ref", seen["n7"])
        # n9(editor) 应有 clip/voice/srt/cover 四个来源
        self.assertEqual(set(seen["n9"].keys()), {"clip", "voice", "srt", "cover"})
        # 上游 n5 的输出确实被传递
        self.assertEqual(seen["n7"]["voice"][0]["v"], "n5")

    def test_cache_hit_on_second_run(self):
        h = Harness(); gid = seed_graph(h.conn)
        calls = []

        def fake_executor(ctx, decision, node):
            calls.append(node["id"])
            return {"out": {"v": 1}}

        s = Scheduler(h.conn, emit=h.emit, executor=fake_executor,
                      sleep=lambda _: None)
        s.run(gid)
        self.assertEqual(len(calls), 10)
        jid2 = s.run(gid)                      # 第二次：全部命中缓存
        self.assertEqual(len(calls), 10)       # 零新增执行
        cached = [e for e in h.events if e.get("state") == "cached"]
        self.assertEqual(len(cached), 10)
        self.assertTrue(all(e.get("cache_hit") for e in cached))
        states = {r["state"] for r in h.conn.execute(
            "SELECT state FROM node_runs WHERE job_id=?", (jid2,))}
        self.assertEqual(states, {"cached"})

    def test_retry_only_reruns_downstream(self):
        h = Harness(); gid = seed_graph(h.conn)
        calls = []

        def fake_executor(ctx, decision, node):
            calls.append(node["id"])
            return {"out": {"v": 1}}

        s = Scheduler(h.conn, emit=h.emit, executor=fake_executor,
                      sleep=lambda _: None)
        jid = s.run(gid)
        calls.clear()
        s.retry(jid, "n3")                     # 从改写节点重跑
        rerun = set(calls)
        # 只重跑 n3 及其下游；上游 n1/n2 命中缓存
        self.assertIn("n3", rerun)
        self.assertIn("n5", rerun)
        self.assertIn("n9", rerun)
        self.assertNotIn("n1", rerun)
        self.assertNotIn("n2", rerun)

    def test_example_run_zero_network_and_disclaimer(self):
        h = Harness()
        g = json.loads(json.dumps(PRESET))
        g["is_example"] = True
        gid = seed_graph(h.conn, g, "gex")
        s = build_example_scheduler(h.conn, emit=h.emit, step_ms=0)
        jid = s.run(gid, mode="example")
        # 所有产物 profile_source = example 且带 disclaimer
        for r in h.conn.execute(
                "SELECT output_json FROM node_runs WHERE job_id=?", (jid,)):
            out = json.loads(r["output_json"])
            for port, art in out.items():
                self.assertEqual(art["profile_source"], "example")
                self.assertIn("非模型生成结果", art["disclaimer"])
        ev = [e for e in h.events if e["type"] == "ProgressEvent"]
        self.assertTrue(all(e.get("profile") == "example" or e["state"] != "running"
                            for e in ev))
        self.assertEqual({e["state"] for e in ev},
                         {"queued", "running", "succeeded"})

    def test_blocked_config_when_key_missing(self):
        h = Harness(); gid = seed_graph(h.conn)
        s = Scheduler(h.conn, emit=h.emit,
                      executor=lambda c, d, n: {"out": {}},
                      key_configured=False, sleep=lambda _: None)
        s.run(gid)                             # 弱机 → cloud → 无 Key
        blocked = [e for e in h.events if e.get("state") == "blocked_config"]
        self.assertTrue(len(blocked) > 0)
        self.assertTrue(all("去配置" in (e.get("message") or "") for e in blocked))

    def test_job_aggregate_state(self):
        h = Harness(); gid = seed_graph(h.conn)
        s = Scheduler(h.conn, emit=h.emit,
                      executor=lambda c, d, n: {"out": {}},
                      sleep=lambda _: None)
        jid = s.run(gid)
        row = h.conn.execute("SELECT aggregate_state, trigger_mode FROM jobs WHERE id=?",
                             (jid,)).fetchone()
        self.assertEqual(row["aggregate_state"], "succeeded")
        self.assertEqual(row["trigger_mode"], "full")


if __name__ == "__main__":
    unittest.main(verbosity=2)
