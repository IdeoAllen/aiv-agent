import os
import subprocess
import time

d = r"C:\Users\43594\.workbuddy\tools\vlc-portable\vlc-3.0.24"
log = r"C:\Users\43594\WorkBuddy\spaces\2026_11_26_13-20-38\launcher_check.log"
tmp = os.path.join(d, "_tmp_zh_check.cmd")

if os.path.exists(log):
    os.remove(log)

with open(tmp, "w", encoding="ascii") as f:
    f.write("@echo off\n")
    f.write('set "LC_ALL=zh_CN"\n')
    f.write('start "" "' + os.path.join(d, "vlc.exe") + '" --file-logging --logfile="' + log +
            '" --verbose 2 --no-qt-privacy-ask --no-qt-updates-notif\n')

subprocess.run(["taskkill", "/F", "/IM", "vlc.exe"], capture_output=True)
time.sleep(1.2)
os.startfile(tmp)
time.sleep(5)

txt = ""
if os.path.exists(log):
    with open(log, encoding="utf-8", errors="ignore") as f:
        txt = f.read()
hits = [l.strip() for l in txt.splitlines() if "translation test" in l]
print("LAUNCHER_ENV_CHECK:", hits)

subprocess.run(["taskkill", "/F", "/IM", "vlc.exe"], capture_output=True)
time.sleep(0.5)
try:
    os.remove(tmp)
    print("tmp cmd removed")
except Exception as e:
    print("cleanup warn", e)
