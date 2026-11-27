"""从解包后的 asar 提取：按页面分块的功能词条、API 路径、路由、配置项。"""
import os
import re
import json
import collections

ROOT = r"D:\AI\craft-anything\projects\ai-video-agent\_reference"
SRC = os.path.join(ROOT, "asar_extracted")

SKIP = ("legacy", "polyfills", "vconsole", "cssVars", "Pagination", "DataTable")
out = []
apis = collections.Counter()
routes = collections.Counter()
ipcs = collections.Counter()
keys = collections.Counter()

for base, _, names in os.walk(SRC):
    for n in names:
        if not n.endswith(".js"):
            continue
        fp = os.path.join(base, n)
        rel = os.path.relpath(fp, SRC).replace("\\", "/")
        if any(s in n for s in SKIP):
            continue
        text = open(fp, "r", encoding="utf-8", errors="ignore").read()
        terms = []
        seen = set()
        for m in re.findall(r"[\u4e00-\u9fff][\u4e00-\u9fff0-9A-Za-z·\-—_/（）()【】\[\]：:，,。.!！?？ ]{1,36}", text):
            t = m.strip()
            if t and t not in seen:
                seen.add(t)
                terms.append(t)
        for a in re.findall(r"[\"'`](/api/[A-Za-z0-9_/{}.?=&-]{2,80})[\"'`]", text):
            apis[a] += 1
        for r in re.findall(r"path\s*:\s*[\"'](/[A-Za-z0-9_/:.-]{1,60})[\"']", text):
            routes[r] += 1
        for c in re.findall(r"(?:invoke|send|on)\(\s*[\"']([a-zA-Z0-9_:\-]{3,60})[\"']", text):
            ipcs[c] += 1
        for k in re.findall(r"(?:localStorage|sessionStorage)\.(?:get|set)Item\(\s*[\"']([A-Za-z0-9_\-]{2,50})[\"']", text):
            keys[k] += 1
        out.append((rel, len(text), terms))

with open(os.path.join(ROOT, "features_by_chunk.txt"), "w", encoding="utf-8") as g:
    for rel, n, terms in sorted(out, key=lambda x: -x[1]):
        g.write(f"\n===== {rel}  ({n} chars, {len(terms)} terms) =====\n")
        for t in terms:
            g.write("  " + t + "\n")

with open(os.path.join(ROOT, "asar_apis_routes.txt"), "w", encoding="utf-8") as g:
    g.write("=== API ===\n")
    for k, v in apis.most_common():
        g.write(f"{v}\t{k}\n")
    g.write("\n=== ROUTES ===\n")
    for k, v in routes.most_common():
        g.write(f"{v}\t{k}\n")
    g.write("\n=== IPC ===\n")
    for k, v in ipcs.most_common():
        g.write(f"{v}\t{k}\n")
    g.write("\n=== STORAGE KEYS ===\n")
    for k, v in keys.most_common():
        g.write(f"{v}\t{k}\n")

print("chunks:", len(out))
print("apis:", len(apis), "routes:", len(routes), "ipc:", len(ipcs), "keys:", len(keys))
print("=== API ===")
for k, v in apis.most_common(80):
    print(f"  {v:>4} {k}")
print("=== ROUTES ===")
for k, v in routes.most_common(80):
    print(f"  {v:>4} {k}")
print("=== BIG CHUNKS ===")
for rel, n, terms in sorted(out, key=lambda x: -x[1])[:18]:
    print(f"  {n:>8} {len(terms):>4} terms  {rel}")
