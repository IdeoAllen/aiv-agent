"""Read-only evidence extractor for the 4.0 replica contract.

Scans unpacked asar js bundles (no server started, no writes to replica object),
pulls out every backend path literal and every u.project.<skill> call, then
prints a compact inventory so we can diff it against our own routers.
ASCII-only source on purpose (Chinese paths are passed in via argv).
"""
from __future__ import annotations

import collections
import re
import sys
from pathlib import Path

root = Path(sys.argv[1])
files = [p for p in root.rglob("*.js") if "legacy" not in p.name]

path_pat = re.compile(r"""["'](/[A-Za-z0-9_\-./{}$]+/)["']""")
proj_pat = re.compile(r"\bu\.project\.([A-Za-z_$][\w$]*)")
any_api_pat = re.compile(r"[\"'](/[A-Za-z0-9_\-./{}$]{2,}/)[\"']")

path_counts: collections.Counter = collections.Counter()
path_where: dict = collections.defaultdict(set)
skill_counts: collections.Counter = collections.Counter()
skill_where: dict = collections.defaultdict(set)

for p in files:
    try:
        s = p.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        continue
    for m in path_pat.finditer(s):
        u = m.group(1)
        path_counts[u] += 1
        path_where[u].add(p.name)
    for m in proj_pat.finditer(s):
        k = m.group(1)
        skill_counts[k] += 1
        skill_where[k].add(p.name)

PREFIX = {
    "text", "title", "config", "video", "audio", "cover", "algorithm",
    "user", "account", "login", "license", "file", "upload", "export",
    "template", "publish", "prompt", "material", "resource", "task", "job",
    "project", "model", "voice", "digital", "human", "clone", "train",
    "face", "image", "music", "bgm", "subtitle", "srt", "word", "copy",
    "writing", "hot", "douyin", "kuaishou", "api", "app", "system", "log",
    "auth", "order", "pay", "device", "client", "activate", "code",
    "algorithm", "meta", "bailian", "ali", "ark", "llm", "chat",
}

print("=== PART A: backend path literals (business prefixes) ===")
for u, c in sorted(path_counts.items(), key=lambda x: (-x[1], x[0])):
    first = u.strip("/").split("/")[0].lower()
    if first in PREFIX:
        w = ", ".join(sorted(path_where[u])[:2])
        print(f"{c:4d}  {u:52s} <- {w}")

print("\n=== PART B: all path literals (any prefix, top 120) ===")
for u, c in sorted(path_counts.items(), key=lambda x: (-x[1], x[0]))[:120]:
    print(f"{c:4d}  {u}")

print("\n=== PART C: u.project.<skill> calls ===")
for k, c in sorted(skill_counts.items(), key=lambda x: (-x[1], x[0])):
    w = ", ".join(sorted(skill_where[k])[:2])
    print(f"{c:4d}  {k:40s} <- {w}")

print("\n=== SUMMARY ===")
print(f"js files scanned      : {len(files)}")
print(f"distinct path literals: {len(path_counts)}")
print(f"distinct project skills: {len(skill_counts)}")
