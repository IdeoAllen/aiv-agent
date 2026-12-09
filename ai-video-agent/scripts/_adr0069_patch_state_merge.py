"""ADR-0069: refresh builtin template definitions from code on every load.

state.json stores a snapshot of templates. Builtin (preset) templates are
code-owned facts and gained previewUrl / extra / distinct anim in this release;
setdefault() only fills missing KEYS, so old snapshots stay stale. Merge by id,
leave user-created custom templates untouched.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FILES = [
    ROOT / "ai-video-agent" / "app" / "routers" / "media.py",
    ROOT / "工程底座" / "发行包" / "爆款口播智能体" / "server" / "app" / "routers" / "media.py",
]

old = '''        if isinstance(st.get("config"), dict):
            for k, v in DEFAULT_STATE["config"].items():
                st["config"].setdefault(k, v)
        return st'''.encode("utf-8")

new = '''        if isinstance(st.get("config"), dict):
            for k, v in DEFAULT_STATE["config"].items():
                st["config"].setdefault(k, v)
        # ADR-0069: builtin templates are code-owned. Old state.json snapshots
        # lack previewUrl / extra / the new per-template anim, so refreshing
        # them by id is required; custom templates are left byte-for-byte.
        if isinstance(st.get("templates"), list):
            fresh = {str(t.get("id")): t for t in SYSTEM_TEMPLATES}
            st["templates"] = [
                json.loads(json.dumps(fresh[str(t.get("id"))], ensure_ascii=False))
                if isinstance(t, dict) and t.get("preset")
                and str(t.get("id")) in fresh else t
                for t in st["templates"]
            ]
        return st'''.encode("utf-8")

for p in FILES:
    b = p.read_bytes()
    if b.count(old) != 1:
        raise SystemExit(f"[FAIL] {p}: anchor count={b.count(old)}")
    p.write_bytes(b.replace(old, new, 1))
    print("[OK]", p)
