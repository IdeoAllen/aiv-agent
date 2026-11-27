import ctypes
import sys
import time
from ctypes import wintypes

u = ctypes.windll.user32
KEY = sys.argv[1]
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
                    out.append((hwnd, b.value, r))
        return True

    u.EnumWindows(EnumWindowsProc(cb), 0)
    return out[0] if out else None


before = find()
if not before:
    print("NO_WINDOW")
    sys.exit(1)
h, title, r = before
print("BEFORE", title, [r.left, r.top, r.right, r.bottom])

u.SetForegroundWindow(h)
time.sleep(0.4)
x, y = r.right - 34, r.top + 20
u.SetCursorPos(x, y)
u.mouse_event(0x0002, 0, 0, 0, 0)
u.mouse_event(0x0004, 0, 0, 0, 0)
print("CLICK_CLOSE_AT", x, y)
time.sleep(1.8)

after = find()
if after is None:
    print("AFTER CLOSED -> close button IPC OK")
else:
    h2, t2, r2 = after
    print("AFTER STILL_OPEN", [r2.left, r2.top, r2.right, r2.bottom])
