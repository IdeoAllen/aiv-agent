"""发布包素材净化（ADR-0019 · 素材授权闭环第 1 步）。

把「37 项 unverified 不随包」从文档承诺变成**真实打包动作 + 可验证审计**：
按 app/static_media/manifest.json 的 license 白名单，只把
self-owned / free-commercial 复制到一个独立的待打包目录。

**源文件零改动**：不删除、不移动、不重命名 app/static_media/ 内任何文件；
被排除的 37 项只是不进入发布目录，本机开发仍可正常使用整个素材库。

用法：
  python scripts/build_release_media.py                       # 默认 --plan，只读列清单
  python scripts/build_release_media.py --plan
  python scripts/build_release_media.py --out data/release_media
  python scripts/build_release_media.py --verify data/release_media
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MEDIA_ROOT = ROOT / "app" / "static_media"
MANIFEST = MEDIA_ROOT / "manifest.json"
ALLOWED_LICENSES = ("self-owned", "free-commercial")
META_FILES = {"manifest.json", "BUNDLE_AUDIT.json"}


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_manifest() -> dict:
    return json.loads(MANIFEST.read_text(encoding="utf-8"))


def rel_of(item: dict) -> str:
    """item.url 形如 /media/<group>/<file> → 相对 static_media 的路径。"""
    return str(item["url"]).replace("/media/", "", 1).lstrip("/")


def classify(manifest: dict | None = None) -> tuple[list[dict], list[dict]]:
    m = manifest or load_manifest()
    allowed = [it for it in m["items"] if it.get("license") in ALLOWED_LICENSES]
    excluded = [it for it in m["items"] if it.get("license") not in ALLOWED_LICENSES]
    return allowed, excluded


def _by_group(items: list[dict]) -> dict:
    out: dict[str, int] = {}
    for it in items:
        out[it["group"]] = out.get(it["group"], 0) + 1
    return dict(sorted(out.items()))


def _summary(items: list[dict]) -> dict:
    out: dict[str, int] = {}
    for it in items:
        k = it.get("license", "unknown")
        out[k] = out.get(k, 0) + 1
    return out


def plan(manifest: dict | None = None) -> dict:
    """只读盘点：将随包 / 将排除，含体积。不写任何文件。"""
    m = manifest or load_manifest()
    allowed, excluded = classify(m)
    return {
        "source_manifest": str(MANIFEST.relative_to(ROOT)),
        "total_items": len(m["items"]),
        "will_bundle": len(allowed),
        "will_exclude": len(excluded),
        "bundle_bytes": sum(int(it.get("size") or 0) for it in allowed),
        "exclude_bytes": sum(int(it.get("size") or 0) for it in excluded),
        "bundle": [
            {"id": it["id"], "license": it["license"],
             "rel": rel_of(it), "size": it.get("size")}
            for it in allowed
        ],
        "excluded_by_group": _by_group(excluded),
        "source_files_untouched": True,
    }


def build(out_dir: Path) -> dict:
    """生成净化发布目录。out_dir 是本脚本产出的目录，可安全重建。"""
    m = load_manifest()
    allowed, excluded = classify(m)
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    records = []
    for it in allowed:
        rel = rel_of(it)
        src = MEDIA_ROOT / rel
        if not src.is_file():
            raise FileNotFoundError(f"白名单素材缺失：{rel}")
        dst = out_dir / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        records.append({
            "id": it["id"], "rel": rel, "license": it["license"],
            "size": dst.stat().st_size, "sha256": sha256(dst),
        })

    clean = {
        "source": "发布包净化素材（由 scripts/build_release_media.py 生成；"
                  "逐项授权见 docs/素材与字体授权清单.md）",
        "groups": sorted({it["group"] for it in allowed}),
        "count": len(allowed),
        "license_summary": _summary(allowed),
        "license_note": m.get("license_note", {}),
        "items": [dict(it) for it in allowed],
    }
    (out_dir / "manifest.json").write_text(
        json.dumps(clean, ensure_ascii=False, indent=2), encoding="utf-8")

    audit = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "source_manifest": str(MANIFEST.relative_to(ROOT)),
        "policy": "only self-owned / free-commercial may be bundled",
        "bundled": len(allowed),
        "excluded": len(excluded),
        "source_files_untouched": True,
        "files": records,
    }
    (out_dir / "BUNDLE_AUDIT.json").write_text(
        json.dumps(audit, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"out": str(out_dir), **plan(m), "audit": audit}


def verify_dir(out_dir: Path) -> dict:
    """实测发布目录：不得含白名单之外的文件，且 sha256 与审计一致。

    供 release_gate.py --bundle-media 调用，把门禁检查对象从「开发素材库」
    切换为「真正要分发的目录」。
    """
    if not out_dir.is_dir():
        return {"ok": False, "issues": [f"发布目录不存在：{out_dir}"],
                "files": 0, "bundled": 0, "excluded": None, "dir": str(out_dir)}
    audit_path = out_dir / "BUNDLE_AUDIT.json"
    if not audit_path.is_file():
        return {"ok": False, "issues": ["缺少 BUNDLE_AUDIT.json"],
                "files": 0, "bundled": 0, "excluded": None, "dir": str(out_dir)}

    audit = json.loads(audit_path.read_text(encoding="utf-8"))
    expected = {r["rel"]: r["sha256"] for r in audit.get("files", [])}
    licenses = {r["rel"]: r["license"] for r in audit.get("files", [])}
    actual = {
        str(p.relative_to(out_dir)).replace("\\", "/"): p
        for p in out_dir.rglob("*") if p.is_file()
    }
    issues: list[str] = []

    for rel in sorted(set(actual) - META_FILES - set(expected)):
        issues.append(f"发布目录含白名单之外的文件：{rel}")
    for rel, h in expected.items():
        p = actual.get(rel)
        if p is None:
            issues.append(f"审计清单中的文件缺失：{rel}")
        elif sha256(p) != h:
            issues.append(f"文件校验不匹配（可能被替换）：{rel}")
        if licenses.get(rel) not in ALLOWED_LICENSES:
            issues.append(f"审计清单含非可随包授权：{rel} = {licenses.get(rel)}")

    mf = out_dir / "manifest.json"
    if not mf.is_file():
        issues.append("缺少净化版 manifest.json")
    else:
        clean = json.loads(mf.read_text(encoding="utf-8"))
        bad = [it["id"] for it in clean.get("items", [])
               if it.get("license") not in ALLOWED_LICENSES]
        if bad:
            issues.append("净化 manifest 仍含 unverified 项：" + ", ".join(bad[:5]))

    return {
        "ok": not issues,
        "issues": issues,
        "files": len([r for r in actual if r not in META_FILES]),
        "bundled": len(expected),
        "excluded": audit.get("excluded"),
        "dir": str(out_dir),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", action="store_true", help="只列清单（默认）")
    ap.add_argument("--out", default="", help="生成净化发布目录")
    ap.add_argument("--verify", default="", help="实测发布目录是否只含可随包素材")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()

    if a.verify:
        rep = verify_dir(Path(a.verify))
        if a.json:
            print(json.dumps(rep, ensure_ascii=False, indent=2))
        else:
            print("发布包素材实测 · " + ("PASS" if rep["ok"] else "FAIL"))
            print(f"  目录       : {rep['dir']}")
            print(f"  随包文件   : {rep['files']}（审计 {rep['bundled']}）")
            print(f"  排除项     : {rep['excluded']}")
            for i in rep["issues"]:
                print("  x " + i)
        return 0 if rep["ok"] else 1

    if a.out:
        rep = build(Path(a.out))
        if a.json:
            print(json.dumps(rep, ensure_ascii=False, indent=2))
        else:
            print("发布包素材净化 · 已生成")
            print(f"  输出目录   : {rep['out']}")
            print(f"  随包       : {rep['will_bundle']} 项 / "
                  f"{rep['bundle_bytes'] / 1024 / 1024:.2f} MB")
            print(f"  排除       : {rep['will_exclude']} 项 / "
                  f"{rep['exclude_bytes'] / 1024 / 1024:.2f} MB")
            print("  源文件     : 未删除 / 未移动 / 未改名")
        return 0

    rep = plan()
    if a.json:
        print(json.dumps(rep, ensure_ascii=False, indent=2))
    else:
        print("发布包素材净化 · 计划（只读，未改动任何文件）")
        print(f"  将随包 : {rep['will_bundle']} 项 / "
              f"{rep['bundle_bytes'] / 1024 / 1024:.2f} MB")
        for it in rep["bundle"]:
            print(f"    + [{it['license']}] {it['rel']}")
        print(f"  将排除 : {rep['will_exclude']} 项 / "
              f"{rep['exclude_bytes'] / 1024 / 1024:.2f} MB")
        for g, n in rep["excluded_by_group"].items():
            print(f"    - {g}: {n} 项")
        print("  源文件保持原样；用 --out <dir> 生成净化目录")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
