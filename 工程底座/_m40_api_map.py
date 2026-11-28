"""Extract 4.0 API skill-name -> path mapping from the packed index bundle.

Read-only. For each API-ish path literal, print a short context window so we
can see the enclosing method name (the "skill" name) and HTTP verb.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

p = Path(sys.argv[1])
s = p.read_text(encoding="utf-8", errors="ignore")

API_PREFIXES = (
    "/algorithm/", "/audio/", "/chat/", "/config", "/cover", "/project/",
    "/srt/", "/text/", "/title", "/video/", "/file/", "/files/",
    "/activation/", "/version/", "/bind/", "/check/",
)

pat = re.compile(r"""["'](/[A-Za-z0-9_\-./{}$]+/)["']""")
seen = set()
for m in pat.finditer(s):
    u = m.group(1)
    if not u.startswith(API_PREFIXES) or u in seen:
        continue
    seen.add(u)
    a = max(0, m.start() - 220)
    b = min(len(s), m.end() + 120)
    ctx = s[a:b].replace("\n", " ")
    print(f"--- {u}")
    print(ctx)
    print()
print(f"TOTAL distinct api-ish paths in bundle: {len(seen)}")
