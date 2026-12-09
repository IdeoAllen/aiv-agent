# -*- coding: utf-8 -*-
"""诊断「第一遍音色不对 / 第二遍生成失败」：只读，不改数据。"""
import sqlite3, json, os, sys
from pathlib import Path

ROOT = Path(r"C:\Users\43594\Desktop\5.产品\5.8爆款口播智能体")
DBS = [
    ROOT / r"工程底座\发行包\爆款口播智能体\data\app.db",
    ROOT / r"工程底座\发行包\爆款口播智能体\server\data\app.db",
    ROOT / r"ai-video-agent\data\app.db",
]

def brief(v, n=600):
    s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
    return s[:n]

for db in DBS:
    print("=" * 100)
    print("DB:", db, "exists=", db.exists(), "size=", db.stat().st_size if db.exists() else 0)
    if not db.exists():
        continue
    try:
        con = sqlite3.connect(str(db))
        con.row_factory = sqlite3.Row
        cols = [r[1] for r in con.execute("PRAGMA table_info(jobs)")]
        print("jobs cols:", cols)
        # 最近 30 条 tts / 全部 failed
        rows = con.execute(
            "SELECT * FROM jobs WHERE stage='tts' OR state IN ('failed','error') "
            "ORDER BY rowid DESC LIMIT 40"
        ).fetchall()
        print("tts-or-failed rows:", len(rows))
        for r in rows:
            d = dict(r)
            print("-" * 90)
            print("id=%s stage=%s state=%s proj=%s created=%s" % (
                str(d.get("id"))[:8], d.get("stage"), d.get("state"),
                str(d.get("project_id"))[:8], d.get("created_at")))
            if d.get("error_message"):
                print("  ERROR:", brief(d["error_message"], 300))
            rj = d.get("result_json")
            if rj:
                try:
                    obj = json.loads(rj)
                    meta = obj.get("metadata", obj)
                    pay = obj.get("payload", {})
                    print("  result keys:", list(obj.keys()))
                    print("  metadata:", brief(meta, 900))
                    print("  payload:", brief(pay, 500))
                    print("  files:", brief(obj.get("files", {}), 300))
                except Exception as e:
                    print("  result raw:", brief(rj, 500), "parse err", e)
        con.close()
    except Exception as e:
        print("DB ERROR:", e)
