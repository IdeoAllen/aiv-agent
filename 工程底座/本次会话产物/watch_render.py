import json, time, os, urllib.request, datetime

PROGRESS = "http://127.0.0.1:35005/video/meta_human_video/progress/"
VIDEO_DIR = r"C:\Users\43594\Desktop\爆款口播视频智能体数据\数字人视频"

def get_progress():
    with urllib.request.urlopen(PROGRESS, timeout=10) as r:
        return json.loads(r.read().decode("utf-8", "ignore"))

start = time.time()
last = None
while time.time() - start < 600:
    try:
        res = get_progress()
    except Exception as e:
        print(datetime.datetime.now().strftime("%H:%M:%S"), "poll error", e, flush=True)
        time.sleep(10)
        continue
    d = res.get("data") or {}
    st, pct = d.get("status"), d.get("data")
    line = "%s status=%s progress=%s" % (datetime.datetime.now().strftime("%H:%M:%S"), st, pct)
    if line != last:
        print(line, flush=True)
        last = line
    if st == "done":
        print("DONE urlData=", d.get("urlData"), flush=True)
        break
    if st == "error":
        print("ERROR", res, flush=True)
        break
    time.sleep(10)

files = []
for n in os.listdir(VIDEO_DIR):
    p = os.path.join(VIDEO_DIR, n)
    if n.endswith(".mp4"):
        files.append((os.path.getmtime(p), n, os.path.getsize(p)))
files.sort(reverse=True)
print("NEWEST_MP4=", files[0] if files else None, flush=True)
