"""M2 DAG 算法单测：拓扑/环检测/端口校验/必填输入/dirty 传播/hash。纯标准库。"""
import json
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.services import dag

PRESET = json.loads((ROOT / "data/presets/default_pipeline.aivcanvas.json")
                    .read_text(encoding="utf-8"))


class TestTopo(unittest.TestCase):
    def test_preset_topo(self):
        nodes = {n["id"]: n for n in PRESET["nodes"]}
        order = dag.topo_sort(nodes, PRESET["edges"])
        self.assertEqual(len(order), 10)
        # n1 先于 n2，n3 先于 n4/n5，n7 先于 n9，n9 先于 n10
        for a, b in [("n1", "n2"), ("n2", "n3"), ("n3", "n4"),
                     ("n3", "n5"), ("n7", "n9"), ("n9", "n10")]:
            self.assertLess(order.index(a), order.index(b))

    def test_cycle_detected(self):
        nodes = {"a": {}, "b": {}, "c": {}}
        edges = [{"source": "a", "target": "b"},
                 {"source": "b", "target": "c"},
                 {"source": "c", "target": "a"}]
        with self.assertRaises(dag.CycleError):
            dag.topo_sort(nodes, edges)

    def test_stable_order(self):
        nodes = {f"n{i}": {} for i in range(5)}
        self.assertEqual(dag.topo_sort(nodes, []), ["n0", "n1", "n2", "n3", "n4"])


class TestValidate(unittest.TestCase):
    def test_preset_valid(self):
        issues = dag.validate(PRESET)
        self.assertEqual(issues, [])          # 无 error 也无 warn

    def test_port_type_mismatch(self):
        g = json.loads(json.dumps(PRESET))
        g["edges"][0]["sourceHandle"] = "media"
        g["edges"][0]["targetHandle"] = "transcript"   # video -> text
        # 该 target 端口在 asr 上不存在，先改成存在的端口做类型不匹配
        g["edges"][1]["sourceHandle"] = "srt"           # srt -> text 不匹配
        with self.assertRaises(dag.GraphValidationError) as cm:
            dag.validate(g)
        codes = {i["code"] for i in cm.exception.issues}
        self.assertTrue(codes & {"PORT_TYPE_MISMATCH", "BAD_TARGET_PORT",
                                 "BAD_SOURCE_PORT", "MISSING_REQUIRED_INPUT"})

    def test_missing_required_input(self):
        g = json.loads(json.dumps(PRESET))
        g["edges"] = [e for e in g["edges"] if e["target"] != "n7"]
        with self.assertRaises(dag.GraphValidationError) as cm:
            dag.validate(g)
        codes = {i["code"] for i in cm.exception.issues}
        self.assertIn("MISSING_REQUIRED_INPUT", codes)

    def test_unknown_node_type(self):
        g = json.loads(json.dumps(PRESET))
        g["nodes"][0]["node_type"] = "no.such.node"
        with self.assertRaises(dag.GraphValidationError) as cm:
            dag.validate(g)
        self.assertIn("UNKNOWN_NODE_TYPE",
                      {i["code"] for i in cm.exception.issues})

    def test_cycle_in_validate(self):
        g = json.loads(json.dumps(PRESET))
        g["edges"].append({"id": "cycle", "source": "n10",
                           "sourceHandle": "result", "target": "n1",
                           "targetHandle": "media"})
        with self.assertRaises(dag.GraphValidationError) as cm:
            dag.validate(g)
        self.assertIn("CYCLE", {i["code"] for i in cm.exception.issues})

    def test_port_not_multiple(self):
        g = json.loads(json.dumps(PRESET))
        # 再连一条到 n9.clip（非 multiple）→ 汇聚非法
        g["edges"].append({"id": "dup", "source": "n1",
                           "sourceHandle": "media", "target": "n9",
                           "targetHandle": "clip"})
        with self.assertRaises(dag.GraphValidationError) as cm:
            dag.validate(g)
        self.assertIn("PORT_NOT_MULTIPLE",
                      {i["code"] for i in cm.exception.issues})


class TestDirtyHash(unittest.TestCase):
    def test_dirty_downstream(self):
        nodes = {n["id"]: n for n in PRESET["nodes"]}
        succ = dag.successors(nodes, PRESET["edges"])
        dirty = dag.dirty_downstream("n3", succ)
        # n3 -> n4, n5 -> n7 -> n9 -> n10（n4 无下游）
        self.assertIn("n3", dirty)
        self.assertIn("n5", dirty)
        self.assertIn("n7", dirty)
        self.assertIn("n9", dirty)
        self.assertIn("n10", dirty)
        self.assertNotIn("n1", dirty)          # 上游不标脏
        self.assertNotIn("n2", dirty)

    def test_input_hash_stable_and_sensitive(self):
        n = {"id": "n3", "params": {"temperature": 0.7}}
        h1 = dag.input_hash(n, ["aaa"], "adapters.local.rewrite", "local", None)
        h2 = dag.input_hash(n, ["aaa"], "adapters.local.rewrite", "local", None)
        self.assertEqual(h1, h2)
        h3 = dag.input_hash(n, ["bbb"], "adapters.local.rewrite", "local", None)
        self.assertNotEqual(h1, h3)            # 上游输出变了 → hash 变
        n2 = {"id": "n3", "params": {"temperature": 0.9}}
        h4 = dag.input_hash(n2, ["aaa"], "adapters.local.rewrite", "local", None)
        self.assertNotEqual(h1, h4)            # 参数变了 → hash 变
        self.assertEqual(len(h1), 64)

    def test_build_ctx_inputs_by_port(self):
        edges = [
            {"source": "a", "sourceHandle": "out", "target": "c", "targetHandle": "in_a"},
            {"source": "b", "sourceHandle": "out", "target": "c", "targetHandle": "in_a"},
            {"source": "b", "sourceHandle": "p2", "target": "c", "targetHandle": "in_b"},
        ]
        outputs = {"a": {"out": {"v": 1}}, "b": {"out": {"v": 2}, "p2": {"v": 3}}}
        got = dag.build_ctx_inputs("c", edges, outputs)
        self.assertEqual(len(got["in_a"]), 2)
        self.assertEqual(got["in_b"], [{"v": 3}])


if __name__ == "__main__":
    unittest.main(verbosity=2)
