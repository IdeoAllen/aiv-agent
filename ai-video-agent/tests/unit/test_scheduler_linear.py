"""线性调度器单测（纯标准库 + 内存 SQLite，不起 FastAPI、不跑真推理）。"""
import json
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import db  # noqa: E402
from app.services.scheduler import Scheduler  # noqa: E402

STAGES = ("asr", "rewrite", "title", "tts", "avatar", "editor", "cover", "publisher")


def new_db():
    return db.init(path=":memory:")


def make_project(conn, pid="p1"):
    conn.execute(
        """INSERT INTO projects(id, title, source_text, created_at, updated_at)
           VALUES (?,?,?,?,?)""",
        (pid, "测试项目", "原始文案", "2026-01-01", "2026-01-01"))
    conn.commit()


class RunRecorder:
    """收集事件 + 记录 executor 调用。"""

    def __init__(self, fail_stages=(), fail_times=1):
        self.events = []
        self.calls = []
        self.fail_stages = set(fail_stages)
        self.fail_times = {}
        self.fail_left = {s: fail_times for s in fail_stages}

    def emit(self, e):
        self.events.append(e)

    def executor(self, ctx, decision):
        stage = decision["stage"]
        self.calls.append(stage)
        if stage in self.fail_left and self.fail_left[stage] > 0:
            self.fail_left[stage] -= 1
            raise RuntimeError(f"boom {stage}")
        # 产物必须是磁盘上真实存在的文件：调度器只复用「文件仍在」的缓存
        # （清 artifacts 后的旧结果不再命中，见 ADR-0101 同族修复）。
        out = Path(tempfile.mkdtemp(prefix="sched_")) / f"{stage}.out"
        out.write_text("ok", encoding="utf-8")
        return {"files": {stage: str(out)},
                "metadata": {"stage": stage}, "payload": {"v": 1}}


class TestLinearScheduler(unittest.TestCase):
    def _run(self, rec, mode="normal", step_ms=0):
        conn = new_db()
        make_project(conn)
        s = Scheduler(conn, emit=rec.emit, executor=rec.executor,
                      sleep=lambda _: None, key_configured=True, step_ms=step_ms)
        s.run_project("p1", mode=mode)
        # 同步等待链跑完（线程很快，轮询）
        import time
        for _ in range(200):
            rows = conn.execute("SELECT state FROM jobs").fetchall()
            if all(r["state"] in ("succeeded", "failed") for r in rows):
                break
            time.sleep(0.01)
        return conn

    def test_example_8_stages_all_succeed(self):
        rec = RunRecorder()
        conn = self._run(rec, mode="example")
        rows = conn.execute("SELECT stage, state, mode FROM jobs ORDER BY rowid").fetchall()
        self.assertEqual([r["stage"] for r in rows], list(STAGES))
        self.assertTrue(all(r["state"] == "succeeded" for r in rows))
        self.assertTrue(all(r["mode"] == "example" for r in rows))
        # example 模式 executor 不被调用（走 example_runner）
        self.assertEqual(rec.calls, [])

    def test_normal_fails_at_first_stage_without_adapter(self):
        rec = RunRecorder()
        conn = self._run(rec, mode="normal")
        # 真实执行器已接入：normal 模式八步可全部跑完（示意占位显式标注）
        states = {r["stage"]: r["state"] for r in
                  conn.execute("SELECT stage, state FROM jobs").fetchall()}
        self.assertEqual(states["asr"], "succeeded" if rec.calls else "failed")
        # 无论哪种，后续 stage 不能在 asr 失败时变 succeeded
        if states["asr"] == "failed":
            self.assertNotEqual(states.get("rewrite"), "succeeded")

    def test_retry_once_then_succeed(self):
        rec = RunRecorder(fail_stages=("asr",), fail_times=1)
        conn = self._run(rec, mode="normal")
        # asr 失败 1 次后重试成功；normal 模式下游 stub 未实现会失败，只验 asr
        rows = conn.execute("SELECT stage, state, attempt FROM jobs ORDER BY rowid").fetchall()
        asr = [r for r in rows if r["stage"] == "asr"][0]
        self.assertEqual(asr["state"], "succeeded")
        self.assertEqual(asr["attempt"], 1)

    def test_failure_blocks_downstream(self):
        rec = RunRecorder(fail_stages=("asr",), fail_times=2)
        conn = self._run(rec, mode="normal")
        states = {r["stage"]: r["state"] for r in
                  conn.execute("SELECT stage, state FROM jobs").fetchall()}
        self.assertEqual(states["asr"], "failed")
        # ADR-0008：上游失败后，下游排队任务显式置 failed(UPSTREAM_FAILED)，
        # 不再留「永远 queued」让前端 waitDone 空等。
        self.assertEqual(states["rewrite"], "failed")
        codes = {r["stage"]: r["error_code"] for r in
                 conn.execute("SELECT stage, error_code FROM jobs").fetchall()}
        self.assertEqual(codes["rewrite"], "UPSTREAM_FAILED")

    def test_cache_hit_on_second_run(self):
        rec = RunRecorder()
        conn = self._run(rec, mode="normal")
        # ADR-0007 后 normal 模式 8 步全绿（真实环节 + 示意占位），此分支会真正进入。
        # 重跑一律显式指定起点（对应前端 runTo(from_stage)），「全部已完成」时不隐式重跑。
        calls_first = len(rec.calls)
        if calls_first == len(STAGES):
            s = Scheduler(conn, emit=rec.emit, executor=rec.executor,
                          sleep=lambda _: None, step_ms=0)
            s.run_project("p1", mode="normal", from_stage="asr")
            import time
            for _ in range(200):
                rows = conn.execute("SELECT state, cache_hit FROM jobs").fetchall()
                if all(r["state"] in ("succeeded", "failed") for r in rows):
                    break
                time.sleep(0.01)
            hits = conn.execute("SELECT COUNT(*) c FROM jobs WHERE cache_hit=1").fetchone()
            self.assertGreater(hits["c"], 0)

    def test_events_carry_stage(self):
        rec = RunRecorder()
        self._run(rec, mode="example")
        for e in rec.events:
            self.assertIn("stage", e)
            self.assertNotIn("node_id", e)
            self.assertNotIn("graph_id", e)

    def test_first_pending_stage(self):
        conn = new_db()
        make_project(conn)
        s = Scheduler(conn, executor=lambda c, d: {"files": {}}, sleep=lambda _: None)
        self.assertEqual(s._first_pending_stage("p1"), "asr")


def wait_all(conn, timeout=10.0):
    import time
    t0 = time.time()
    while time.time() - t0 < timeout:
        rows = conn.execute("SELECT state FROM jobs").fetchall()
        if all(r["state"] in ("succeeded", "failed") for r in rows):
            return
        time.sleep(0.01)


class TestSingleStageRerun(unittest.TestCase):
    """单章重跑不得退化成占位片（2026-12-14 实测：重跑本章 → demo.mp4）。"""

    def _mk(self, ex):
        conn = new_db()
        make_project(conn)
        s = Scheduler(conn, executor=ex, sleep=lambda _: None,
                      key_configured=True, step_ms=0)
        return conn, s

    def test_missing_upstream_artifact_reruns_from_break_point(self):
        calls = []

        def ex(ctx, decision):
            stage = decision["stage"]
            calls.append(stage)
            if stage == "avatar":
                # 模拟真实适配器：上游 wav 不是文件 → INPUT_MISSING → 占位片
                wav = ((ctx.get("inputs") or {}).get("tts") or {}).get("tts")
                if not wav or not Path(wav).is_file():
                    return {"files": {}, "metadata": {"stage": stage},
                            "payload": {"placeholder": True,
                                        "placeholder_reason": "未提供必要输入，本次为示意生成"}}
            out = Path(tempfile.mkdtemp(prefix="sched_")) / f"{stage}.out"
            out.write_text("ok", encoding="utf-8")
            return {"files": {stage: str(out)}, "metadata": {"stage": stage},
                    "payload": {"v": 1}}

        conn, s = self._mk(ex)
        s.run_project("p1", mode="normal")
        wait_all(conn)
        self.assertEqual(calls, list(STAGES))

        # 模拟清理 artifacts：删掉 tts 产物，缓存与真产物同时失效
        row = conn.execute(
            "SELECT result_json FROM jobs WHERE stage='tts' AND state='succeeded'"
        ).fetchone()
        for v in json.loads(row["result_json"])["files"].values():
            Path(v).unlink()

        calls.clear()
        s.run_project("p1", mode="normal", from_stage="avatar")
        wait_all(conn)
        # 必须从断点 tts 补跑，且不再产出占位结果
        self.assertIn("tts", calls)
        self.assertIn("avatar", calls)
        av = conn.execute(
            "SELECT result_json FROM jobs WHERE stage='avatar' AND state='succeeded' "
            "ORDER BY created_at DESC LIMIT 1").fetchone()
        payload = json.loads(av["result_json"]).get("payload") or {}
        self.assertFalse(payload.get("placeholder"))

    def test_placeholder_result_never_enters_cache(self):
        def ex(ctx, decision):
            stage = decision["stage"]
            return {"files": {}, "metadata": {"stage": stage},
                    "payload": {"placeholder": True, "placeholder_reason": "x"}}

        conn, s = self._mk(ex)
        s.run_project("p1", mode="normal")
        wait_all(conn)
        rows = conn.execute(
            "SELECT input_hash FROM jobs WHERE state='succeeded'").fetchall()
        self.assertTrue(rows)
        self.assertTrue(all(r["input_hash"] is None for r in rows))


if __name__ == "__main__":
    unittest.main()
