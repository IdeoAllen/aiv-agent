import ctypes
import subprocess
import sys
import time
from ctypes import wintypes

u = ctypes.windll.user32
TARGET_PID = int(sys.argv[1])
SHOT = sys.argv[2]

EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
found = []


def cb(hwnd, lparam):
    pid = wintypes.DWORD()
    u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if pid.value == TARGET_PID and u.IsWindowVisible(hwnd):
        n = u.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(n + 1)
        u.GetWindowTextW(hwnd, buf, n + 1)
        if buf.value:
            found.append((hwnd, buf.value))
            return False
    return True


u.EnumWindows(EnumWindowsProc(cb), 0)
if not found:
    print("NO_WINDOW")
    raise SystemExit(1)

hwnd, title = found[0]
print("HWND", hwnd, "TITLE", title)

HWND_TOPMOST = -1
HWND_NOTOPMOST = -2
SWP_SHOWWINDOW = 0x0040

rect = wintypes.RECT()
u.GetWindowRect(hwnd, ctypes.byref(rect))

u.ShowWindow(hwnd, 9)              # SW_RESTORE
u.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 1150, 780, SWP_SHOWWINDOW)
u.BringWindowToTop(hwnd)
u.SetForegroundWindow(hwnd)
time.sleep(1.2)

ff = "C:/Users/43594/AppData/Local/Microsoft/WinGet/Packages/Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe/ffmpeg-8.1.2-full_build/bin/ffmpeg.exe"
r = subprocess.run([ff, "-y", "-v", "error", "-f", "gdigrab", "-framerate", "1",
                    "-i", "desktop", "-frames:v", "1", SHOT], capture_output=True, text=True,
                   stdin=subprocess.DEVNULL)
print("ffmpeg rc", r.returncode, r.stderr[-200:])

# 还原窗口位置与层级
u.SetWindowPos(hwnd, HWND_NOTOPMOST, rect.left, rect.top,
               rect.right - rect.left, rect.bottom - rect.top, SWP_SHOWWINDOW)
print("SHOT", SHOT)
