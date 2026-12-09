# -*- coding: utf-8 -*-
"""精查 7ff7c679 项目最近 3 次 tts 的完整字段。只读。"""
import sqlite3, json
from pathlib import Path

DB = Path(r"C:\Users\43594\Desktop\5.产品\5.8爆款口播智能体\工程底座\发行包\爆款口播智能体\data\app.db")
con = sqlite3.connect(str(DB)); con.row_factory = sqlite3.Row
rows = con.execute(
    "SELECT * FROM jobs WHERE project_id LIKE '7ff7c679%' ORDER BY created_at ASC"
).fetchall()
print("project 7ff7c679 jobs:", len(rows))
for r in rows:
    d = dict(r)
    print("=" * 100)
    for k in ("id", "stage", "state", "created_at", "started_at", "finished_at",
              "elapsed_ms", "percent", "attempt", "mode", "cache_hit",
              "input_hash", "error_code", "error_message", "profile_source", "provider"):
        print("  %-18s %s" % (k, str(d.get(k))[:200]))
    rj = d.get("result_json")
    if rj:
        try:
            o = json.loads(rj)
            print("  -- payload --")
            print(json.dumps(o.get("payload", {}), ensure_ascii=False, indent=2)[:3000])
            print("  -- metadata --")
            print(json.dumps(o.get("metadata", {}), ensure_ascii=False, indent=2)[:1200])
            print("  -- files --")
            print(json.dumps(o.get("files", {}), ensure_ascii=False, indent=2)[:800])
        except Exception as e:
            print("  parse err", e, str(rj)[:400])
con.close()

# 实际 wav 文件状态
wav = Path(r"C:\Users\43594\Desktop\5.产品\5.8爆款口播智能体\工程底座\发行包\爆款口播智能体\data\artifacts\7ff7c679-1912-4549-a09b-cfbd4808111e\tts\tts.wav")
print("=" * 100)
print("wav exists:", wav.exists())
if wav.exists():
    import datetime
    st = wav.stat()
    print("size:", st.st_size, "mtime:", datetime.datetime.fromtimestamp(st.st_mtime))
