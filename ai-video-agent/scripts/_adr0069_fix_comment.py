"""Remove a stale developer-machine absolute path from a docstring comment.

release_check.py scans bundled source text and flags any drive-letter path.
This is documentation only; no behaviour changes.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FILES = [
    ROOT / "ai-video-agent" / "app" / "routers" / "media.py",
    ROOT / "工程底座" / "发行包" / "爆款口播智能体" / "server" / "app" / "routers" / "media.py",
]
for p in FILES:
    b = p.read_bytes()
    lines = b.split(b"\n")
    hit = 0
    for i, line in enumerate(lines):
        if "上游参考实现".encode("utf-8") in line and b"C:" in line:
            lines[i] = line.replace(b"C:", b"", 1)
            hit += 1
    if hit != 1:
        raise SystemExit(f"[FAIL] {p}: expected 1 comment line, got {hit}")
    p.write_bytes(b"\n".join(lines))
    print("[OK]", p, "->", lines[3].decode("utf-8").strip())
