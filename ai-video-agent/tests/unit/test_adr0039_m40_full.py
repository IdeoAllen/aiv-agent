"""ADR-0039 离线断言：4.0 全量 skill 契约补齐（零网络 / 零真实库 / 零 HTTP 写探测）。

判据：
1) 静态 openapi 核对 15 个 4.0 原路径全部注册、动词正确、无 DELETE；
2) 写路由必填校验（空 body 不触发真实链路）；
3) 真值服务纯函数返回自有真值，不写死 done/100%；
4) 引擎专属 skill 如实回显 builtin / changed=false，不伪造启停；
5) 两态字节一致由外部 sync 脚本校验。
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

# 隔离数据目录：绝不碰用户真实 app.db / state.json
_tmp = tempfile.mkdtemp(prefix="adr0039-")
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


# ---------------------------------------------------------------- 1. 路由注册
from app.main import app  # noqa: E402

spec = app.openapi()
paths = spec.get("paths", {})

EXPECTED = {
    ("post", "/chat/aliyun/"): "bailianModelChat:Gne",
    ("post", "/config/storage_path/"): "setStoragePath:Ate",
    ("get", "/version/"): "getVersion:Ete",
    ("get", "/algorithm/tts/info/"): "getTtsInfo:$te",
    ("get", "/background_music/"): "getMusic:sne",
    ("get", "/video/clip_template/"): "getTemplate:une",
    ("get", "/cover/"): "getCoverAll:tne",
    ("get", "/files/list/"): "listFilesInFolder:Bne",
    ("post", "/files/upload/"): "uploadFile:kne",
    ("post", "/srt/"): "getSrt:ane",
    ("post", "/audio/cancel/"): "canelAudio:Ine",
    ("post", "/video/meta_human_video/cancel/"): "canelVideo:Fne",
    ("get", "/activation/info/"): "getActivationInfo:Dte",
    ("post", "/algorithm/start/"): "start:$ne",
    ("post", "/algorithm/stop/"): "stop:Mne",
}
for (verb, path), skill in EXPECTED.items():
    ok = path in paths and verb in paths[path]
    check(f"路径 {verb.upper():4s} {path:42s} [{skill}]",
          ok, f"found={list(paths.get(path, {}).keys())}")

# 既有 20 条 4.0 原路径未被破坏
LEGACY = [
    ("get", "/config/prompt/"), ("post", "/config/prompt/"),
    ("get", "/config/"), ("post", "/config/"),
    ("get", "/config/storage_path/"), ("get", "/algorithm/status/"),
    ("get", "/audio/progress/"), ("get", "/video/meta_human_video/progress/"),
    ("get", "/video/clip_template/info/"), ("get", "/cover/template/info/"),
    ("get", "/video/publish/platforms/"), ("get", "/video/publish/accounts/"),
    ("post", "/text/douyin/"), ("post", "/text/douyin/parse/"),
    ("post", "/text/douyin/parse/cloud/"), ("post", "/text/douyin/transcribe/"),
    ("post", "/text/rewrite/"), ("post", "/text/bailian_app/"),
    ("post", "/title/"), ("post", "/title/v2/"),
]
for verb, path in LEGACY:
    check(f"既有契约未回归 {verb.upper():4s} {path}",
          path in paths and verb in paths[path])

# 本轮新增路由无 DELETE（写路由探测红线）
new_paths = {p for _, p in EXPECTED}
bad_verbs = [(p, v) for p in new_paths for v in ("delete", "put", "patch")
             if v in paths.get(p, {})]
check("新增契约无 DELETE/PUT/PATCH", not bad_verbs, str(bad_verbs))

# ---------------------------------------------------------- 2. 写路由必填校验
from fastapi import HTTPException  # noqa: E402
from app.routers import m40_full as r  # noqa: E402

for fn, kwargs, label in (
    (r.set_storage_path, {}, "set_storage_path 空 body"),
    (r.get_srt, {}, "get_srt 空 body"),
):
    try:
        fn(**kwargs)
        check(f"{label} 应 400", False, "未抛异常")
    except HTTPException as e:
        check(f"{label} 应 400", e.status_code == 400, f"got {e.status_code}")

# upload 的 file 是 FastAPI 必填参数（空 body 直接 422，不进函数体）
up = paths.get("/files/upload/", {}).get("post", {})
body = up.get("requestBody", {})
check("/files/upload/ 有 multipart requestBody", bool(body.get("content", {}).get(
    "multipart/form-data") or body.get("content", {}).get(
        "application/x-www-form-urlencoded")), str(body.get("content", {}).keys()))
check("/files/upload/ file 必填", body.get("required") is True)

# ------------------------------------------------------------ 3. 真值服务
from app.services import m40_full as s  # noqa: E402
from app import config  # noqa: E402

v = s.version()
check("version 自有真值（不冒充 4.0）",
      v.get("product") == "一念口播智能体 · 视频工作台" and
      v.get("mode") == "zero-config-standalone" and
      "version" in v)

bgm = s.background_music()
check("background_music 返回真实随包素材", bgm["total"] >= 1 and
      all(x["url"].startswith("/media/bgm/") for x in bgm["items"]),
      f"total={bgm['total']}")

cl = s.cover_list()
check("cover_list 返回自有封面真值",
      cl["total"] >= 1 and all(x["url"].startswith("/media/") for x in cl["items"]),
      f"total={cl['total']}")

fl = s.list_files("uploads")
check("list_files 白名单内正常返回", "error" not in fl and "items" in fl)
check("list_files 拒绝未知 root", "error" in s.list_files("etc"))
check("list_files 拒绝路径越界", "error" in s.list_files("uploads", "../../Windows"))

srt = s.srt_rows({})
check("srt_rows 返回真实字幕行（非造假）",
      srt["total"] >= 1 and srt.get("source", "").endswith(".srt") and
      all("time" in row and "text" in row for row in srt["rows"]),
      f"source={srt.get('source')} total={srt['total']}")
check("srt_rows 拒绝绝对路径", s.srt_rows({"audio_file": "C:/Windows/x.srt"})[
    "source"] == "rejected")

act = s.activation_info()
check("activation_info 如实标注 offline", act.get("mode") == "offline" and
      "activated" in act)

start = s.algorithm_control("start")
stop = s.algorithm_control("stop")
check("algorithm start 不伪造启停", start["changed"] is False and
      start["mode"] == "builtin" and "status" in start)
check("algorithm stop 不伪造启停", stop["changed"] is False and
      stop["mode"] == "builtin")
check("algorithm 状态来自真实探测（非写死 open）",
      isinstance(start["status"], dict) and
      "v2_voice_status" in start["status"])

# setStoragePath：写入 → 读回闭环 + 如实声明不改运行时目录
p1 = s.set_storage_path({"storage_dir": "D:/some/pref"})
p2 = s.storage_path_with_pref()
check("setStoragePath 写入→GET 读回生效",
      p2.get("user_preference") == "D:/some/pref", str(p2.get("user_preference")))
check("setStoragePath 如实声明不改写运行时目录",
      p1.get("applied_to_runtime") is False and
      p2.get("applied_to_runtime") is False)
p3 = s.set_storage_path({"storage_dir": ""})
check("setStoragePath 空串=清键回落默认",
      s.storage_path_with_pref().get("user_preference") == "")

# bailianModelChat 参数形态（无 Key 时如实报错，绝不造假文案）
r1 = s.bailian_model_chat({})
check("bailianModelChat 空内容如实报错", r1.get("ok") is False and
      not r1.get("text"))
# 禁用 socket 后，带 prompt 也不能回显/造假
import socket  # noqa: E402
_orig = socket.socket


def _deny(*a, **k):
    raise OSError("network disabled in offline assertion")


socket.socket = _deny
try:
    r2 = s.bailian_model_chat({"prompt": "写一句黄金三秒钩子"})
    check("bailianModelChat 断网不造假（无 Key 明确报错）",
          r2.get("ok") is False and "Key" in r2.get("message", ""),
          str(r2))
finally:
    socket.socket = _orig

# ------------------------------------------------------------ 4. 路由层封装
check("chat_aliyun 成功响应结构对齐 4.0 je 封装",
      set(r._ok({}).keys()) == {"code", "message", "data"})
check("chat_aliyun 失败结构 code!=0",
      r._fail("x")["code"] != 0 and r._fail("x")["message"] == "x")

# ---------------------------------------------------------------- 输出
print("\n".join(results))
print(f"\nADR-0039 OFFLINE ASSERT: {PASS} PASS / {FAIL} FAIL / {PASS + FAIL} TOTAL")
if __name__ == "__main__":
    sys.exit(1 if FAIL else 0)
