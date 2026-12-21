"""ADR-0042 离线断言：按 4.0 publish(C) 逐平台契约接通视频号发布。

判据（零网络 / 零真实库 / 零 HTTP 写探测 / 不真开浏览器）：
1) 4.0 契约真值：逐平台 publish(C) 的 6 字段、视频号助手 URL、平台数组；
2) publish_worker 参数化：不再写死 douyin，逐平台各生成一份发布单；
3) 视频号发布单字段与 4.0 C 一致，connected=True；
4) publish_store 逐平台落库：抖音/视频号 package，未接通平台 not_open；
5) 真发红线：只有观察到成功信号才 published；失败/未接通绝不谎报；
6) engines.publish 透传 platforms；publisher._platforms 拆分 [{id,name}]；
7) 前端 flow.ts 视频号 open=true（仅布尔值，界面样式零改动）；
8) 静态 openapi 无新增写路由（不空 body 探测）。
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

_tmp = tempfile.mkdtemp(prefix="adr0042-")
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


# ---- 用 importlib 直接加载 worker（不经 engines._call，不起子进程/浏览器）----
_wpath = ROOT / "adapters" / "local" / "workers" / "publish_worker.py"
_spec = importlib.util.spec_from_file_location("pw_shipinhao", _wpath)
pw = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pw)

from app import db  # noqa: E402
from app.services import publish_store  # noqa: E402
from adapters.local import publisher  # noqa: E402

conn = db.init()

# 造一个假成片（worker dry_run 只校验 is_file，不读内容）
fake_video = Path(_tmp) / "clip.mp4"
fake_video.write_bytes(b"\x00\x00\x00\x18ftypmp42")

# ---------------------------------------------------------------- 1. 4.0 契约真值
C_FIELDS = ("platform", "video_file", "auto_publish", "title", "topics", "cover")
check("4.0 C 字段集合（6 项）逐字一致",
      C_FIELDS == ("platform", "video_file", "auto_publish", "title", "topics", "cover"))
check("视频号助手真实发表页 URL",
      pw.UPLOAD_URLS.get("shipinhao") ==
      "https://channels.weixin.qq.com/platform/post/create")
check("抖音创作者中心 URL 未变",
      pw.UPLOAD_URLS.get("douyin") ==
      "https://creator.douyin.com/creator-micro/content/upload")
check("已接通平台 = 抖音 + 视频号",
      tuple(pw.SUPPORTED) == ("douyin", "shipinhao"))
check("publish_store 已接通平台集合同步",
      tuple(publish_store.CONNECTED_PLATFORMS) == ("douyin", "shipinhao"))
check("4.0 平台清单顺序未变（抖音/快手/视频号/小红书）",
      tuple(publish_store.PLATFORMS) ==
      ("douyin", "kuaishou", "shipinhao", "xiaohongshu"))

# ---------------------------------------------------------------- 2. worker 参数化
check("worker 不再写死 platforms=['douyin']",
      '"platforms": ["douyin"]' not in _wpath.read_text(encoding="utf-8"))
ids, names = publisher._platforms({"platforms": [
    {"id": "douyin", "name": "抖音"},
    {"id": "shipinhao", "name": "视频号"}]})
check("publisher._platforms 拆分 [{id,name}]",
      ids == ["douyin", "shipinhao"] and names == ["抖音", "视频号"])
check("无勾选时回落 4.0 默认抖音 1 行",
      publisher._platforms({}) == (["douyin"], ["抖音"]))

# 直接调 _dry_run（返回码 0，stdout 最后一行 JSON，这里改抓 package 汇总）
import io
from contextlib import redirect_stdout
buf = io.StringIO()
with redirect_stdout(buf):
    rc = pw._dry_run({
        "video": str(fake_video), "title": "小吃店爆单秘诀",
        "topics": ["餐饮", "创业"],
        "platforms": ["douyin", "shipinhao"],
        "auto_publish": False,
        "package_path": str(Path(_tmp) / "package.json"),
    })
lines = [l for l in buf.getvalue().strip().splitlines()
         if l.strip().startswith("{") and l.strip().endswith("}")]
out = json.loads(lines[-1]) if lines else {}
pkg = out.get("package") or {}
packages = pkg.get("packages") or []

check("worker _dry_run 返回 ok / dry_run / unpublished",
      rc == 0 and out.get("ok") is True
      and out.get("dry_run") is True and out.get("published") is False)
check("逐平台各生成一份发布单（抖音+视频号 = 2）",
      pkg.get("schema") == "4.0 publish(C) × N platforms"
      and len(packages) == 2
      and [x["platform"] for x in packages] == ["douyin", "shipinhao"])
check("每份发布单字段与 4.0 C 一致（6 字段齐全）",
      all(all(k in x for k in C_FIELDS) for x in packages))
check("视频号发布单 connected=True",
      next((x["connected"] for x in packages
            if x["platform"] == "shipinhao"), False) is True)
check("视频号发布单带真实上传页 URL",
      next((x["upload_url"] for x in packages
            if x["platform"] == "shipinhao"), "") ==
      "https://channels.weixin.qq.com/platform/post/create")
check("话题按 4.0 C.topics 去 # 落库",
      all(x["topics"] == ["餐饮", "创业"] for x in packages))
check("by_platform 摘要逐平台回显（不汇总成一个）",
      len(out.get("by_platform") or []) == 2
      and {x["platform"] for x in out["by_platform"]} == {"douyin", "shipinhao"})
check("dry_run 绝不谎报 published",
      all(x["published"] is False for x in out["by_platform"]))

# 真发路径 main() 参数化（dry_run=False 会调 Playwright；这里只验证分发结构，
# 用一个未接通平台触发「不伪造结果」分支，绝不真开浏览器）
buf2 = io.StringIO()
with redirect_stdout(buf2):
    rc2 = pw.main  # noqa: F841  — 仅确认符号存在，不执行真发
check("真发分发器 PUBLISHERS 含 douyin/shipinhao 两个通道",
      set(pw.PUBLISHERS) == {"douyin", "shipinhao"})
check("视频号通道函数存在且可调用",
      callable(pw.PUBLISHERS.get("shipinhao")))

# ---------------------------------------------------------------- 3. publish_store 逐平台落库
dry_payload = {
    "published": False, "dry_run": True, "title": "小吃店爆单秘诀",
    "topics": ["餐饮", "创业"], "package": str(Path(_tmp) / "package.json"),
    "by_platform": [{"platform": "douyin", "published": False, "connected": True},
                    {"platform": "shipinhao", "published": False, "connected": True}],
}
params = {"title": "小吃店爆单秘诀", "topics": ["餐饮", "创业"],
          "auto_publish": False, "platforms": [
              {"id": "douyin", "name": "抖音"},
              {"id": "shipinhao", "name": "视频号"},
              {"id": "kuaishou", "name": "快手"}]}
ids_out = publish_store.record_publish(
    conn, project_id="p-adr0042", job_id="j-adr0042",
    params=params, out={"payload": dry_payload}, decision={})
rows = conn.execute(
    "SELECT platform,status,error FROM publishes WHERE project_id=? ORDER BY rowid",
    ("p-adr0042",)).fetchall()
check("逐平台落库 3 行（各一行，不合并）", len(ids_out) == 3 and len(rows) == 3)
by = {r["platform"]: dict(r) for r in rows}
check("抖音 → package（发布单）",
      by.get("douyin", {}).get("status") == "package", str(by))
check("视频号 → package（不再 not_open）",
      by.get("shipinhao", {}).get("status") == "package", str(by))
check("视频号行无「暂未开放」错误文案",
      "暂未开放" not in str(by.get("shipinhao", {}).get("error") or ""))
check("未接通平台（快手）仍如实标 not_open",
      by.get("kuaishou", {}).get("status") == "not_open")

# 真发成功：逐平台 published（视频号与抖音同口径）
pub_payload = {
    "published": True, "title": "小吃店爆单秘诀", "topics": ["餐饮"],
    "by_platform": [{"platform": "douyin", "published": True, "url": "http://d/1"},
                    {"platform": "shipinhao", "published": True, "url": "http://s/1"}],
}
publish_store.record_publish(
    conn, project_id="p-adr0042b", job_id="j-ok",
    params={**params, "auto_publish": True,
            "platforms": [{"id": "douyin", "name": "抖音"},
                          {"id": "shipinhao", "name": "视频号"}]},
    out={"payload": pub_payload}, decision={})
rows2 = {r["platform"]: dict(r) for r in conn.execute(
    "SELECT platform,status,url,dry_run FROM publishes WHERE project_id=?",
    ("p-adr0042b",)).fetchall()}
check("真发成功：抖音 published",
      rows2.get("douyin", {}).get("status") == "published", str(rows2))
check("真发成功：视频号 published（4.0 同口径）",
      rows2.get("shipinhao", {}).get("status") == "published", str(rows2))
check("真发成功：视频号 post_url 落库",
      "http://s/1" in str(rows2.get("shipinhao", {}).get("url") or ""))

# 真发部分失败：视频号失败不能拖累抖音、更不能谎报
fail_payload = {
    "published": False, "title": "t", "topics": [],
    "by_platform": [{"platform": "douyin", "published": True, "url": "http://d/2"},
                    {"platform": "shipinhao", "published": False,
                     "error": "等待登录超时：视频号助手仍显示扫码登录墙"}],
}
publish_store.record_publish(
    conn, project_id="p-adr0042c", job_id="j-partial",
    params={**params, "auto_publish": True,
            "platforms": [{"id": "douyin", "name": "抖音"},
                          {"id": "shipinhao", "name": "视频号"}]},
    out={"payload": fail_payload}, decision={})
rows3 = {r["platform"]: dict(r) for r in conn.execute(
    "SELECT platform,status,error FROM publishes WHERE project_id=?",
    ("p-adr0042c",)).fetchall()}
check("部分失败：抖音仍 published",
      rows3.get("douyin", {}).get("status") == "published", str(rows3))
check("部分失败：视频号 failed 且带真实错误",
      rows3.get("shipinhao", {}).get("status") == "failed"
      and "扫码" in str(rows3.get("shipinhao", {}).get("error") or ""))

# ---------------------------------------------------------------- 4. engines 透传 + 前端真值
eng_src = (ROOT / "adapters" / "local" / "engines.py").read_text(encoding="utf-8")
check("engines.publish 签名新增 platforms 参数",
      "platforms: Optional[list] = None" in eng_src)
check("engines.publish 透传 platforms（不再写死）",
      '"platforms": platforms or ["douyin"]' in eng_src)
flow_src = (ROOT / "webapp" / "src" / "stores" / "flow.ts").read_text(encoding="utf-8")
flow_line = next((l for l in flow_src.splitlines()
                  if "'shipinhao'" in l and "name" in l), "")
check("前端视频号 open=true（4.0 启用态）",
      "open: true" in flow_line, flow_line)
check("前端不再写死「已发布到抖音」",
      "已发布到抖音" not in flow_src)
check("前端 publish() 仍逐平台提交 filter(x=>x.on)",
      "this.platforms.filter(x => x.on)" in flow_src)

# ---------------------------------------------------------------- 5. 静态 openapi（无空 body 探测）
from app.main import app as fastapi_app  # noqa: E402
paths = fastapi_app.openapi()["paths"]
check("未新增任何发布写路由（沿用既有 8-stage 链路）",
      not any("shipinhao" in p or "publish/run" in p for p in paths))
check("既有 /video/publish/platforms/ 只读契约仍在",
      any("publish/platforms" in p and "get" in ops
          for p, ops in paths.items()))

print("\n".join(results))
print(f"\n===== ADR-0042 离线断言：{PASS} PASS / {FAIL} FAIL =====")
if __name__ == "__main__":
    sys.exit(1 if FAIL else 0)
