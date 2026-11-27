import os
import subprocess
import time

subprocess.run(["taskkill", "/F", "/IM", "vlc.exe"], capture_output=True)
time.sleep(1.2)

cmd = r"C:\Users\43594\.workbuddy\tools\vlc-portable\vlc-3.0.24\VLC中文版.cmd"
os.startfile(cmd)          # 等价于用户双击
time.sleep(4)

out = subprocess.run(
    ["tasklist", "/FI", "IMAGENAME eq vlc.exe", "/FO", "CSV", "/NH"],
    capture_output=True, text=True, encoding="gbk", errors="ignore",
    stdin=subprocess.DEVNULL,
).stdout
print("tasklist:", out.strip()[:300])

pid = None
for line in out.splitlines():
    parts = [p.strip('"') for p in line.split('","')]
    if parts and parts[0].strip('"').lower() == "vlc.exe" and len(parts) > 1:
        pid = parts[1]
        break
print("PID:", pid)

if pid:
    r = subprocess.run(
        ["python", r"C:\Users\43594\WorkBuddy\spaces\2026_11_26_13-20-38\focus_shot.py",
         pid, r"C:\Users\43594\AppData\Local\Temp\vlc_zh_check6.png"],
        capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60,
    )
    print(r.stdout[-400:])
