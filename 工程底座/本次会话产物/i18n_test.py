import os
import subprocess
import time

v = r"C:\Users\43594\.workbuddy\tools\vlc-portable\vlc-3.0.24\vlc.exe"
cdir = r"C:\Users\43594\WorkBuddy\spaces\2026_11_26_13-20-38"

tests = [
    {"LANG": "zh_CN"},
    {"LANG": "zh-CN"},
    {"LC_ALL": "zh_CN"},
    {"LC_ALL": "zh-CN"},
    {"LANG": "Chinese_China.936"},
    {"LC_ALL": "Chinese_China.936"},
]

for i, t in enumerate(tests):
    env = dict(os.environ)
    env.update(t)
    log = os.path.join(cdir, f"i18n_{i}.log")
    if os.path.exists(log):
        os.remove(log)
    p = subprocess.Popen(
        [v, "--file-logging", f"--logfile={log}", "--verbose", "2",
         "--no-qt-privacy-ask", "--no-qt-updates-notif"],
        env=env,
    )
    time.sleep(3.5)
    p.terminate()
    try:
        p.wait(timeout=5)
    except Exception:
        p.kill()
    time.sleep(0.4)
    txt = ""
    if os.path.exists(log):
        with open(log, encoding="utf-8", errors="ignore") as f:
            txt = f.read()
    line = [l.strip() for l in txt.splitlines() if "translation test" in l]
    print(t, "=>", line if line else "NO_LINE")
