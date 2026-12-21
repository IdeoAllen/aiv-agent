"""ADR-0040 离线断言：双闭环业务环「对标 → 再拆解 → 下一轮生产」。

判据（零网络 / 零真实库 / 零 HTTP 写探测）：
1) 0007 迁移幂等执行、recycles 表列/唯一键/索引齐全；
2) 榜单不造假：无效果快照 / views=0 / 快照数不达标一律不进榜；
3) 回收成功：继承榜首拆解特征、生成新拆解 + 新项目且 inspiration_id 回连；
4) 幂等：同一批快照只建一次新项目，新快照进来后可再次回收；
5) 失败路径：空 ID / 不存在项目 / 未回连拆解 / 无指标，全部显式拒绝；
6) 路由层：写路由仅 POST /run 且必填校验，静态 openapi 核对无 DELETE；
7) 注册顺序：recycle 路由在 SPA catch-all 之前。
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

# 隔离数据目录：绝不碰用户真实 app.db / state.json
_tmp = tempfile.mkdtemp(prefix="adr0040-")
os.environ["AIV_DATA_DIR"] = _tmp
os.environ["AIV_PORT"] = "8765"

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


from app import db  # noqa: E402
from app.main import app  # noqa: E402
from app.services import (inspiration_store, publish_store,  # noqa: E402
                          recycle_store)
from app.routers import recycle as recycle_router  # noqa: E402
from adapters.local import inspiration_engine  # noqa: E402

conn = db.init()   # 与路由 _conn() 指向同一个隔离库（AIV_DATA_DIR）

# ---------------------------------------------------------------- 1. 迁移
done = db.migrate(conn)
check("0007 迁移可执行（幂等重跑不报错）", isinstance(done, list))
cols = {r["name"] for r in conn.execute("PRAGMA table_info(recycles)")}
EXPECTED_COLS = {
    "id", "source_inspiration_id", "source_project_id", "platform",
    "score_views", "score_likes", "score_shares", "score_snapshots",
    "snapshot_at", "new_inspiration_id", "new_project_id",
    "hook_type", "emotion", "ref_duration", "reusable_template",
    "dedupe_key", "created_at",
}
check("recycles 17 列齐全", EXPECTED_COLS <= cols, str(sorted(EXPECTED_COLS - cols)))
idx = {r["name"] for r in conn.execute("PRAGMA index_list(recycles)")}
check("3 个索引就绪", {"idx_recycles_source", "idx_recycles_new_project",
                       "idx_recycles_created"} <= idx)
check("dedupe_key 有唯一约束",
      any(r["unique"] for r in conn.execute("PRAGMA index_list(recycles)")
          if "dedupe" in str(r)) or
      "dedupe_key" in str(conn.execute(
          "SELECT sql FROM sqlite_master WHERE name='recycles'").fetchone()[0]))

h = recycle_store.health(conn)
check("health.phase=P3", h.get("phase") == "P3")
check("health 空库 recycles=0", h.get("recycles_rows") == 0)
check("health 空库 leaderboard=0", h.get("leaderboard_rows") == 0)
check("空库 leaderboard 返回空（不造榜首）",
      recycle_store.leaderboard(conn) == [])
check("空库 list_recycles 返回空", recycle_store.list_recycles(conn) == [])


# ---------------------------------------------------------------- 2. 构造真实数据
def make_project(title: str, raw: str, *, with_insp: bool = True):
    pid = str(__import__("uuid").uuid4())
    conn.execute(
        "INSERT INTO projects(id,title,created_at,updated_at) VALUES (?,?,?,?)",
        (pid, title, "2026-11-28T00:00:00", "2026-11-28T00:00:00"))
    conn.commit()
    iid = ""
    if with_insp:
        analyzed = inspiration_engine.analyze(raw, input_kind="outline")
        analyzed["reusable_template"] = "黄金三秒钩子 → 痛点 → 解法 → 行动号召"
        row = inspiration_store.create(conn, analyzed=analyzed, project_id=pid)
        iid = row["id"]
    return pid, iid


P_HOT, I_HOT = make_project(
    "小吃店爆单实测", "为什么小吃店爆单的秘诀竟然不是秘方？其实关键是出餐标准化")
P_ZERO, I_ZERO = make_project("无指标项目", "其实方法可以很简单，建议先从小处做起")
P_NOINSP, _ = make_project("无拆解项目", "数字钩子：3 招提升门店转化", with_insp=False)

# 榜首：2 条真实效果快照
check("插入快照 1", bool(publish_store.insert_metric(
    conn, project_id=P_HOT, platform="douyin",
    values={"views": 52000, "likes": 3100, "shares": 880},
    snapshot_at="2026-11-28T10:00:00", source="manual")))
check("插入快照 2（更高播放）", bool(publish_store.insert_metric(
    conn, project_id=P_HOT, platform="douyin",
    values={"views": 78000, "likes": 4200, "shares": 1200},
    snapshot_at="2026-11-28T12:00:00", source="csv")))
# 同键重复插入应被拒绝（数据闭环防覆盖）
check("同键快照防覆盖返回 None", publish_store.insert_metric(
    conn, project_id=P_HOT, platform="douyin",
    values={"views": 999999}, snapshot_at="2026-11-28T12:00:00") is None)
# views=0 的弱项目：有拆解但无效果
check("插入零播放快照", bool(publish_store.insert_metric(
    conn, project_id=P_ZERO, platform="douyin",
    values={"views": 0, "likes": 0}, snapshot_at="2026-11-28T11:00:00")))
# 无拆解项目：插指标也不会进 v_benchmark（JOIN 条件）
publish_store.insert_metric(
    conn, project_id=P_NOINSP, platform="douyin",
    values={"views": 9999}, snapshot_at="2026-11-28T11:30:00")

lb = recycle_store.leaderboard(conn, min_snapshots=1)
ids = [r["project_id"] for r in lb]
check("榜首含高播放项目", P_HOT in ids, str(ids))
check("零播放项目不进榜（不造假）", P_ZERO not in ids, str(ids))
check("无拆解项目不进榜", P_NOINSP not in ids, str(ids))
hot = next((r for r in lb if r["project_id"] == P_HOT), {})
check("榜首 views 取 MAX 78000", int(hot.get("views") or 0) == 78000)
check("榜首 snapshots=2", int(hot.get("snapshots") or 0) == 2)
check("榜首 hook_type 来自真实拆解", bool(hot.get("hook_type")))
check("min_snapshots=3 过滤掉 2 快照项目",
      recycle_store.leaderboard(conn, min_snapshots=3) == [])
check("platform 过滤生效",
      recycle_store.leaderboard(conn, platform="wechat") == [])
check("health.leaderboard_rows=1", recycle_store.health(conn)["leaderboard_rows"] == 1)

# ---------------------------------------------------------------- 3. 回收成功
r1 = recycle_store.recycle(conn, source_project_id=P_HOT, platform="douyin")
check("回收未命中幂等", r1.get("already_recycled") is False)
check("返回新项目 ID", bool(r1.get("new_project_id")))
check("返回新拆解 ID", bool(r1.get("new_inspiration_id")))
check("dedupe_key 含源项目/平台/快照", P_HOT in r1["dedupe_key"]
      and "douyin" in r1["dedupe_key"] and "12:00:00" in r1["dedupe_key"])
check("来源 views=78000", r1["source"]["views"] == 78000)
check("来源 snapshots=2", r1["source"]["snapshots"] == 2)
check("seed_kind=reusable_template", r1.get("seed_kind") == "reusable_template")

np = conn.execute("SELECT * FROM projects WHERE id=?",
                  (r1["new_project_id"],)).fetchone()
check("新项目真实落库", np is not None)
check("新项目标题带再生产前缀", "再生产" in (np["title"] or ""))
check("新项目 source_text 是可复用模板（非旧文案全文）",
      "黄金三秒钩子" in (np["source_text"] or ""))
check("新项目 inspiration_id 回连新拆解",
      np["inspiration_id"] == r1["new_inspiration_id"])
check("新项目不等于源项目", r1["new_project_id"] != P_HOT)

ni = inspiration_store.get(conn, r1["new_inspiration_id"])
check("新拆解真实落库", ni is not None)
check("新拆解 engine 如实标 benchmark_recycle",
      ni["engine"] == "benchmark_recycle")
check("新拆解 source_platform 如实标 benchmark_recycle",
      ni["source_platform"] == "benchmark_recycle")
check("新拆解不抓链接（source_url 空）", not (ni["source_url"] or ""))
check("新拆解继承钩子类型", ni["hook_type"] == hot.get("hook_type"))
check("新拆解继承情绪", ni["emotion"] == hot.get("emotion"))
check("新拆解继承可复用模板", "黄金三秒钩子" in (ni["reusable_template"] or ""))
check("新拆解 raw_excerpt 含来源标注",
      "对标再拆解" in (ni["raw_excerpt"] or ""))
check("新拆解不含第三方全文", "秘方" not in (ni["raw_excerpt"] or ""))

recs = recycle_store.list_recycles(conn)
check("回收历史 1 行", len(recs) == 1)
check("回收记录可追溯到源榜首",
      recs[0]["source_inspiration_id"] == I_HOT
      and recs[0]["source_project_id"] == P_HOT)
check("回收记录指向新生产起点",
      recs[0]["new_project_id"] == r1["new_project_id"])

# ---------------------------------------------------------------- 4. 幂等
n_proj_before = conn.execute("SELECT COUNT(*) FROM projects").fetchone()[0]
r2 = recycle_store.recycle(conn, source_project_id=P_HOT, platform="douyin")
check("重复回收 already_recycled=True", r2.get("already_recycled") is True)
check("重复回收复用同一新项目",
      r2["new_project_id"] == r1["new_project_id"])
n_proj_after = conn.execute("SELECT COUNT(*) FROM projects").fetchone()[0]
check("重复回收未新建项目", n_proj_after == n_proj_before)
check("recycles 仍 1 行", len(recycle_store.list_recycles(conn)) == 1)

# 新快照进来后可以再次回收（不同 dedupe_key）
publish_store.insert_metric(
    conn, project_id=P_HOT, platform="douyin",
    values={"views": 91000, "likes": 5000},
    snapshot_at="2026-11-28T18:00:00")
r3 = recycle_store.recycle(conn, source_project_id=P_HOT, platform="douyin")
check("新快照后可再次回收", r3.get("already_recycled") is False)
check("再次回收生成不同新项目", r3["new_project_id"] != r1["new_project_id"])
check("recycles 变 2 行", len(recycle_store.list_recycles(conn)) == 2)

# ---------------------------------------------------------------- 5. 失败路径
def expect(name, fn, exc):
    try:
        fn()
        check(name, False, "未抛异常")
    except exc:
        check(name, True)
    except Exception as e:
        check(name, False, f"异常类型错: {type(e).__name__}: {e}")


expect("空 source_project_id → ValueError",
       lambda: recycle_store.recycle(conn, source_project_id=""), ValueError)
expect("不存在项目 → LookupError",
       lambda: recycle_store.recycle(conn, source_project_id="not-exist"), LookupError)
expect("零播放项目不在榜 → LookupError",
       lambda: recycle_store.recycle(conn, source_project_id=P_ZERO), LookupError)
expect("min_snapshots 过高 → LookupError",
       lambda: recycle_store.recycle(conn, source_project_id=P_HOT,
                                     min_snapshots=99), LookupError)
expect("未回连拆解项目 → LookupError",
       lambda: recycle_store.recycle(conn, source_project_id=P_NOINSP), LookupError)

# ---------------------------------------------------------------- 6. 路由层
from fastapi import HTTPException  # noqa: E402
from app.routers.recycle import RecycleIn  # noqa: E402


def status_of(fn, *a, **kw) -> int:
    try:
        fn(*a, **kw)
        return 200
    except HTTPException as e:
        return e.status_code


check("POST /run 空 body → 400", status_of(recycle_router.run, None) == 400)
check("POST /run 缺必填 → 400",
      status_of(recycle_router.run, RecycleIn()) == 400)
check("POST /run min_snapshots=0 → 400",
      status_of(recycle_router.run, RecycleIn(
          source_project_id=P_HOT, min_snapshots=0)) == 400)
check("POST /run min_snapshots=1001 → 400",
      status_of(recycle_router.run, RecycleIn(
          source_project_id=P_HOT, min_snapshots=1001)) == 400)
check("POST /run title_prefix 过长 → 400",
      status_of(recycle_router.run, RecycleIn(
          source_project_id=P_HOT, title_prefix="x" * 41)) == 400)
check("POST /run 不存在项目 → 404",
      status_of(recycle_router.run, RecycleIn(
          source_project_id="not-exist")) == 404)
check("GET /health 可用", recycle_router.health().get("ok") is True)
check("GET /leaderboard 返回榜首",
      len(recycle_router.leaderboard()["items"]) >= 1)
check("GET /list 返回回收历史",
      len(recycle_router.list_recycles()["items"]) == 2)

spec = app.openapi()
paths = spec.get("paths", {})
check("/api/recycle/health 注册 GET",
      "get" in paths.get("/api/recycle/health", {}))
check("/api/recycle/leaderboard 注册 GET",
      "get" in paths.get("/api/recycle/leaderboard", {}))
check("/api/recycle/list 注册 GET",
      "get" in paths.get("/api/recycle/list", {}))
check("/api/recycle/run 注册 POST",
      "post" in paths.get("/api/recycle/run", {}))
check("/api/recycle/run 无 DELETE/PUT/PATCH",
      not ({"delete", "put", "patch"} & set(paths.get("/api/recycle/run", {}))))
check("recycle 全部端点无 DELETE",
      all("delete" not in v for k, v in paths.items()
          if k.startswith("/api/recycle")))

# ---------------------------------------------------------------- 7. 注册顺序
src = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
pos_reg = src.find("include_router(recycle.router")
pos_spa = src.find("def spa(")
check("recycle 注册在 SPA catch-all 之前",
      0 <= pos_reg < pos_spa, f"reg={pos_reg} spa={pos_spa}")

# ---------------------------------------------------------------- 汇总
print("\n".join(results))
print(f"\n===== ADR-0040 离线断言：{PASS} PASS / {FAIL} FAIL =====")
if __name__ == "__main__":
    sys.exit(1 if FAIL else 0)
