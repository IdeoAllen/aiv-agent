import ctypes
from ctypes import wintypes

u = ctypes.windll.user32
EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
out = []


def cb(hwnd, _):
    if u.IsWindowVisible(hwnd):
        n = u.GetWindowTextLengthW(hwnd)
        if n:
            b = ctypes.create_unicode_buffer(n + 1)
            u.GetWindowTextW(hwnd, b, n + 1)
            if "永久免费" in b.value:
                r = wintypes.RECT()
                u.GetWindowRect(hwnd, ctypes.byref(r))
                out.append((b.value, [r.left, r.top, r.right, r.bottom]))
    return True


u.EnumWindows(EnumWindowsProc(cb), 0)
if not out:
    print("RECT NO_WINDOW")
else:
    t, r = out[0]
    print("RECT", r, "size", r[2] - r[0], r[3] - r[1])
