# -*- coding: utf-8 -*-
"""形象库按 4.0 目录规范一次性归一（ADR-0136 / W2）。

把遗留扁平结构（mp4 + 封面同目录）迁入规范目录：

    avatars/<形象名>.mp4/
        ├─ <形象名>.mp4      # 驱动视频
        ├─ cover.jpg         # 封面（PNG 透明底合成到白底后转 JPEG）
        └─ info.json         # {"video_file_name", "cover_image"}

同时回写 `app/static_media/manifest.json` 中 avatars 组条目的 file/url/ext。
旧扁平原件已在迁移前备份到 `工程底座/ADR0136_W1W3改前备份_20261209/avatars_flat_source/`。

幂等：已在规范目录内的条目不再移动；缺视频的封面列为 unmatched，不强行配对。
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
MEDIA = ROOT / "app" / "static_media"
AV = MEDIA / "avatars"
MANIFEST = MEDIA / "manifest.json"
COVER_EXTS = ("png", "jpg", "jpeg", "webp")
COVER_NAME = "cover.jpg"


def _convert_cover(src: Path, dst: Path) -> None:
    img = Image.open(src).convert("RGBA")
    bg = Image.new("RGB", img.size, (255, 255, 255))
    bg.paste(img, mask=img.split()[3])
    bg.save(dst, quality=90)


def main() -> int:
    data = json.loads(MANIFEST.read_text(encoding="utf-8"))
    items = data.get("items", [])

    groups: dict[str, dict] = {}
    for it in items:
        if it.get("group") != "avatars":
            continue
        name = str(it.get("name") or Path(str(it.get("file", ""))).stem)
        g = groups.setdefault(name, {"video": None, "cover": None,
                                     "vitem": None, "citem": None})
        if str(it.get("ext", "")).lower() == "mp4":
            g["video"] = str(it.get("file", ""))
            g["vitem"] = it
        elif str(it.get("ext", "")).lower() in COVER_EXTS:
            g["cover"] = str(it.get("file", ""))
            g["citem"] = it

    unmatched: list[str] = []
    moved: list[str] = []

    for name, g in groups.items():
        if not g["video"]:
            if g["cover"]:
                unmatched.append(g["cover"])
            continue

        dir_name = f"{name}.mp4"
        d = AV / dir_name
        # 与原扁平 mp4 同名冲突：先落临时暂存目录，组装完再改名成规范目录。
        if d.is_dir():
            stage = d
        else:
            stage = AV / f".mig_{name}"
            if stage.exists():
                shutil.rmtree(stage)
            stage.mkdir(parents=True, exist_ok=True)

        video_target = f"{name}.mp4"
        vdst = stage / video_target

        src_video = AV / g["video"]
        if src_video.is_file() and not vdst.is_file():
            shutil.move(str(src_video), str(vdst))

        if g["cover"]:
            src_cover = AV / g["cover"]
            if src_cover.is_file():
                _convert_cover(src_cover, stage / COVER_NAME)
                src_cover.unlink()

        info = {"video_file_name": video_target, "cover_image": COVER_NAME}
        (stage / "info.json").write_text(
            json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")

        if not d.is_dir():
            stage.rename(d)

        if g["vitem"] is not None:
            g["vitem"]["file"] = f"{dir_name}/{video_target}"
            g["vitem"]["url"] = f"/media/avatars/{dir_name}/{video_target}"
            g["vitem"]["dir"] = dir_name
        if g["citem"] is not None:
            cdst = d / COVER_NAME
            g["citem"]["file"] = f"{dir_name}/{COVER_NAME}"
            g["citem"]["url"] = f"/media/avatars/{dir_name}/{COVER_NAME}"
            g["citem"]["ext"] = "jpg"
            g["citem"]["dir"] = dir_name
            if cdst.is_file():
                g["citem"]["size"] = cdst.stat().st_size

        moved.append(name)

    MANIFEST.write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"[完成] 归一 {len(moved)} 个形象: {', '.join(moved)}")
    if unmatched:
        print(f"[未配对] {len(unmatched)} 个封面: {', '.join(unmatched)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
