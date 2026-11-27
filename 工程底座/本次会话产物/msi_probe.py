import olefile
import cabarchive

msi = r"C:\Users\43594\.workbuddy\tools\vlc-msi\vlc-3.0.24-win64.msi"
ole = olefile.OleFileIO(msi)
entries = ole.listdir()
print("OLE streams:", len(entries))
for e in entries[:40]:
    print("  ", e, ole.get_size("/".join(e)))

# 找 cabinet 流
cab_streams = [e for e in entries if e[0].startswith("!#")]
print("CAB streams:", cab_streams)

print("cabarchive attrs:", [x for x in dir(cabarchive) if not x.startswith("_")])
for cs in cab_streams:
    data = ole.openstream(cs).read()
    print("stream", cs, "bytes", len(data), "magic", data[:4])
    try:
        arc = cabarchive.CabArchive(data)
        items = list(arc.items()) if hasattr(arc, "items") else list(arc)
        print("  files:", len(items))
        for it in items[:5]:
            print("   sample:", it)
        for name, f in (arc.items() if hasattr(arc, "items") else []):
            if "zh_CN" in name:
                print("  FOUND", name, len(getattr(f, "buf", b"") or b""))
    except Exception as ex:
        print("  cab error", type(ex).__name__, ex)
ole.close()
