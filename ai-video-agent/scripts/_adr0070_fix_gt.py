"""Fix the doubled '>' introduced by the first patch pass (ASCII-only)."""
from pathlib import Path

p = Path(__file__).resolve().parent.parent / "webapp/src/pages/HistoryPage.vue"
b = p.read_bytes()
old = b'">>'
print("doubled count =", b.count(old))
assert b.count(old) == 5, "unexpected count, refuse to write"
p.write_bytes(b.replace(old, b'">'))
print("fixed ->", p)
