"""Idempotent append of ADR-0070 to DECISIONS/README.md."""
from pathlib import Path

p = Path(__file__).resolve().parent.parent / "docs/DECISIONS/README.md"
b = p.read_bytes()
if b"ADR-0070" in b:
    print("README already has ADR-0070, skip")
else:
    nl = b"\r\n" if b.count(b"\r\n") > b.count(b"\n") // 2 else b"\n"
    line = "- ADR-0070 移动端响应式适配（桌面零变化；375/390/768 三视口 42 页修后 issues=0；三门禁与 83 项全绿）"
    p.write_bytes(b.rstrip(b"\r\n") + nl + line.encode("utf-8") + nl)
    print("README appended")
