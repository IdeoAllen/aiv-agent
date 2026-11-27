import ctypes
import time
from ctypes import wintypes

u = ctypes.windll.user32
KEY = "永久免费"
EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def find():
    out = []

    def cb(hwnd, _):
        if u.IsWindowVisible(hwnd):
            n = u.GetWindowTextLengthW(hwnd)
            if n:
                b = ctypes.create_unicode_buffer(n + 1)
                u.GetWindowTextW(hwnd, b, n + 1)
                if KEY in b.value:
                    r = wintypes.RECT()
                    u.GetWindowRect(hwnd, ctypes.byref(r))
                    out.append((hwnd, b.value, [r.left, r.top, r.right, r.bottom]))
        return True

    u.EnumWindows(EnumWindowsProc(cb), 0)
    return out[0] if out else None


def wh(r):
    return r[2] - r[0], r[3] - r[1]


def click(dx, dy=20):
    b = find()
    if not b:
        return None
    h, _, r = b
    x, y = r[2] - dx, r[1] + dy
    u.SetForegroundWindow(h)
    time.sleep(0.25)
    u.SetCursorPos(x, y)
    u.mouse_event(0x0002, 0, 0, 0, 0)
    u.mouse_event(0x0004, 0, 0, 0, 0)
    time.sleep(1.0)
    a = find()
    return (x, y, a[2] if a else None)


b0 = find()
if not b0:
    print("NO_WINDOW")
    raise SystemExit(1)
w0, h0 = wh(b0[2])
print("INITIAL", b0[2], "size", w0, h0)

r1 = click(58)   # 最大化
print("AFTER_MAX", r1[2], "size", wh(r1[2]) if r1[2] else None)
r2 = click(58)   # 还原
print("AFTER_RESTORE", r2[2], "size", wh(r2[2]) if r2[2] else None)
r3 = click(82)   # 迷你
print("AFTER_MINI", r3[2], "size", wh(r3[2]) if r3[2] else None)
r4 = click(82)   # 还原
print("AFTER_MINI_RESTORE", r4[2], "size", wh(r4[2]) if r4[2] else None)
r5 = click(34)   # 关闭
print("AFTER_CLOSE", r5[2])

checks = {
    "MAXIMIZE": bool(r1[2] and wh(r1[2])[0] > w0 + 100),
    "RESTORE": bool(r2[2] and abs(wh(r2[2])[0] - w0) < 30),
    "MINI": bool(r3[2] and wh(r3[2])[0] < w0 - 300),
    "MINI_RESTORE": bool(r4[2] and abs(wh(r4[2])[0] - w0) < 30),
    "CLOSE": r5[2] is None,
}
print("CHECKS", checks)
print("PASS", sum(checks.values()), "/", len(checks))
