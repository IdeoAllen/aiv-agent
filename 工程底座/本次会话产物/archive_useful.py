# -*- coding: utf-8 -*-
"""第二批：把会话空间里有用产物统一归档进 5.8 工作目录。源只读、不删、不改名。"""
import os, sys, shutil, subprocess, hashlib, datetime

ROOT = r"C:\Users\43594\Desktop\5.产品\5.8爆款口播智能体"
SPACE = r"C:\Users\43594\WorkBuddy\spaces\2026_11_26_13-20-38"
SESS = r"C:\Users\43594\WorkBuddy\2026-11-24-15-14-50"
BASE = os.path.join(ROOT, "工程底座")

# (源, 目标, 说明, 抽样校验相对路径)
DIRS = [
    (os.path.join(SESS, "5.8-媒体样片"), os.path.join(ROOT, "媒体样片快照"),
     "媒体样片快照（玩家/封面/分层架构图/VLC cmd）", ["README.md", "复刻系统分层架构.html", "爆款素材播放器.html"]),
    (os.path.join(SPACE, "electron-app"), os.path.join(ROOT, "素材播放器工程"),
     "爆款素材播放器工程（Electron 源码 + 成品 + node_modules）", ["main.js", "index.html", "package.json", "preload.js"]),
    (os.path.join(SPACE, "asar_dump"), os.path.join(BASE, "asar_dump"),
     "app.asar 解包前端 JS（381 文件）", ["dist/assets/index-D6FiXhm3.js"]),
    (os.path.join(SPACE, "downloads"), os.path.join(BASE, "会话素材", "downloads"),
     "会话下载素材", None),
    (os.path.join(SPACE, "downloads2"), os.path.join(BASE, "会话素材", "downloads2"),
     "会话下载素材 2", None),
    (os.path.join(SPACE, "skill_test"), os.path.join(BASE, "会话素材", "skill_test"),
     "技能测试产物", None),
]
EXCLUDE_DIRS = ["edge_yuanbao_profile"]  # 浏览器临时 profile / 缓存，不搬
OVERVIEW = os.path.join(ROOT, "5.8工作目录总览.md")


def stat(p):
    n = s = 0
    for dp, _, fs in os.walk(p):
        for f in fs:
            try:
                s += os.path.getsize(os.path.join(dp, f)); n += 1
            except OSError:
                pass
    return n, s


def md5(p):
    h = hashlib.md5()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def robocopy(src, dst):
    cmd = ["robocopy", src, dst, "/E", "/COPY:DAT", "/DCOPY:DAT",
           "/R:1", "/W:1", "/MT:16", "/NFL", "/NDL", "/NJH", "/NJS", "/NP"]
    r = subprocess.run(cmd, capture_output=True, text=True, errors="ignore")
    return r.returncode < 8, r.returncode


results = []
print("=== 第二批归档开始 ===", flush=True)

for src, dst, label, samples in DIRS:
    if not os.path.isdir(src):
        print("SKIP 源不存在:", src, flush=True)
        continue
    t0 = datetime.datetime.now()
    ok, rc = robocopy(src, dst)
    sn, ss = stat(src)
    dn, ds = stat(dst)
    checks = []
    for rel in (samples or []):
        a, b = os.path.join(src, rel), os.path.join(dst, rel)
        checks.append((rel, os.path.isfile(a) and os.path.isfile(b) and md5(a) == md5(b)))
    el = (datetime.datetime.now() - t0).total_seconds()
    results.append(dict(label=label, src=src, dst=dst, sn=sn, ss=ss, dn=dn, ds=ds,
                        checks=checks, ok=ok and sn == dn and ss == ds and all(c[1] for c in checks)))
    print(f"{label}: rc={rc} {sn}/{ss:,}B -> {dn}/{ds:,}B  match={sn==dn and ss==ds}  "
          f"md5={[c[1] for c in checks]}  {el:.1f}s", flush=True)

# 顶层散落文件 -> 工程底座\本次会话产物\（同名且 MD5 相同则跳过，不覆盖）
loose_dst = os.path.join(BASE, "本次会话产物")
os.makedirs(loose_dst, exist_ok=True)
copied = skipped = 0
for f in sorted(os.listdir(SPACE)):
    p = os.path.join(SPACE, f)
    if not os.path.isfile(p):
        continue
    d = os.path.join(loose_dst, f)
    if os.path.isfile(d) and md5(p) == md5(d):
        skipped += 1
        continue
    shutil.copy2(p, d)
    copied += 1
print(f"顶层散文件: 新复制 {copied} / 已存在且一致跳过 {skipped} -> {loose_dst}", flush=True)

# 历史会话日志
log_src = os.path.join(SESS, ".workbuddy", "memory")
log_dst = os.path.join(BASE, "历史会话日志")
os.makedirs(log_dst, exist_ok=True)
log_n = 0
for f in sorted(os.listdir(log_src)):
    if f.endswith(".md"):
        shutil.copy2(os.path.join(log_src, f), os.path.join(log_dst, f))
        log_n += 1
print(f"历史会话日志: {log_n} 个 md -> {log_dst}", flush=True)

# 顶层目录树（只读，供文档）
tree = []
for name in sorted(os.listdir(ROOT)):
    p = os.path.join(ROOT, name)
    if os.path.isdir(p) and not name.startswith(".workbuddy"):
        n, s = stat(p)
        tree.append(f"- `{name}/` — {n} 文件 / {s/1048576:.1f} MB")
    elif os.path.isfile(p):
        tree.append(f"- `{name}` — {os.path.getsize(p)/1048576:.1f} MB")

# 写总览
lines = [
    "# 5.8 爆款口播智能体 · 工作目录总览",
    "",
    "> 更新：2026-11-26 18:37。全部为**复制**，源目录（WorkBuddy 会话区 / D 盘）一字未动、未删、未改名。",
    "> 目的：项目代码、文档、素材、会话产物统一收进 `5.8爆款口播智能体\\`，不再散落在平台自动分配的 spaces 临时区。",
    "",
    "## 一、已归档内容",
    "",
    "### 批次 1 · 项目本体（18:36 完成，详见 `项目文件复制清单_20261126.md`）",
    "",
    "| 项目 | 目标 | 规模 | 启动 |",
    "|---|---|---|---|",
    "| 口播智能体 4.0（本地版） | `AIAgent-clone/` | 4475 文件 / 863.7 MB | `启动.bat` → http://127.0.0.1:8765（需 Ollama + hermes venv Py3.11） |",
    "| AI Video Agent 正式工程 | `ai-video-agent/` | 6382 文件 / 1498.8 MB | `scripts\\dev.bat` → uvicorn `app.main:app` @ 127.0.0.1:8765 |",
    "",
    "### 批次 2 · 会话空间有用产物（本次）",
    "",
    "| 内容 | 来源 | 目标 | 校验 |",
    "|---|---|---|---|",
]
for r in results:
    lines.append(f"| {r['label']} | `{r['src']}` | `{r['dst'].replace(ROOT + chr(92), '')}` | "
                 f"{'✅' if r['ok'] else '⚠️'} {r['sn']}→{r['dn']} 文件 / {r['ss']:,}→{r['ds']:,} B |")
lines += [
    f"| 会话顶层脚本/清单/截图 | `spaces\\...\\*.py/.js/.log/.png/.txt` | `工程底座\\本次会话产物\\` | 新复制 {copied} / 跳过同名同 MD5 {skipped} |",
    f"| 历史会话日志 | `2026-11-24-15-14-50\\.workbuddy\\memory\\*.md` | `工程底座\\历史会话日志\\` | {log_n} 个 |",
    "",
    "## 二、当前 5.8 顶层",
    "",
] + tree + [
    "",
    "## 三、明确排除（未搬）",
    "",
    "- `spaces\\...\\edge_yuanbao_profile\\`（48MB）：浏览器临时 profile / 缓存，可重新生成，且可能含登录态。",
    "- 商业软件安装目录 `C:\\qiboshi\\4.0\\MetaHuman-V2\\`：复刻对象，非自有资产，全程未动。",
    "- 模型权重 / exe / py312 环境等大件：仍在 `工程底座\\源目录资产清单.md` 登记，需要时逐项确认再搬。",
    "",
    "## 四、重复与待确认",
    "",
    "- `媒体样片快照\\` 与 `素材播放器工程\\` 同 5.9 及桌面源存在**重复副本**（播放器原件 17:21 已剪切到 5.9）。此处仅作统一归档快照，不删除、不覆盖 5.9。",
    "- `爆款口播智能体项目\\`（18:26 误建，README.md + server.py）：用户未授权删除，**保留待确认**。",
    "- 两个项目默认端口同为 **8765**，同时启动会冲突；需错开或修改其一端口。",
    "",
    "## 五、索引",
    "",
    "- `工程底座\\README.md` — 项目地图 / 四块地盘 / 源码结论 / 调度脚本用法",
    "- `工程底座\\本地API速查.md` — 127.0.0.1:35005 已验证接口与参数坑位",
    "- `工程底座\\源目录资产清单.md` — 商业软件目录分层盘点",
    "- `工程底座\\run_talk.py` — wav → 数字人成片调度脚本",
    "- `项目文件复制清单_20261126.md` — 批次 1 复制与 MD5 校验明细",
    "- `.workbuddy\\memory\\2026-11-26.md` — 本日完整工作日志",
    "",
]
with open(OVERVIEW, "w", encoding="utf-8") as f:
    f.write("\n".join(lines))
print("总览已写:", OVERVIEW, flush=True)
print("DONE", flush=True)
