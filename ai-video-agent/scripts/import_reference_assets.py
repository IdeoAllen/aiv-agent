"""开发期素材导入工具（历史用途；交付包不调用、不依赖任何外部安装目录）。

源目录由 AIV_REFERENCE_DIR 显式指定（只读），asar 解包件由 AIV_ASAR_DIR 指定。
未设置时明确报错退出，**不内置、不猜测任何第三方安装路径**（ADR-0019 品牌去耦合）。

瘦身策略（ADR-0005 §6）：字体只留小文件、BGM 只留 mp3、画中画只留小视频、
音频产物只留 1 个示例；不进前端构建，按 URL 按需加载。
注意：任何品牌标识 / logo 一律不导入；素材授权状态见 docs/素材与字体授权清单.md。
"""
import json
import os
import re
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DST = ROOT / "app" / "static_media"
REF = os.environ.get("AIV_REFERENCE_DIR", "").strip()
ASAR = Path(os.environ.get("AIV_ASAR_DIR", str(ROOT / "_reference" / "asar_extracted")))
OLD = Path(REF) if REF else Path(".")
V2 = OLD / "resources"
OWNED = OLD

if not REF:
    print("需设置 AIV_REFERENCE_DIR 指向只读参考素材目录；本脚本不内置任何第三方安装路径。")
    raise SystemExit(2)

DST.mkdir(parents=True, exist_ok=True)
MB = 1024 * 1024

# group -> (源目录, 扩展名, 单组上限, 单文件上限)
PLAN = {
    "fonts":           (OLD / "fonts", {".ttf", ".otf"}, 5, 3 * MB),
    "icons":           (ASAR / "resources" / "icons", {".png", ".ico", ".webp"}, 20, 5 * MB),
    "voices":          (V2 / "default-reference-audio", {".mp3", ".wav", ".m4a"}, 40, 20 * MB),
    "bgm":             (OLD / "背景音乐", {".mp3", ".wav"}, 8, 6 * MB),
    "pip":             (OLD / "画中画素材库", {".mp4", ".mov", ".jpg", ".png"}, 6, 7 * MB),
    "avatars":         (OLD / "封面图片", {".png", ".jpg"}, 20, 5 * MB),
    "covers":          (OLD / "封面图片", {".png", ".jpg"}, 20, 5 * MB),
    "subtitles":       (OLD / "字幕文件", {".srt"}, 10, 1 * MB),
    "voice_samples":   (OLD / "音色", {".m4a", ".wav", ".mp3"}, 20, 20 * MB),
    "audio_outputs":   (OLD / "tts音频", {".wav", ".mp3"}, 1, 20 * MB),
}

EXTRA = [
    (ASAR / "dist" / "assets" / "tiktok-CcPZyqEj.png", "icons", "抖音.png"),
    (ASAR / "dist" / "assets" / "instagram-B10MBYsV.webp", "icons", "instagram.webp"),
    # ADR-0019：原品牌标识一律不导入（含 app 图标与 source 图）。
    (ASAR / "dist" / "assets" / "coverMake-1-Dhkm6dlg.png", "cover_templates", "封面模板1.png"),
    (ASAR / "dist" / "assets" / "coverMake-2-DdC4hG7M.png", "cover_templates", "封面模板2.png"),
    (ASAR / "dist" / "assets" / "coverMake-3-BmNaaS1k.png", "cover_templates", "封面模板3.png"),
    (ASAR / "dist" / "assets" / "coverMake-4-CSJLSIEH.png", "cover_templates", "封面模板4.png"),
    (OWNED / "成哥坐姿.mp4", "avatars", "成哥坐姿.mp4"),
    (OWNED / "成哥坐姿2.mp4", "avatars", "成哥坐姿2.mp4"),
    (OWNED / "成哥音频.m4a", "voice_samples", "成哥音频.m4a"),
    (OWNED / "成哥音频2.m4a", "voice_samples", "成哥音频2.m4a"),
]

SAFE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def clean(name: str) -> str:
    return SAFE.sub("_", name).strip() or "asset"


def copy_into(src: Path, group: str, name: str, items: list) -> None:
    if not src.exists() or not src.is_file():
        return
    ext = src.suffix.lower()
    folder = DST / group
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / clean(name or src.name)
    if not target.exists() or target.stat().st_size != src.stat().st_size:
        shutil.copy2(src, target)
    items.append({
        "id": f"{group}:{target.name}",
        "group": group,
        "name": target.stem,
        "file": target.name,
        "ext": ext.lstrip("."),
        "size": target.stat().st_size,
        "url": "/media/" + f"{group}/{target.name}",
        "orientation": "portrait" if any(k in target.stem for k in ("竖", "portrait", "9:16")) else "landscape",
    })


def main():
    items = []
    for group, (srcdir, exts, limit, maxsize) in PLAN.items():
        if not srcdir.exists():
            print(f"  [skip] {group}: {srcdir} 不存在")
            continue
        n = 0
        for p in sorted(srcdir.iterdir()):
            if not p.is_file() or p.suffix.lower() not in exts:
                continue
            if p.stat().st_size > maxsize:
                continue
            copy_into(p, group, p.name, items)
            n += 1
            if n >= limit:
                break
        print(f"  [{group}] {n} files")

    for src, group, name in EXTRA:
        copy_into(src, group, name, items)

    seen, uniq = set(), []
    for it in items:
        if it["id"] in seen:
            continue
        seen.add(it["id"])
        uniq.append(it)
    uniq.sort(key=lambda x: (x["group"], x["name"]))

    manifest = {
        "source": "C:\\上游参考实现 (只读导入)",
        "groups": sorted({x["group"] for x in uniq}),
        "count": len(uniq),
        "items": uniq,
    }
    (DST / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    # 清理由本脚本早期导入、但已不在瘦身清单中的素材（仅 app/static_media 内）
    keep = {os.path.normpath(str(DST / it["url"][len("/media/"):].replace("/", os.sep)))
            for it in uniq}
    removed = 0
    for p in DST.rglob("*"):
        if p.is_file() and p.name != "manifest.json" and os.path.normpath(str(p)) not in keep:
            p.unlink()
            removed += 1

    total = sum(x["size"] for x in uniq)
    print(f"\nTOTAL {len(uniq)} files, {total/MB:.1f} MB -> {DST} (cleaned {removed})")
    for g in manifest["groups"]:
        sub = [x for x in uniq if x["group"] == g]
        print(f"  {g:<18} {len(sub):>3} files  {sum(x['size'] for x in sub)/MB:>7.1f} MB")


if __name__ == "__main__":
    main()
