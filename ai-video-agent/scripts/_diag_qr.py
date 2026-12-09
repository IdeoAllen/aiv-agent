# -*- coding: utf-8 -*-
import importlib.util

ROOT = r"C:\Users\43594\Desktop\5.产品\5.8爆款口播智能体\ai-video-agent"
spec = importlib.util.spec_from_file_location("q", ROOT + r"\scripts\_local_mobile_qr.py")
q = importlib.util.module_from_spec(spec)
spec.loader.exec_module(q)

size = 25
modules = [[None] * size for _ in range(size)]
func = [[False] * size for _ in range(size)]


def setfunc(x, y, dark):
    modules[y][x] = 1 if dark else 0
    func[y][x] = True


for cx, cy in ((3, 3), (size - 4, 3), (3, size - 4)):
    for dy in range(-4, 5):
        for dx in range(-4, 5):
            xx, yy = cx + dx, cy + dy
            if 0 <= xx < size and 0 <= yy < size:
                dist = max(abs(dx), abs(dy))
                setfunc(xx, yy, dist != 2 and dist != 4)
for i in range(size):
    setfunc(6, i, i % 2 == 0)
    setfunc(i, 6, i % 2 == 0)
for y in (18,):
    for x in (18,):
        for dy in range(-2, 3):
            for dx in range(-2, 3):
                setfunc(x + dx, y + dy, max(abs(dx), abs(dy)) != 1)


def get_bit(v, i):
    return (v >> i) & 1


d = (0b01 << 3) | 0
rem = d
for _ in range(10):
    rem = (rem << 1) ^ ((rem >> 9) * 0x537)
fmt = ((d << 10) | rem) ^ 0x5412
for i in range(0, 6):
    setfunc(8, i, get_bit(fmt, i))
setfunc(8, 7, get_bit(fmt, 6))
setfunc(8, 8, get_bit(fmt, 7))
setfunc(7, 8, get_bit(fmt, 8))
for i in range(9, 15):
    setfunc(14 - i, 8, get_bit(fmt, i))
for i in range(0, 8):
    setfunc(size - 1 - i, 8, get_bit(fmt, i))
for i in range(8, 15):
    setfunc(8, size - 15 + i, get_bit(fmt, i))
setfunc(8, size - 8, True)

nonfunc = [(y, x) for y in range(size) for x in range(size) if not func[y][x]]
print("nonfunc count:", len(nonfunc), "expected:", 44 * 8)
print("fmt bits:", bin(fmt))

seen = set()
for right0 in range(size - 1, 0, -2):
    right = right0 - 1 if right0 <= 6 else right0
    upward = ((right + 1) & 2) == 0
    for vert in range(size):
        y = (size - 1 - vert) if upward else vert
        for j in range(2):
            seen.add((y, right - j))
miss = [c for c in nonfunc if c not in seen]
print("nonfunc not visited:", miss)
allcells = [(y, x) for y in range(size) for x in range(size)]
print("cells never visited at all:", [c for c in allcells if c not in seen])
print("visited func (should be skipped):", sum(1 for c in seen if func[c[0]][c[1]]))
