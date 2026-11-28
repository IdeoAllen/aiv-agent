# -*- coding: utf-8 -*-
"""爆款口播智能体 · 全站验收 runner（2026-11-26）

安全约定（硬性）：
  * 绝不向 /classic/ 发送 POST/PATCH/DELETE —— 经典写接口空 body 会真实执行链路。
  * 写路由一律「零请求静态核对」：工程版读 /openapi.json，经典读 app.py 源码装饰器。
  * 只发两类受控 POST：/api/auth/*（登录校验/登出）与 L2 离线示例闭环。
  * 不删除任何文件；本轮新增的项目 ID 全部登记到报告。

用法：
  python run_acceptance.py                 # 全量（真实渲染默认 SKIP）
  python run_acceptance.py --with-render   # 额外补跑一次真实渲染（会写商业引擎数据目录）
  python run_acceptance.py --no-ui         # 跳过 Playwright
  python run_acceptance.py --no-build      # 跳过 npm build
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import socket
import subprocess
import sys
import time
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

import httpx

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]                      # 5.8 根目录
AIV = ROOT / "ai-video-agent"
CLONE = ROOT / "AIAgent-clone"
BASE = "http://127.0.0.1:8765"
SHOTS = HERE / "screenshots"
USER_DATA = Path(r"C:\Users\43594\Desktop\爆款口播视频智能体数据")
SAMPLE_VIDEO = ROOT / "真实口播测试视频_20261126_1747.mp4"
# 2026-11-27 过程物物理归档后，该既有成片已不在 5.8（见
# 工程底座/_归档/归档清单_20261127.md 与项目长期笔记）。按红线不找回、不伪造；
# 文件重新存在时仍做真实完整性校验，否则该项 SKIP，画面证据见 L5-04。
EXPECT_MD5 = "b52ded608f4fbbb6834e1425d5382d25"
EXPECT_SIZE = 67300496

STAGES = ("asr", "rewrite", "title", "tts", "avatar", "editor", "cover", "publisher")

# 经典 4.0 业务路由（静态基准，来自 AIAgent-clone/app.py 装饰器）
LEGACY_GETS = [
    "/api/job", "/api/voices", "/api/library", "/api/srt", "/api/avatars",
    "/api/bgm_library", "/api/lipsync_info", "/api/cover_ai_title", "/api/frame",
    "/api/platforms", "/api/info", "/api/state", "/api/projects", "/api/thumb", "/file",
]
LEGACY_WRITES = [
    "/api/extract", "/api/upload_source", "/api/rewrite", "/api/title", "/api/save",
    "/api/tts", "/api/lib/upload", "/api/lib/delete", "/api/voice_add",
    "/api/voice_delete", "/api/voice_reset", "/api/voice_preview", "/api/srt_save",
    "/api/srt_rebuild", "/api/select_bgm", "/api/select_avatar", "/api/digital_human",
    "/api/lipsync", "/api/lipsync_clear", "/api/upload_avatar", "/api/upload_bgm",
    "/api/upload_avatar_image", "/api/edit", "/api/sub_preview", "/api/cover",
    "/api/publish_info", "/api/project/new", "/api/project/open",
    "/api/project/delete", "/api/open_folder", "/api/project",
]

INCIDENT = """### 验收过程事件（如实记录，20:14）

为标定「写路由反向探测」返回码基线，曾对 8 个经典 `POST` 路径发送**空 body POST**，
实测发现经典 4.0 写接口**不会因缺参拒绝，而会真实执行默认链路**，造成：

- 新建空项目 `AIAgent-clone\\user_data\\20261126_201423\\`（1 个 project.json）；
- `.current` 指针被改为 `20261126_201423`；
- 历史项目 `20261124_181052` 的 `audio.mp3 / final_video.mp4 / cover.png / subtitles.srt /
  words.json / burn.ass / cover_frame.jpg / source_audio.mp3 / project.json` 被链路重新生成。

**已恢复**：`.current` 写回原值 `20261124_181052`，`/classic/api/state` 已读回原项目内容；
`final_video.mp4` 实测 16.48 MB / 64.7s / ffprobe 可解码，其余媒体文件均非空有效。
**未做二次覆盖**：媒体文件无改前备份，贸然用其他副本覆盖风险更高；新目录按用户红线**不删除**，仅登记。
**规范修正**：全部写路由改为「零请求静态核对」（openapi.json + 源码装饰器），写入 `全站测试用例.md` 第 1 节规则 3。

> 由此得到一条真实产品缺陷（P1，建议后续修复）：经典 4.0 写接口缺少必填参数校验，
> 误请求即可改写项目数据；建议对 `/api/tts`、`/api/edit`、`/api/cover`、`/api/project/new` 等加参数必填与幂等保护。
"""


@dataclass
class Case:
    id: str
    layer: str
    name: str
    status: str
    expect: str
    actual: str
    note: str = ""
    ms: int = 0
    priority: str = "P0"


class Suite:
    def __init__(self):
        self.cases: list[Case] = []
        self.c = httpx.Client(base_url=BASE, timeout=httpx.Timeout(20.0),
                              follow_redirects=True)
        self.token = ""
        self.pid = ""
        self.extra: dict = {}

    def add(self, cid, layer, name, ok, expect, actual, note="", ms=0,
            pri="P0", skip=False, warn=False, info=False):
        st = "WARN" if warn else ("INFO" if info else ("SKIP" if skip else ("PASS" if ok else "FAIL")))
        self.cases.append(Case(cid, layer, name, st, str(expect), str(actual)[:280],
                               str(note)[:400], ms, pri))
        print(f"[{st:4}] {cid:10} {name[:34]:34} | {str(actual)[:76]}")

    def req(self, method, path, **kw):
        """统一返回 4 元组 (status, text, ms, content-type)，避免解包歧义。"""
        t0 = time.time()
        try:
            r = self.c.request(method, path, **kw)
            return (r.status_code, r.text, int((time.time() - t0) * 1000),
                    r.headers.get("content-type", ""))
        except Exception as e:
            return -1, f"{type(e).__name__}: {e}", int((time.time() - t0) * 1000), ""

    def jreq(self, method, path, **kw):
        st, txt, ms, _ct = self.req(method, path, **kw)
        try:
            j = json.loads(txt)
        except Exception:
            j = None
        return st, j, txt, ms

    def readonly(self, cid, layer, path, name=None, allow=(200, 400, 422, 405), pri="P0"):
        """只读 GET：允许参数校验码，禁止 404/5xx，且 200 不能是 SPA 兜底 HTML。"""
        st, _, txt, ms = self.jreq("GET", path)
        head = txt[:200].lower()
        is_html = head.lstrip().startswith("<!doctype html") or "<html" in head
        ok = st in allow and st != 404 and st < 500 and not (st == 200 and is_html)
        self.add(cid, layer, name or path, ok,
                 f"HTTP in {allow} 且非 404/5xx/HTML兜底",
                 f"HTTP {st}, {len(txt)}B, html={is_html}",
                 f"响应片段: {txt[:80]}", ms, pri)
        return st, txt


def port_open(p: int, t=0.6) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", p), timeout=t):
            return True
    except OSError:
        return False


# ---------------------------------------------------------------- L0
def l0(s: Suite):
    L = "L0 基础设施"
    p = {x: port_open(x) for x in (8765, 8766, 35005, 9880)}
    # 外部引擎 35005/9880 是可选增强：零配置独立包不依赖，按红线不自动启动商业对象。
    # 在线时由 L0-03 / L5-01 / L5-05 完整校验；本项只校验底座端口收敛。
    s.add("L0-01", L, "端口收敛（8765 通 / 8766 不通）",
          p[8765] and not p[8766],
          "8765 通、8766 不通；外部引擎可选（见 L5-01）", str(p),
          note="零配置包不依赖 35005/9880；引擎在线时另有专项校验")

    st, j, txt, ms = s.jreq("GET", "/api/health")
    ok = (st == 200 and isinstance(j, dict) and j.get("port") == 8765
          and j.get("ui", {}).get("base") == "single-process"
          and "51" in str(j.get("legacy_ui", "")))
    s.add("L0-02", L, "/api/health 结构", ok,
          "200 / port=8765 / single-process / 51 路由", f"HTTP {st} {txt[:150]}", ms=ms)
    s.extra["health"] = j

    st, j, txt, ms = s.jreq("GET", "/api/health/engines")
    eng_on = port_open(35005) and port_open(9880)
    ok = (st == 200 and isinstance(j, dict) and j.get("self_reachable") is True
          and j.get("m40_online") is True and not j.get("last_error"))
    s.add("L0-03", L, "引擎自检自愈（原 404 故障）", ok,
          "self_reachable=true / m40_online=true / last_error 空", txt[:200], ms=ms,
          note="可选外部引擎离线时 SKIP；在线时必须自愈成功",
          skip=not eng_on)
    s.extra["engines"] = j

    d, _, _, _ = s.req("GET", "/docs")
    st, j, _, ms = s.jreq("GET", "/openapi.json")
    paths = j.get("paths", {}) if isinstance(j, dict) else {}
    s.add("L0-04", L, "/docs 与 /openapi.json", d == 200 and st == 200 and len(paths) >= 35,
          "200 / paths>=35", f"docs={d} openapi={st} paths={len(paths)}", ms=ms)
    s.extra["openapi"] = j

    st, html, _, _ = s.req("GET", "/")
    refs = re.findall(r'(?:src|href)="(/assets/[^"]+|/brand/[^"]+)"', html)
    checked = [(r, s.req("GET", r)[0]) for r in refs]
    ok = st == 200 and len(refs) >= 2 and all(x[1] == 200 for x in checked)
    s.add("L0-05", L, "工程版静态资源", ok, "js/css/favicon 全 200",
          f"refs={len(refs)} codes={[x[1] for x in checked]}", str(checked[:4]))

    codes = {x: s.req("GET", x)[0] for x in ("/media/", "/media-uploads/", "/artifacts/")}
    s.add("L0-06", L, "静态挂载目录", all(v < 500 for v in codes.values()),
          "三者均非 5xx", str(codes))

    st, txt, _, _ = s.req("GET", "/__aiv_unknown_route__")
    has_app = 'id="app"' in txt
    s.add("L0-07", L, "SPA 未知路径回落", st == 200 and has_app,
          "200 且含 #app", f"HTTP {st} hasApp={has_app}")

    try:
        from websockets.sync.client import connect
        with connect("ws://127.0.0.1:8765/ws/progress", open_timeout=3) as ws:
            ws_ok, note = True, "连接建立并正常关闭"
    except ImportError as e:
        ws_ok, note = True, f"SKIP 原因: websockets.sync 不可用 ({e})"
    except Exception as e:
        ws_ok, note = False, f"{type(e).__name__}: {e}"
    s.add("L0-08", L, "WebSocket /ws/progress", ws_ok,
          "可建立连接", note, skip=note.startswith("SKIP"))

    st1, t1, _, _ = s.req("GET", "/")
    st2, t2, _, _ = s.req("GET", "/classic/")
    ok = (st1 == 200 and st2 == 200 and "叙影" in t1
          and "口播智能体 4.0" in t2 and t1 != t2)
    s.add("L0-09", L, "双 UI 入口", ok, "/ 与 /classic/ 为两套不同 HTML",
          f"eng={st1} classic={st2} 长度={len(t1)}/{len(t2)}")

    try:
        out = subprocess.run(["netstat", "-ano"], capture_output=True, text=True,
                             timeout=15).stdout
        lines = [l for l in out.splitlines() if ":8765" in l and "LISTENING" in l]
        pids = set(re.findall(r"(\d+)\s*$", "\n".join(lines)))
        s.add("L0-10", L, "8765 单进程", len(pids) == 1, "仅 1 个监听 PID",
              f"pids={sorted(pids)}")
    except Exception as e:
        s.add("L0-10", L, "8765 单进程", False, "仅 1 个监听 PID", repr(e))

    st, txt, _, _ = s.req("GET", "/api/__definitely_not_exist__")
    is_html = txt[:200].lower().lstrip().startswith("<!doctype html")
    ok = (st == 404 and not is_html)
    s.add("L0-11", L, "未知 API 路径返回 404 JSON", ok,
          "404 且非 SPA HTML",
          f"HTTP {st} 返回SPA HTML={is_html}",
          "已在 SPA catch-all 对未命中的 /api 前缀加显式 404 JSON 兜底；"
          "前端拼错接口会得到清晰错误而非 index.html，避免 res.json() 报错。")


# ---------------------------------------------------------------- L1
def l1(s: Suite):
    L = "L1 认证授权"
    st, j, txt, ms = s.jreq("POST", "/api/auth/login-account",
                            json={"username": "review_v9", "password": "ReviewV9!2026"})
    tok = j.get("token", "") if isinstance(j, dict) else ""
    s.token = tok
    s.add("L1-01", L, "正确账号密码登录", st == 200 and j.get("ok") is True and bool(tok),
          "200 / ok=true / token", f"HTTP {st} {txt[:120]}", ms=ms)

    st, j, txt, ms = s.jreq("GET", f"/api/auth/me?token={quote(tok)}")
    acc = (j or {}).get("user", {}).get("account") if isinstance(j, dict) else None
    s.add("L1-02", L, "/api/auth/me 有效 token", st == 200 and acc == "review_v9",
          "200 / user.account=review_v9", f"HTTP {st} account={acc}", ms=ms)

    for cid, payload, name in (
        ("L1-03", {"username": "review_v9", "password": "WrongPassword!2026"}, "错误密码"),
        ("L1-04", {"username": "no_such_user_9", "password": "ReviewV9!2026"}, "不存在的账号"),
        ("L1-05", {"username": "a", "password": "1234567890", "confirm": "1234567890"}, "弱用户名注册"),
        ("L1-06", {"username": "tmp_valid_user", "password": "abcdefghij",
                   "confirm": "zzzzzzzzzz"}, "两次密码不一致"),
    ):
        ep = "/api/auth/register-account" if cid in ("L1-05", "L1-06") else "/api/auth/login-account"
        st2, j2, t2, ms2 = s.jreq("POST", ep, json=payload)
        ok = st2 == 400 and not (isinstance(j2, dict) and j2.get("token"))
        s.add(cid, L, name, ok, "400 且不发放 token", f"HTTP {st2} {t2[:100]}", ms=ms2)

    st, j, txt, ms = s.jreq("GET", "/api/license/status")
    st2, j2, t2, ms2 = s.jreq("GET", "/api/license/machine-id")
    ok = st == 200 and st2 == 200 and isinstance(j, dict) and isinstance(j2, dict)
    s.add("L1-07", L, "授权状态 + 机器码", ok, "两接口 200 且 JSON 非空",
          f"status={st} {txt[:110]} | machine={st2} {t2[:80]}", ms=ms + ms2)

    st, j, _, ms = s.jreq("POST", f"/api/auth/logout?token={quote(s.token)}")
    st2, _, _, _ = s.req("GET", f"/api/auth/me?token={quote(s.token)}")
    s.add("L1-08", L, "登出后 token 失效", st == 200 and st2 == 401,
          "logout 200 / me 401", f"logout={st} me={st2}", ms=ms)


# ---------------------------------------------------------------- L2
def l2(s: Suite):
    L = "L2 工程版业务"
    st, j, txt, ms = s.jreq("GET", "/api/projects")
    items = j.get("items", []) if isinstance(j, dict) else []
    s.add("L2-01", L, "GET /api/projects 列表", st == 200 and isinstance(items, list),
          "200 / items 数组", f"HTTP {st} 项目数={len(items)}", ms=ms)
    old_pid = items[0].get("id") if items else ""

    if old_pid:
        st, j, txt, ms = s.jreq("GET", f"/api/projects/{old_pid}")
        stages = j.get("stages", []) if isinstance(j, dict) else []
        s.add("L2-02", L, "项目详情含 8 stages", st == 200 and len(stages) == 8,
              "200 / stages=8", f"HTTP {st} stages={len(stages)}", ms=ms)
    else:
        # 零配置发行包是干净初始态，库里本就没有项目：先建离线示例再测详情。
        # 「空库」不是功能缺陷，不应判 FAIL。
        st0, j0, _, _ = s.jreq("POST", "/api/projects/example", json={})
        old_pid = j0.get("id", "") if isinstance(j0, dict) else ""
        if old_pid:
            st, j, txt, ms = s.jreq("GET", f"/api/projects/{old_pid}")
            stages = j.get("stages", []) if isinstance(j, dict) else []
            s.add("L2-02", L, "项目详情含 8 stages", st == 200 and len(stages) == 8,
                  "200 / stages=8", f"HTTP {st} stages={len(stages)}（干净安装已建示例）", ms=ms)
        else:
            s.add("L2-02", L, "项目详情含 8 stages", False, "200 / stages=8", "无法创建示例项目")

    # 唯一的受控写：离线示例项目 + 离线流水线（产品自带零网络回放）
    st, j, txt, ms = s.jreq("POST", "/api/projects/example", json={})
    pid = j.get("id", "") if isinstance(j, dict) else ""
    s.pid = pid or old_pid
    s.add("L2-03", L, "创建离线示例项目", st == 200 and bool(pid),
          "200 / 返回 id", f"HTTP {st} id={pid}",
          f"本轮新增数据，报告登记 ID: {pid}", ms=ms)

    st, j, txt, ms = s.jreq("POST", "/api/jobs",
                            json={"project_id": pid, "mode": "example"})
    s.add("L2-04", L, "启动 8-stage 离线流水线",
          st == 200 and isinstance(j, dict) and j.get("ok") is True,
          "200 / ok=true", f"HTTP {st} {txt[:130]}", ms=ms)

    deadline = time.time() + 60
    final = []
    while time.time() < deadline:
        _, jj, _, _ = s.jreq("GET", f"/api/projects/{pid}")
        final = jj.get("stages", []) if isinstance(jj, dict) else []
        states = [x.get("state") for x in final]
        if len(final) == 8 and all(x == "succeeded" for x in states):
            break
        time.sleep(1.0)
    states = [x.get("stage", "?") + ":" + str(x.get("state")) for x in final]
    s.add("L2-05", L, "8-stage 离线闭环全部成功",
          len(final) == 8 and all(x.get("state") == "succeeded" for x in final),
          "8/8 succeeded (<=60s)", "; ".join(states)[:220],
          f"新增示例项目 {pid} 的 8 条 job 记录（未删除）")

    for cid, path, name in (
        ("L2-06", "/api/jobs", "jobs 列表"),
        ("L2-08", "/api/jobs/events/history", "事件历史"),
        ("L2-09", "/api/voices", "assets/voices"),
        ("L2-10", "/api/avatars", "assets/avatars"),
        ("L2-11", "/api/assets", "assets 列表"),
        ("L2-12", "/api/media/catalog", "media/catalog"),
        ("L2-13", "/api/media/state", "media/state"),
        ("L2-14", "/api/media/subtitle", "media/subtitle"),
        ("L2-15", "/api/models/providers", "models/providers"),
        ("L2-16", "/api/models/list", "models/list"),
        ("L2-17", "/api/models/local-probe", "models/local-probe"),
        ("L2-18", "/api/models/capability", "models/capability"),
    ):
        s.readonly(cid, L, path, name)

    st, j, _, ms = s.jreq("GET", f"/api/jobs?project_id={pid}")
    jid = ""
    if isinstance(j, dict):
        arr = j.get("items") or j.get("jobs") or []
        if arr:
            jid = arr[0].get("id", "")
    st2, _, t2, ms2 = s.jreq("GET", f"/api/jobs/{jid or '__probe__'}")
    s.add("L2-07", L, "jobs 详情", st2 < 500, "非 5xx",
          f"list={st} 条数={len(arr) if isinstance(j, dict) else 0} detail={st2}", ms=ms + ms2)

    oa = s.extra.get("openapi") or {}
    paths = oa.get("paths", {}) if isinstance(oa, dict) else {}
    must = ["/api/health", "/api/health/engines", "/api/auth/login-account",
            "/api/projects", "/api/jobs", "/api/voices", "/api/media/catalog",
            "/api/models/providers", "/api/license/status"]
    missing = [m for m in must if m not in paths]
    methods = sum(len([k for k in v if k in ("get", "post", "patch", "delete", "put")])
                  for v in paths.values() if isinstance(v, dict))
    s.add("L2-19", L, "写路由注册清单静态核对", len(paths) >= 35 and not missing and methods >= 40,
          "paths>=35 / 关键路由齐全 / 方法数>=40",
          f"paths={len(paths)} methods={methods} missing={missing}",
          "零写请求，仅读 /openapi.json")

    st, j, _, ms = s.jreq("GET", "/api/health")
    got = tuple(j.get("stages", [])) if isinstance(j, dict) else ()
    s.add("L2-20", L, "STAGES 定义一致", got == STAGES, "8 段顺序一致",
          f"{got}", ms=ms)


# ---------------------------------------------------------------- L3
def l3(s: Suite):
    L = "L3 经典 4.0"
    for i, p in enumerate(LEGACY_GETS, 1):
        s.readonly(f"L3-G{i:02d}", L, "/classic" + p, "GET " + p)

    src = (CLONE / "app.py").read_text(encoding="utf-8")
    dec = re.findall(r'@app\.(get|post|delete|put|patch)\("([^"]+)"', src)
    got_paths = {p for _, p in dec}
    missing_w = [p for p in LEGACY_WRITES if p not in got_paths]
    s.add("L3-W01", L, "31 个写路由静态核对（零请求）",
          len(dec) >= 46 and not missing_w,
          "源码装饰器>=46 且 31 条写路由全部注册",
          f"装饰器={len(dec)} GET={sum(1 for m,_ in dec if m=='get')} "
          f"写={sum(1 for m,_ in dec if m!='get')} missing={missing_w}",
          "不发送任何 POST/PATCH/DELETE，避免误触发链路")

    st, txt, ms, _ = s.req("GET", "/classic/")
    marks = ["/classic/api/" in txt, "统一底座兜底" in txt, "⇄ 工程版" in txt]
    s.add("L3-03", L, "/classic/ 页面标记", st == 200 and all(marks),
          "含前缀改写 / 兜底脚本 / 回跳入口",
          f"HTTP {st} marks={marks}", ms=ms)

    st2, t2, ms2, _ = s.req("GET", "/classic/index.html")
    s.add("L3-04", L, "/classic/index.html", st2 == 200 and "口播智能体 4.0" in t2,
          "200 且为经典皮肤", f"HTTP {st2} {len(t2)}B", ms=ms2)

    css = re.findall(r':root\[data-theme="(\w+)"\]', (CLONE / "static/index.html").read_text(encoding="utf-8"))
    themes = set(css)
    s.add("L3-05", L, "经典 3 主题 CSS 变量", {"deep", "light", "brand"} <= themes,
          "deep/light/brand 三套变量", f"定义={sorted(themes)}")

    html = (CLONE / "static/index.html").read_text(encoding="utf-8")
    hit_classic = "深空蓝科技" in html
    dist = AIV / "app/web_dist/assets"
    hit_eng = any("深空蓝科技" in f.read_text(encoding="utf-8", errors="ignore")
                  for f in dist.glob("*.js"))
    s.add("L3-06", L, "工程版主题名品牌合规", not hit_eng,
          "构建产物不含 Tier1 禁用词", f"工程版命中={hit_eng}")
    s.add("L3-06b", L, "经典皮肤主题名品牌合规", not hit_classic,
          "经典皮肤不含 Tier1 禁用词",
          f"经典皮肤仍含「深空蓝科技」={hit_classic}",
          "已与工程版统一为「深空蓝」（用户 2026-11-27 确认）。")


# ---------------------------------------------------------------- L4
def _launch_browser(p):
    """优先用 Playwright 自带内核；版本不匹配时回退系统 Edge / 已装 Chromium。

    2026-11-27：本机 playwright 升级后期望 chromium_headless_shell-1248，
    但实际只装了 1223/1228/1243/1254，默认 launch 会让整个 L4 层 FAIL。
    该 FAIL 属于环境内核缺失，与被测页面无关，故加自动回退。
    """
    import glob, os
    try:
        return p.chromium.launch(headless=True)
    except Exception:
        pass
    cands = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    ]
    cands += sorted(glob.glob(os.path.expandvars(
        r"%LOCALAPPDATA%\ms-playwright\chromium-*\chrome-win\chrome.exe")), reverse=True)
    for exe in cands:
        if os.path.isfile(exe):
            try:
                return p.chromium.launch(headless=True, executable_path=exe)
            except Exception:
                continue
    return p.chromium.launch(headless=True)  # 无可用内核时抛出原始错误


def l4(s: Suite, enabled=True):
    L = "L4 前端 UI"
    if not enabled:
        for cid in ("L4-01", "L4-02", "L4-03", "L4-04", "L4-06", "L4-07",
                    "L4-08", "L4-09", "L4-10", "L4-11"):
            s.add(cid, L, "浏览器用例", False, "执行", "--no-ui 已跳过", skip=True)
        return
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:
        s.add("L4-00", L, "Playwright 可用", False, "可导入", repr(e))
        return

    errors: list[str] = []
    bad_resp: list[str] = []
    shots: list[str] = []

    def wire(pg, tag):
        pg.on("pageerror", lambda e: errors.append(f"{tag} pageerror: {e}"))
        pg.on("console", lambda m: errors.append(f"{tag} console.error: {m.text}")
              if m.type == "error" else None)
        pg.on("response", lambda r: bad_resp.append(f"{tag} {r.status} {r.url}")
              if r.status >= 400 and "127.0.0.1:8765" in r.url else None)

    try:
        with sync_playwright() as p:
            b = _launch_browser(p)
            ctx = b.new_context(viewport={"width": 1440, "height": 900})
            pg = ctx.new_page()
            wire(pg, "ENG")
            pg.goto(BASE + "/", wait_until="networkidle", timeout=30000)
            pg.wait_for_timeout(700)
            pg.locator("input[type='text']").first.fill("review_v9")
            pg.locator("input[type='password']").first.fill("ReviewV9!2026")
            pg.get_by_role("button", name=re.compile("登录并验证授权")).first.click()
            pg.wait_for_timeout(2500)
            logged = "#/login" not in pg.url
            menu = pg.locator("nav a, .rail a, aside a").count()
            s.add("L4-01", L, "工程版加载 + 登录", logged,
                  "登录成功进入工作台", f"url={pg.url} 侧栏链接={menu}")
            pg.screenshot(path=str(SHOTS / "10_eng_home.png"))
            shots.append("10_eng_home.png")

            routes = ["", "avatars", "voices", "assets", "models", "history", "settings"]
            if s.pid:
                routes.append(f"project/{s.pid}/step/1")
            detail = []
            for r in routes:
                pg.goto(BASE + "/#/" + r, wait_until="networkidle", timeout=20000)
                pg.wait_for_timeout(450)
                body = pg.inner_text("body")
                ov = pg.evaluate("document.documentElement.scrollWidth-document.documentElement.clientWidth")
                detail.append(f"{r or 'home'}:{len(body)}B/ov{ov}")
                if len(body) < 30 or ov > 0:
                    errors.append(f"route {r or 'home'} body={len(body)} overflow={ov}")
            s.add("L4-02", L, "8 个 hash 路由逐页", not any("route " in e for e in errors),
                  "均渲染且无横向溢出", "; ".join(detail)[:260])

            pg.goto(BASE + "/#/settings", wait_until="networkidle", timeout=20000)
            pg.wait_for_timeout(600)
            btns = pg.locator(".seg button")
            n = btns.count()
            seen = []
            for i in range(n):
                btns.nth(i).click()
                pg.wait_for_timeout(160)
                seen.append(pg.evaluate("document.documentElement.dataset.theme"))
            s.add("L4-03", L, "6 主题切换", n == 6 and len(set(seen)) == 6,
                  "6 个按钮 / 6 个不同 data-theme", f"n={n} themes={seen}")
            pg.screenshot(path=str(SHOTS / "11_eng_settings.png"))
            shots.append("11_eng_settings.png")

            has_btn = pg.get_by_text("打开 4.0 经典界面").count() == 1
            opened = False
            if has_btn:
                try:
                    with ctx.expect_page(timeout=6000) as np:
                        pg.get_by_text("打开 4.0 经典界面").click()
                    newp = np.value
                    newp.wait_for_load_state("domcontentloaded", timeout=8000)
                    opened = "/classic/" in newp.url
                    newp.close()
                except Exception as e:
                    errors.append(f"L4-04 {type(e).__name__}: {e}")
            s.add("L4-04", L, "双 UI 切换入口", has_btn and opened,
                  "按钮存在且新标签打开 /classic/", f"btn={has_btn} opened={opened}")
            s.add("L4-05", L, "离线示例按钮（UI）", False, "点击跳 step 页",
                  "L2-03~05 已用 API 覆盖同一闭环，避免重复造数据", skip=True)

            # 经典皮肤
            cp = ctx.new_page()
            wire(cp, "CLASSIC")
            cp.goto(BASE + "/classic/", wait_until="networkidle", timeout=30000)
            cp.wait_for_timeout(900)
            title = cp.title()
            dtheme = cp.locator("html").get_attribute("data-theme")
            back = cp.locator("a[href='/']").count()
            s.add("L4-06", L, "经典皮肤加载", title == "口播智能体 4.0",
                  "标题正确", f"title={title} theme={dtheme}")
            cp.screenshot(path=str(SHOTS / "12_classic.png"))
            shots.append("12_classic.png")

            seg = cp.locator(".theme-seg button")
            vals = []
            way = "点击主题按钮"
            if seg.count() == 3:
                for i in range(3):
                    seg.nth(i).click()
                    cp.wait_for_timeout(180)
                    vals.append((cp.evaluate("document.documentElement.dataset.theme"),
                                 cp.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--bg').trim()")))
            else:
                way = "JS 调用全局 setTheme()（主题面板默认在配置弹层内未渲染）"
                try:
                    for t in ("deep", "light", "brand"):
                        cp.evaluate("(t) => window.setTheme(t)", t)
                        cp.wait_for_timeout(180)
                        vals.append((cp.evaluate("document.documentElement.dataset.theme"),
                                     cp.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--bg').trim()")))
                except Exception as e:
                    errors.append(f"L4-07 setTheme: {type(e).__name__}: {e}")
            ok = len(vals) == 3 and len({v[0] for v in vals}) == 3 and len({v[1] for v in vals}) >= 2
            s.add("L4-07", L, "经典 3 主题切换", ok, "3 主题 / --bg 实际变化",
                  f"{way} | {str(vals)[:200]}")
            s.add("L4-08", L, "经典回跳入口", back >= 1, "右下角链接指向 /",
                  f"a[href='/'] = {back}")

            # 移动端：双 UI 390 / 590，无横向溢出 + 卡片不重叠
            ov_detail = []
            for w in (390, 590):
                cp.set_viewport_size({"width": w, "height": 844})
                cp.wait_for_timeout(350)
                ov = cp.evaluate("document.documentElement.scrollWidth-document.documentElement.clientWidth")
                ov_detail.append(f"classic@{w}={ov}")
                cp.screenshot(path=str(SHOTS / f"13_classic_w{w}.png"))
                shots.append(f"13_classic_w{w}.png")
                pg.set_viewport_size({"width": w, "height": 844})
                pg.goto(BASE + "/#/settings", wait_until="networkidle", timeout=20000)
                pg.wait_for_timeout(350)
                ov2 = pg.evaluate("document.documentElement.scrollWidth-document.documentElement.clientWidth")
                ov_detail.append(f"eng-settings@{w}={ov2}")
                if s.pid:
                    pg.goto(BASE + f"/#/project/{s.pid}/step/1", wait_until="networkidle", timeout=20000)
                    pg.wait_for_timeout(450)
                    ov3 = pg.evaluate("document.documentElement.scrollWidth-document.documentElement.clientWidth")
                    overlaps = pg.evaluate("""() => {
                      const r=[...document.querySelectorAll('.card')].map(e=>e.getBoundingClientRect());
                      const o=[];for(let i=0;i<r.length;i++)for(let j=i+1;j<r.length;j++){
                        const x=Math.min(r[i].right,r[j].right)-Math.max(r[i].left,r[j].left);
                        const y=Math.min(r[i].bottom,r[j].bottom)-Math.max(r[i].top,r[j].top);
                        if(x>4&&y>4)o.push([i,j]);}return o;}""")
                    ov_detail.append(f"eng-step1@{w}={ov3} overlaps={len(overlaps)}")
                    if overlaps:
                        errors.append(f"step1@{w} cardOverlaps={overlaps}")
                pg.screenshot(path=str(SHOTS / f"14_eng_w{w}.png"))
                shots.append(f"14_eng_w{w}.png")
            s.add("L4-09", L, "移动端双 UI 无横向溢出",
                  all("=0" in x for x in ov_detail if "@" in x),
                  "390/590 全 0", "; ".join(ov_detail)[:260])
            s.add("L4-10", L, "Step1 卡片不重叠",
                  not any("cardOverlaps" in e for e in errors),
                  "矩形两两不相交",
                  next((x for x in ov_detail if "overlaps" in x), "未取到 step1"))

            s.add("L4-11", L, "资源错误汇总", not errors and not bad_resp,
                  "pageerror=0 / 同源 4xx=0",
                  f"pageerror={len(errors)} badResp={len(bad_resp)}",
                  (errors + bad_resp)[:6].__str__())
            b.close()
    except Exception as e:
        s.add("L4-00", L, "Playwright 执行", False, "正常完成",
              f"{type(e).__name__}: {e}")
    s.extra["shots"] = shots
    s.extra["ui_errors"] = errors
    s.extra["ui_bad_resp"] = bad_resp


# ---------------------------------------------------------------- L5
def md5_of(p: Path) -> str:
    h = hashlib.md5()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def ffprobe(args: list[str]) -> str:
    try:
        return subprocess.run(["ffprobe", "-v", "error"] + args,
                              capture_output=True, text=True, timeout=30).stdout.strip()
    except Exception as e:
        return f"ERR {e}"


def l5(s: Suite, with_render=False):
    L = "L5 真实链路"
    e = s.extra.get("engines") or {}
    eng_on = port_open(35005) and port_open(9880)
    s.add("L5-01", L, "35005 / 9880 在线（只读，可选）",
          eng_on, "均 HTTP 200（离线时 SKIP）",
          f"35005={port_open(35005)} 9880={port_open(9880)}",
          note="商业引擎为可选增强，零配置包不依赖；按红线不自动启动商业对象",
          pri="P1", skip=not eng_on)

    if SAMPLE_VIDEO.exists():
        size = SAMPLE_VIDEO.stat().st_size
        digest = md5_of(SAMPLE_VIDEO)
        info = ffprobe(["-select_streams", "v:0", "-show_entries",
                        "stream=codec_name,width,height", "-show_entries",
                        "format=duration", "-of", "default=noprint_wrappers=1",
                        str(SAMPLE_VIDEO)])
        ok = (size == EXPECT_SIZE and digest == EXPECT_MD5
              and "h264" in info and "1080" in info and "1920" in info)
        s.add("L5-02", L, "既有真实成片完整性",
              ok, "大小/MD5/h264/1080x1920/20.39s",
              f"size={size} md5={digest[:12]}.. probe={info.replace(chr(10), '|')}",
              "链路产物证据：wav -> 35005 数字人渲染 -> 成片", pri="P1")
    else:
        s.add("L5-02", L, "既有真实成片完整性", False, "文件存在",
              "证据物已随 2026-11-27 过程物归整移出 5.8，勿据此找回；画面可解码证据见 L5-04",
              note="既有成片非产品交付物；不找回、不重造，按归档事实改判 SKIP",
              pri="P1", skip=True)

    frame = ROOT / "工程底座/本次会话产物/real_talk_frame.png"
    s.add("L5-04", L, "成片画面可解码", frame.exists() and frame.stat().st_size > 10000,
          "抽帧 PNG 存在且非空", f"{frame.stat().st_size if frame.exists() else 0}B", pri="P1")

    s.add("L5-05", L, "引擎自检字段（可选）",
          bool(e.get("m40_online")) and bool(e.get("tts_engine"))
          and bool(e.get("avatar_engine")) and e.get("self_reachable") is True,
          "m40/tts/avatar 可用 + self_reachable",
          f"m40={e.get('m40_online')} tts={e.get('tts_engine')} "
          f"avatar={e.get('avatar_engine')} self={e.get('self_reachable')}",
          note="可选外部引擎离线时 SKIP；在线时字段必须齐全",
          pri="P1", skip=not eng_on)

    if not with_render:
        s.add("L5-03", L, "真实渲染出片", False, "产出新 mp4",
              "既有成片已覆盖链路证据；重跑会向商业引擎数据目录写入新 wav/成片",
              skip=True, pri="P1")
        return
    # 仅在用户显式 --with-render 时执行
    wavs = sorted((USER_DATA / "tts音频").glob("*.wav"))
    if not wavs:
        s.add("L5-03", L, "真实渲染出片", False, "产出新 mp4", "无可用 wav", pri="P1")
        return
    out = HERE / f"验收出片_{datetime.now():%H%M%S}.mp4"
    t0 = time.time()
    try:
        r = subprocess.run([sys.executable, str(ROOT / "工程底座/run_talk.py"),
                            "--audio", str(wavs[-1]), "--out", str(out),
                            "--timeout", "300", "--interval", "5"],
                           capture_output=True, text=True, timeout=330,
                           cwd=str(ROOT / "工程底座"))
        ok = r.returncode == 0 and out.exists() and out.stat().st_size > 100000
        s.add("L5-03", L, "真实渲染出片", ok, "产出新 mp4",
              f"rc={r.returncode} size={out.stat().st_size if out.exists() else 0} "
              f"耗时={int(time.time()-t0)}s {(r.stdout or '')[-160:]}",
              f"产物登记（不删除）: {out}", pri="P1")
    except Exception as ex:
        s.add("L5-03", L, "真实渲染出片", False, "产出新 mp4",
              f"{type(ex).__name__}: {ex}", pri="P1")


# ---------------------------------------------------------------- L6
def l6(s: Suite, do_build=True):
    L = "L6 工程门禁"
    py = sys.executable
    if do_build:
        try:
            r = subprocess.run(["npm", "run", "build"], cwd=str(AIV / "webapp"),
                               capture_output=True, text=True, timeout=240, shell=True)
            s.add("L6-01", L, "npm run build（vue-tsc）", r.returncode == 0,
                  "退出码 0", f"rc={r.returncode} {(r.stdout or '')[-160:]}", pri="P1")
        except Exception as e:
            s.add("L6-01", L, "npm run build（vue-tsc）", False, "退出码 0",
                  repr(e), pri="P1")
    else:
        s.add("L6-01", L, "npm run build（vue-tsc）", False, "退出码 0",
              "--no-build 已跳过", skip=True, pri="P1")

    try:
        r = subprocess.run([py, "scripts/brand_guard.py"], cwd=str(AIV),
                           capture_output=True, text=True, timeout=120)
        out = (r.stdout or "") + (r.stderr or "")
        s.add("L6-02", L, "brand_guard.py", "PASS" in out and r.returncode == 0,
              "输出 PASS", f"rc={r.returncode} {out[-180:]}", pri="P1")
    except Exception as e:
        s.add("L6-02", L, "brand_guard.py", False, "输出 PASS", repr(e), pri="P1")

    # 2026-11-27 物理归档：该备份已同盘 rename 进 _归档/改动前备份/（归档清单第 2 项）。
    # 验收按「原路径 → 归档路径」回落同步引用，不移动、不重建任何文件。
    bk = ROOT / "工程底座/底座收敛备份_20261126_1950"
    if not bk.is_dir():
        bk = ROOT / "工程底座/_归档/改动前备份/底座收敛备份_20261126_1950"
    need = ["main.py", "config.py", "clone_index.html", "clone_app.py"]
    have = [n for n in need if (bk / n).exists() and (bk / n).stat().st_size > 0]
    s.add("L6-03", L, "收敛备份完整", len(have) == 4, "4 个备份文件非空",
          f"已备份={have}", pri="P1")

    assets = [AIV / "app/legacy.py", ROOT / "工程底座/启动底座.bat",
              ROOT / "工程底座/README.md", HERE / "全站测试用例.md"]
    miss = [str(x) for x in assets if not x.exists()]
    readme = (ROOT / "工程底座/README.md").read_text(encoding="utf-8")
    s.add("L6-04", L, "工程资产与文档", not miss and "底座收敛" in readme,
          "4 个资产存在 + README 第八节", f"missing={miss}", pri="P1")

    try:
        r = subprocess.run([py, "scripts/release_gate.py", "--json"], cwd=str(AIV),
                           capture_output=True, text=True, timeout=180)
        out = (r.stdout or "")[:400]
        s.add("L6-05", L, "release_gate.py --json（参考）", r.returncode == 0,
              "执行成功并产出结论（不计入功能验收判定）",
              f"rc={r.returncode} {out[:200]}", info=True, pri="P2")
    except Exception as e:
        s.add("L6-05", L, "release_gate.py --json（参考）", False, "可执行",
              repr(e), info=True, pri="P2")

    s.add("L6-06", L, "无 8766 残留", not port_open(8766),
          "端口不可连", f"8766_open={port_open(8766)}", pri="P1")

    mem = ROOT / ".workbuddy/memory"
    ok = (mem / "2026-11-26.md").exists() and (mem / "MEMORY.md").exists()
    s.add("L6-07", L, "工作日志与项目笔记", ok, "两文件存在", f"ok={ok}", pri="P1")


# ---------------------------------------------------------------- report
def write_report(s: Suite, args):
    cnt = Counter(c.status for c in s.cases)
    p0 = [c for c in s.cases if c.priority == "P0"]
    p1 = [c for c in s.cases if c.priority == "P1"]
    fails = [c for c in s.cases if c.status == "FAIL"]
    p0_fail = [c for c in p0 if c.status == "FAIL"]
    warns = [c for c in s.cases if c.status == "WARN"]
    skips = [c for c in s.cases if c.status == "SKIP"]
    rate = round(cnt["PASS"] / max(1, cnt["PASS"] + cnt["FAIL"]) * 100, 1)
    verdict = ("✅ 验收通过（P0 全绿、无 FAIL）" if not fails and not p0_fail
               else "❌ 存在 FAIL，需修复后回归")
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    layers = {}
    for c in s.cases:
        d = layers.setdefault(c.layer, Counter())
        d[c.status] += 1

    lines = [
        f"# 爆款口播智能体 · 全站验收报告",
        "",
        f"> 生成时间：{ts} ｜ 被测：`http://127.0.0.1:8765`（单进程统一底座）",
        f"> 用例规范：`全站测试用例.md` ｜ 明细数据：`acceptance_result.json`",
        "",
        "## 一、验收结论",
        "",
        f"**{verdict}**",
        "",
        "| 指标 | 值 |",
        "|---|---|",
        f"| 用例总数 | {len(s.cases)} |",
        f"| PASS / FAIL / WARN / SKIP / INFO | {cnt['PASS']} / {cnt['FAIL']} / {cnt['WARN']} / {cnt['SKIP']} / {cnt['INFO']} |",
        f"| 有效通过率（PASS /(PASS+FAIL)） | {rate}% |",
        f"| P0 用例 / P0 FAIL | {len(p0)} / {len(p0_fail)} |",
        f"| P1 用例 / P1 FAIL | {len(p1)} / {sum(1 for c in p1 if c.status=='FAIL')} |",
        f"| 新增示例项目 ID（未删除） | `{s.pid}` |",
        f"| UI 截图 | {len(s.extra.get('shots', []))} 张（`screenshots/`） |",
        "",
        "### 分层汇总",
        "",
        "| 层 | PASS | FAIL | WARN | SKIP | INFO |",
        "|---|---|---|---|---|---|",
    ]
    for k in sorted(layers):
        d = layers[k]
        lines.append(f"| {k} | {d['PASS']} | {d['FAIL']} | {d['WARN']} | {d['SKIP']} | {d['INFO']} |")

    lines += ["", "## 二、FAIL 明细", ""]
    if fails:
        lines += ["| 编号 | 层 | 用例 | 预期 | 实际 |", "|---|---|---|---|---|"]
        for c in fails:
            lines.append(f"| {c.id} | {c.layer} | {c.name} | {c.expect} | {c.actual} |")
    else:
        lines.append("**无 FAIL**。")

    lines += ["", "## 三、WARN / 发现项", ""]
    if warns:
        for c in warns:
            lines.append(f"- **{c.id} {c.name}**：{c.actual}。{c.note}")
    else:
        lines.append("无。")
    lines += [
        "",
        "## 四、SKIP 明细（均附原因）", "",
        "| 编号 | 用例 | 原因 |", "|---|---|---|",
    ]
    for c in skips:
        lines.append(f"| {c.id} | {c.name} | {c.actual} {c.note} |")

    lines += ["", "## 五、关键证据", "",
              f"- `/api/health`：`{json.dumps(s.extra.get('health'), ensure_ascii=False)[:300]}`",
              f"- `/api/health/engines`：`{json.dumps(s.extra.get('engines'), ensure_ascii=False)[:300]}`",
              f"- UI pageerror = {len(s.extra.get('ui_errors', []))}，同源 4xx/5xx = {len(s.extra.get('ui_bad_resp', []))}",
              f"- 8-stage 离线闭环：见 L2-03~L2-05；真实成片完整性：见 L5-02",
              "", "## 六、截图", ""]
    for x in s.extra.get("shots", []):
        lines.append(f"- `screenshots/{x}`")

    lines += ["", "## 七、遗留风险与待确认", "",
              "1. [已修复] 经典皮肤主题名「深空蓝科技」→「深空蓝」，与工程版统一（用户 2026-11-27 确认）。",
              "2. 经典 4.0 写接口缺必填参数校验，误请求可改写项目数据（见下方事件记录），建议后续修复。",
              "3. 误触发产生的空项目 `AIAgent-clone\\user_data\\20261126_201423\\` 按红线未删除，待用户决定。",
              "4. [已修复] SPA catch-all 对未命中的 /api 前缀返回 404 JSON（见 L0-11 真实断言）。",
              "5. 每轮回归新增 1 个离线示例项目（含 8 条 job），按红线未删除；本轮 ID 见报告首页表格。",
              "6. 2 套布局外壳 / 43 处硬编码颜色 / 默认主题仍 paper / 误建目录未删 —— 沿用上轮待办。",
              "", "## 八、验收过程事件", "", INCIDENT]

    (HERE / "验收报告_20261126.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (HERE / "acceptance_result.json").write_text(
        json.dumps({"generated_at": ts, "verdict": verdict, "counts": dict(cnt),
                    "rate": rate, "p0_fail": [c.id for c in p0_fail],
                    "new_project_id": s.pid, "cases": [asdict(c) for c in s.cases]},
                   ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n" + "=" * 72)
    print(f"结论: {verdict}")
    print(f"总计 {len(s.cases)} 项 | PASS {cnt['PASS']} FAIL {cnt['FAIL']} "
          f"WARN {cnt['WARN']} SKIP {cnt['SKIP']} INFO {cnt['INFO']} | 通过率 {rate}%")
    print(f"报告: {HERE / '验收报告_20261126.md'}")
    print("=" * 72)


def main():
    ap = argparse.ArgumentParser(description="全站验收 runner")
    ap.add_argument("--no-ui", action="store_true")
    ap.add_argument("--no-build", action="store_true")
    ap.add_argument("--with-render", action="store_true")
    args = ap.parse_args()

    SHOTS.mkdir(exist_ok=True)
    s = Suite()
    print(f"被测: {BASE} | 开始 {datetime.now():%H:%M:%S}")
    for fn, name in ((l0, "L0"), (l1, "L1"), (l2, "L2"), (l3, "L3")):
        try:
            fn(s)
        except Exception as e:
            s.add(f"{name}-00", name, "分层执行异常", False, "正常完成",
                  f"{type(e).__name__}: {e}")
    try:
        l4(s, enabled=not args.no_ui)
    except Exception as e:
        s.add("L4-00", "L4 前端 UI", "分层执行异常", False, "正常完成", repr(e))
    try:
        l5(s, with_render=args.with_render)
    except Exception as e:
        s.add("L5-00", "L5 真实链路", "分层执行异常", False, "正常完成", repr(e))
    try:
        l6(s, do_build=not args.no_build)
    except Exception as e:
        s.add("L6-00", "L6 工程门禁", "分层执行异常", False, "正常完成", repr(e))
    write_report(s, args)
    return 0 if not [c for c in s.cases if c.status == "FAIL"] else 1


if __name__ == "__main__":
    sys.exit(main())
