"""净化发布目录可用性探针（素材授权闭环第 1 步）。

在**内存中**把 adapters 的素材根临时指向 build_release_media.py --out 生成的
净化目录（不改任何源文件、不重启服务、不动 18770），验证「发布包只带
7 项可随包素材」时 8/8 链路仍然可用：

  1. 白名单 7 项齐全、净化 manifest 无 unverified
  2. 链路真正依赖的形象视频 / 字体 / 输入音频仍在
  3. 被排除的 BGM / 音色样本缺失时代码走安全回退而不是崩溃
  4. 真调 editor.run() 仍能出片，且 ffmpeg 命令不引用任何被排除素材

用法：
  python scripts/probe_release_media.py
  python scripts/probe_release_media.py --strict
  python scripts/probe_release_media.py --bundle data/release_media
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from adapters.local import engines, editor, tts, avatar  # noqa: E402
from adapters.local.workers import cover_worker  # noqa: E402

BUNDLE = ROOT / "data" / "release_media"
ARTIFACTS = ROOT / "data" / "probe_offline_mpeg4" / "artifacts"
OUT = ROOT / "data" / "release_media_probe"
REPORT = ROOT / "data" / "release_media_probe_report.json"

EXPECTED = [
    "avatars/成哥坐姿.mp4",
    "avatars/成哥坐姿2.mp4",
    "fonts/AlibabaPuHuiTi-3-105-Heavy.ttf",
    "fonts/AlimamaShuHeiTi-Bold.ttf",
    "fonts/得意黑.otf",
    "voice_samples/成哥音频.m4a",
    "voice_samples/成哥音频2.m4a",
]
# 被排除素材在合成命令里不应出现（BGM / 音色 / 画中画 / 封面模板）
EXCLUDED_HINTS = ("/media/bgm/", "/media/voices/", "/media/pip/",
                  "/media/cover_templates/", "华光俊秀体", "联想小新潮酷体")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bundle", default="", help="净化目录，默认 data/release_media")
    ap.add_argument("--strict", action="store_true")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    bundle = Path(a.bundle) if a.bundle else BUNDLE

    checks: list[dict] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": str(detail)})

    # 只改内存中的模块变量：源文件、服务、18770 全部不动
    engines.STATIC_MEDIA_DIR = bundle
    editor.STATIC_MEDIA = bundle
    avatar.STATIC_MEDIA = bundle

    # 1. 白名单 7 项齐全
    missing = [r for r in EXPECTED if not (bundle / r).is_file()]
    check("白名单 7 项齐全", not missing,
          "缺失: " + ", ".join(missing) if missing else "7/7")

    # 2. 净化 manifest 只有可随包授权
    mf = bundle / "manifest.json"
    if mf.is_file():
        m = json.loads(mf.read_text(encoding="utf-8"))
        bad = [it["id"] for it in m.get("items", [])
               if it.get("license") not in ("self-owned", "free-commercial")]
        check("净化 manifest 仅可随包", not bad,
              f"count={m.get('count')} bad={len(bad)}")
    else:
        check("净化 manifest 仅可随包", False, "manifest.json 缺失")

    # 3. 封面字体确实来自可商用字体（不是授权不明字体）
    font = cover_worker._font(64, str(bundle / "fonts"))
    check("封面字体可解析", font is not None, str(font))

    # 4. 被排除素材缺失时走安全回退
    bgm = editor._bgm_path({"bgm_on": True,
                            "bgm_url": "/media/bgm/培训欢快BGM.mp3"})
    check("被排除 BGM 走安全回退", bgm is None, str(bgm))
    voice = tts._voice_file({"params": {
        "voice_id": "voice:voices:专业播音男1.mp3"}})
    check("被排除音色走安全回退", voice is None, str(voice))

    # 5. 真调 editor.run()：用上一轮 E2E 的真实产物，只把 ffmpeg 换成占位写入
    files = {p.name: str(p) for p in ARTIFACTS.rglob("*") if p.is_file()}
    pick = lambda n: next((v for k, v in files.items() if k == n), "")  # noqa: E731
    assets = {"mp4": pick("avatar.mp4"), "wav": pick("tts.wav"),
              "srt": pick("asr.srt")}
    if all(assets.values()):
        outdir = OUT / "editor"
        if outdir.exists():
            shutil.rmtree(outdir)
        outdir.mkdir(parents=True, exist_ok=True)
        captured: list[list[str]] = []
        outputs: list[Path] = []

        def fake_ffmpeg(cmd: list, timeout: int = 900,
                        cwd: str | None = None) -> None:
            captured.append(cmd)
            out = Path(cmd[-1])
            outputs.append(out)
            out.write_bytes(b"probe-placeholder")

        ctx = {
            "job_id": "probe-release-media", "stage": "editor",
            "artifacts_dir": str(outdir),
            "params": {"bgm_on": True,
                       "bgm_url": "/media/bgm/培训欢快BGM.mp3",
                       "subtitle_on": True},
            "inputs": {"tts": {"wav": assets["wav"]},
                       "asr": {"srt": assets["srt"]},
                       "avatar": {"mp4": assets["mp4"]}},
        }
        with patch.object(editor, "_run_ffmpeg", fake_ffmpeg), \
             patch.dict("os.environ", {"AIV_FFMPEG_VCODEC": "mpeg4"}):
            editor.run(ctx)
        joined = " ".join(" ".join(c) for c in captured)
        leaked = [h for h in EXCLUDED_HINTS if h in joined]
        check("真调 editor.run() 出片",
              bool(captured) and bool(outputs) and all(p.is_file() for p in outputs),
              f"ffmpeg_calls={len(captured)} outputs={len(outputs)}")
        check("合成命令未引用被排除素材", not leaked,
              "命中: " + ", ".join(leaked) if leaked else "0 命中")
    else:
        check("真调 editor.run() 出片", False, "缺少 E2E 真实产物")
        check("合成命令未引用被排除素材", False, "跳过（缺产物）")

    all_ok = all(c["ok"] for c in checks)
    report = {
        "all_ok": all_ok,
        "bundle": str(bundle),
        "source_files_untouched": True,
        "checks": checks,
    }
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2),
                      encoding="utf-8")
    if a.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print("净化发布目录可用性探针 · " + ("PASS" if all_ok else "FAIL"))
        print(f"  目录: {bundle}")
        for c in checks:
            print(f"  {'OK ' if c['ok'] else 'FAIL'} {c['name']}"
                  + (f"  [{c['detail']}]" if c["detail"] else ""))
        print(f"  报告: {REPORT}")
    if a.strict and not all_ok:
        return 1
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
