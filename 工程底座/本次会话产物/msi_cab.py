import olefile
import cabarchive
import time

msi = r"C:\Users\43594\.workbuddy\tools\vlc-msi\vlc-3.0.24-win64.msi"
ole = olefile.OleFileIO(msi)
entries = ole.listdir()
best = max(entries, key=lambda e: ole.get_size("/".join(e)))
size = ole.get_size("/".join(best))
print("biggest stream size", size)
data = ole.openstream(best).read()
print("magic", data[:4])
t = time.time()
try:
    arc = cabarchive.CabArchive(data)
    print("parsed in", round(time.time() - t, 1), "s, type", type(arc).__name__)
    names = list(arc.keys()) if hasattr(arc, "keys") else [x for x in arc]
    print("total files", len(names))
    zh = [n for n in names if "zh_CN" in n or "zh-CN" in n]
    print("zh_CN files:", zh[:20])
    trans = [n for n in names if "translation" in n.lower()]
    print("translations files:", len(trans), trans[:10])
except Exception as ex:
    print("ERR", type(ex).__name__, ex)
finally:
    ole.close()
