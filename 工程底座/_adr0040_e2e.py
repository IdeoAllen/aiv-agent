"""ADR-0040 端到端双闭环演练（HTTP 实机 / 隔离实例 18771 / 临时库）。

链路（全部真实 HTTP，不 mock、不直接改库）：
  POST /api/projects            建源项目
  POST /api/inspirations        输入端爆款拆解（回连 inspiration_id）
  POST /api/publish-metrics/record ×2   效果回流（真实快照）
  GET  /api/publish-metrics/benchmark   对标
  GET  /api/recycle/leaderboard         真实榜首（过滤无指标）
  POST /api/recycle/run                 再拆解 → 新生产起点
  GET  /api/projects/{new_id}           验证回连与生产种子
  POST /api/jobs (mode=example)         下一轮 8-stage 真实可启动

只针对隔离实例，绝不碰 8765 现有窗口与真实 app.db。
"""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:18771"
PASS, FAIL = 0, 0
results = []


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        results.append(f"  PASS  {name}")
    else:
        FAIL += 1
        results.append(f"  FAIL  {name}  {detail}")


def req(method: str, path: str, body=None):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    r = urllib.request.Request(
        BASE + path, data=data, method=method,
        headers={"Content-Type": "application/json"} if data else {})
    try:
        with urllib.request.urlopen(r, timeout=30) as resp:
            raw = resp.read().decode("utf-8", "ignore")
            return resp.status, (json.loads(raw) if raw.strip().startswith(("{", "[")) else raw)
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "ignore")
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, raw
    except Exception as e:
        return -1, str(e)


# ---------------------------------------------------------------- 0. 就绪
st, health = req("GET", "/api/recycle/health")
check("隔离实例就绪 /api/recycle/health 200", st == 200, str(health)[:160])
check("health.phase=P3", isinstance(health, dict) and health.get("phase") == "P3")
check("0007 迁移已生效（recycles 表可查）",
      isinstance(health, dict) and health.get("ok") is True)
check("初始无回收记录", isinstance(health, dict)
      and health.get("recycles_rows") == 0)

# ---------------------------------------------------------------- 1. 输入端：建项目 + 拆解
RAW = ("为什么小吃店爆单的秘诀竟然不是秘方？其实关键是出餐标准化。"
       "第一步把备料量化，第二步把高峰流程拆成 3 个动作，第三步用看板管出餐。")
st, proj = req("POST", "/api/projects", {
    "title": "小吃店爆单实测 · 闭环演练",
    "source_text": RAW,
    "video_type": "老板口播",
})
check("POST /api/projects 200", st == 200, str(proj)[:160])
PID = proj.get("id") if isinstance(proj, dict) else ""
check("源项目返回 id", bool(PID))

st, insp = req("POST", "/api/inspirations", {
    "project_id": PID,
    "raw_text": RAW,
    "input_kind": "outline",
    "source_platform": "douyin",
})
check("POST /api/inspirations 200（P1 输入端拆解）", st == 200, str(insp)[:160])
IID = insp.get("id") if isinstance(insp, dict) else ""
check("拆解返回 id", bool(IID))
check("拆解产出 suggestions（真实规则引擎）",
      isinstance(insp, dict) and isinstance(insp.get("suggestions"), dict)
      and "tts_emotion" in insp["suggestions"])

# 给拆解补一个可复用模板（PATCH，真实写库）
st, _ = req("PATCH", "/api/inspirations/" + IID, {
    "reusable_template": "黄金三秒钩子 → 痛点 → 三步解法 → 行动号召",
})
check("PATCH /api/inspirations/{id} 200", st == 200)

st, proj2 = req("GET", "/api/projects/" + PID)
check("projects.inspiration_id 已回连拆解",
      isinstance(proj2, dict) and proj2.get("inspiration_id") == IID,
      str(proj2.get("inspiration_id") if isinstance(proj2, dict) else proj2))

# ---------------------------------------------------------------- 2. 末端：效果回流
for snap, views in (("2026-11-28T10:00:00", 52000),
                    ("2026-11-28T12:00:00", 78000)):
    st, r = req("POST", "/api/publish-metrics/record", {
        "project_id": PID, "platform": "douyin",
        "snapshot_at": snap, "source": "manual",
        "views": views, "likes": views // 15, "shares": views // 60,
    })
    check(f"录入效果快照 {snap[-8:]} 200", st == 200, str(r)[:140])

st, bench = req("GET", "/api/publish-metrics/benchmark")
check("GET /api/publish-metrics/benchmark 200", st == 200)
rows = bench.get("items", []) if isinstance(bench, dict) else []
check("对标视图含源项目", any(x.get("project_id") == PID for x in rows))
check("对标 views 取 MAX 78000",
      any(x.get("project_id") == PID and int(x.get("views") or 0) == 78000
          for x in rows))

# ---------------------------------------------------------------- 3. 真实榜首
st, lb = req("GET", "/api/recycle/leaderboard")
check("GET /api/recycle/leaderboard 200", st == 200)
items = lb.get("items", []) if isinstance(lb, dict) else []
hot = next((x for x in items if x.get("project_id") == PID), {})
check("榜首含源项目", bool(hot))
check("榜首 views=78000 / snapshots=2",
      int(hot.get("views") or 0) == 78000
      and int(hot.get("snapshots") or 0) == 2, str(hot)[:200])
check("榜首带钩子/情绪（来自真实拆解）",
      bool(hot.get("hook_type")) or bool(hot.get("emotion")))

# ---------------------------------------------------------------- 4. 再拆解 → 新生产起点
st, rec = req("POST", "/api/recycle/run", {
    "source_project_id": PID, "platform": "douyin",
    "title_prefix": "闭环再生产",
})
check("POST /api/recycle/run 200", st == 200, str(rec)[:200])
check("首次回收未命中幂等", isinstance(rec, dict)
      and rec.get("already_recycled") is False)
NEW_PID = rec.get("new_project_id", "") if isinstance(rec, dict) else ""
NEW_IID = rec.get("new_inspiration_id", "") if isinstance(rec, dict) else ""
check("返回新项目 ID", bool(NEW_PID))
check("返回新拆解 ID", bool(NEW_IID))
check("新项目 ≠ 源项目", NEW_PID != PID)
check("来源快照可追溯（views/snapshots）",
      isinstance(rec, dict) and rec.get("source", {}).get("views") == 78000)

st, np = req("GET", "/api/projects/" + NEW_PID)
check("GET 新项目 200", st == 200)
check("新项目标题带闭环再生产前缀",
      isinstance(np, dict) and "闭环再生产" in (np.get("title") or ""))
check("新项目 source_text = 可复用模板（非旧文案全文）",
      isinstance(np, dict) and "黄金三秒钩子" in (np.get("source_text") or "")
      and "秘方" not in (np.get("source_text") or ""))
check("新项目 inspiration_id 回连新拆解",
      isinstance(np, dict) and np.get("inspiration_id") == NEW_IID)

st, ni = req("GET", "/api/inspirations/" + NEW_IID)
check("新拆解 engine 如实标 benchmark_recycle",
      isinstance(ni, dict) and ni.get("engine") == "benchmark_recycle")
check("新拆解不抓链接（source_url 空）",
      isinstance(ni, dict) and not (ni.get("source_url") or ""))

st, rl = req("GET", "/api/recycle/list")
recs = rl.get("items", []) if isinstance(rl, dict) else []
check("回收历史 1 行可追溯", len(recs) == 1)
check("回收记录来源/去向完整",
      bool(recs) and recs[0].get("source_project_id") == PID
      and recs[0].get("new_project_id") == NEW_PID)

# 幂等
st, rec2 = req("POST", "/api/recycle/run", {"source_project_id": PID})
check("重复回收 200", st == 200)
check("重复回收 already_recycled=True",
      isinstance(rec2, dict) and rec2.get("already_recycled") is True)
check("重复回收复用同一新项目",
      isinstance(rec2, dict) and rec2.get("new_project_id") == NEW_PID)
st, rl2 = req("GET", "/api/recycle/list")
check("重复回收未新增记录",
      len((rl2.get("items", []) if isinstance(rl2, dict) else [])) == 1)

# ---------------------------------------------------------------- 5. 下一轮生产真实可启动
st, run = req("POST", "/api/jobs", {
    "project_id": NEW_PID, "mode": "example", "step_ms": 30,
})
check("POST /api/jobs（新项目 8-stage）200", st == 200, str(run)[:180])
check("调度器接受新项目 ok=True",
      isinstance(run, dict) and run.get("ok") is True)

import time  # noqa: E402
for _ in range(20):
    st, jobs = req("GET", "/api/jobs?project_id=" + NEW_PID)
    jr = jobs.get("items", []) if isinstance(jobs, dict) else (jobs if isinstance(jobs, list) else [])
    if jr:
        break
    time.sleep(0.4)
check("新项目已产生 job 行（下一轮生产确已启动）", bool(jr), str(jobs)[:180])
check("job 归属新项目", bool(jr) and all(
    (x.get("project_id") == NEW_PID) for x in jr if isinstance(x, dict)))

# ---------------------------------------------------------------- 6. 负向 / 静态契约
st, _ = req("POST", "/api/recycle/run", {})
check("POST /run 空 body → 400", st == 400)
st, _ = req("POST", "/api/recycle/run", {"source_project_id": ""})
check("POST /run 缺必填 → 400", st == 400)
st, _ = req("POST", "/api/recycle/run", {"source_project_id": "not-exist"})
check("POST /run 不存在项目 → 404", st == 404)
st, spec = req("GET", "/openapi.json")
rpaths = spec.get("paths", {}) if isinstance(spec, dict) else {}
check("openapi 含 4 个 recycle 端点",
      all(p in rpaths for p in ("/api/recycle/health",
                                "/api/recycle/leaderboard",
                                "/api/recycle/list", "/api/recycle/run")))
check("recycle 全部端点无 DELETE",
      all("delete" not in v for k, v in rpaths.items()
          if k.startswith("/api/recycle")))

print("\n".join(results))
print(f"\n===== ADR-0040 端到端双闭环：{PASS} PASS / {FAIL} FAIL =====")
sys.exit(1 if FAIL else 0)
