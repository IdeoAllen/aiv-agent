# -*- coding: utf-8 -*-
"""把两处项目源文件全量复制到 5.8 根下，源只读、不删、不改名。"""
import os, sys, shutil, subprocess, hashlib, datetime

ROOT = r"C:\Users\43594\Desktop\5.产品\5.8爆款口播智能体"
PAIRS = [
    (r"C:\Users\43594\WorkBuddy\2026-11-24-17-40-07\AIAgent-clone",
     os.path.join(ROOT, "AIAgent-clone"),
     "口播智能体 4.0（本地版）· WorkBuddy 会话区",
     ["app.py", "static/index.html", "启动.bat", "config.json", "README.md"]),
    (r"D:\AI\craft-anything\projects\ai-video-agent",
     os.path.join(ROOT, "ai-video-agent"),
     "AI Video Agent 正式工程 · D 盘",
     ["app/main.py", "scripts/dev.bat", "adapters/contracts/capabilities.json",
      "webapp/package.json", "scripts/release_gate.py"]),
]
MANIFEST = os.path.join(ROOT, "项目文件复制清单_20261126.md")


def stat(p):
    n = 0
    s = 0
    for dp, _, fs in os.walk(p):
        for f in fs:
            fp = os.path.join(dp, f)
            try:
                s += os.path.getsize(fp)
                n += 1
            except OSError:
                pass
    return n, s


def md5(p):
    h = hashlib.md5()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


results = []
print("=== 预检 ===", flush=True)
need = 0
for src, dst, label, samples in PAIRS:
    if not os.path.isdir(src):
        sys.exit("SOURCE_MISSING: " + src)
    n, s = stat(src)
    need += s
    print(f"{label}\n  src  = {src}\n  dst  = {dst}\n  files= {n}  bytes= {s} ({s/2**30:.2f} GiB)\n  dst_exists={os.path.exists(dst)}", flush=True)
free = shutil.disk_usage(ROOT).free
print(f"目标盘剩余 {free/2**30:.2f} GiB / 需 {need/2**30:.2f} GiB", flush=True)
if free < need * 1.05:
    sys.exit("SPACE_NOT_ENOUGH")

for src, dst, label, samples in PAIRS:
    print(f"\n>>> 复制 {label}", flush=True)
    t0 = time0 = datetime.datetime.now()
    cmd = ["robocopy", src, dst, "/E", "/COPY:DAT", "/DCOPY:DAT",
           "/R:1", "/W:1", "/MT:16", "/NFL", "/NDL", "/NJH", "/NJS", "/NP"]
    r = subprocess.run(cmd, capture_output=True, text=True, errors="ignore")
    rc = r.returncode
    print(f"robocopy rc={rc} ({'OK' if rc < 8 else 'FAILED'})", flush=True)
    if rc >= 8:
        print((r.stdout or "")[-1500:], (r.stderr or "")[-800:], flush=True)
        sys.exit("COPY_FAILED: " + src)
    sn, ss = stat(src)
    dn, ds = stat(dst)
    checks = []
    for rel in samples:
        a, b = os.path.join(src, rel), os.path.join(dst, rel)
        ok = os.path.isfile(a) and os.path.isfile(b) and md5(a) == md5(b)
        checks.append((rel, ok))
    elapsed = (datetime.datetime.now() - time0).total_seconds()
    results.append(dict(label=label, src=src, dst=dst, sn=sn, ss=ss, dn=dn, ds=ds,
                        rc=rc, checks=checks, elapsed=elapsed))
    print(f"源 {sn} 文件/{ss} B  →  目标 {dn} 文件/{ds} B  match={sn==dn and ss==ds}", flush=True)
    for rel, ok in checks:
        print(f"  MD5 {rel}: {'OK' if ok else 'MISMATCH'}", flush=True)
    print(f"耗时 {elapsed:.1f}s", flush=True)

# 写清单
lines = [
    "# 项目文件复制清单 · 2026-11-26",
    "",
    "> 复制（非移动/非剪切）：源目录全部保留、未删、未改名、未修改。",
    "> 目标：桌面 `5.8爆款口播智能体\\` 根下，与源同名，方便直接启动。",
    "",
    "| # | 项目 | 源 | 目标 | 文件数 | 大小 | 校验 |",
    "|---|---|---|---|---|---|---|",
]
for i, r in enumerate(results, 1):
    ok = r["sn"] == r["dn"] and r["ss"] == r["ds"] and all(c[1] for c in r["checks"])
    lines.append(f"| {i} | {r['label']} | `{r['src']}` | `{r['dst']}` | "
                 f"{r['sn']} → {r['dn']} | {r['ss']:,} B → {r['ds']:,} B | "
                 f"{'✅ 通过' if ok else '⚠️ 不一致'} |")
lines += ["", "## 抽样 MD5 校验", ""]
for r in results:
    lines.append(f"### {r['label']}")
    for rel, ok in r["checks"]:
        lines.append(f"- `{rel}` — {'一致' if ok else '**不一致**'}")
    lines.append("")
lines += [
    "## 未复制（非项目本体 / 重复副本）",
    "",
    "- `WorkBuddy\\2026-11-24-15-14-50\\5.8-媒体样片\\` — 桌面 5.8 媒体样片静态快照（9 文件 + README），非项目代码。",
    "- `WorkBuddy\\spaces\\2026_11_26_13-20-38\\electron-app\\` — 5.9 爆款素材播放器，原件已于 17:21 迁至 5.9，再复制会造成重复副本。",
    "",
    "## 启动方式",
    "",
    "- `AIAgent-clone\\启动.bat` → http://127.0.0.1:8765（需先开 Ollama；用 hermes venv Python 3.11）",
    "- `ai-video-agent\\scripts\\dev.bat` → uvicorn `app.main:app` @ 127.0.0.1:8765",
    "",
    "## 备注",
    "",
    "- `5.8\\爆款口播智能体项目\\` 为 18:26 误建目录（README.md + server.py），用户未授权删除，保留。",
    "- 两个项目默认端口同为 8765，同时启动会冲突，需错开或改端口。",
    "",
]
with open(MANIFEST, "w", encoding="utf-8") as f:
    f.write("\n".join(lines))
print("\n=== 清单已写 ===", MANIFEST, flush=True)
print("DONE", flush=True)
