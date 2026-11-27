"""控件生效探针（ADR-0018）：验证前端参数真的进入真实合成链路。

不是读代码字符串，而是真的调用 `adapters/local/editor.run()`，
用上一轮 E2E 的真实产物（avatar.mp4 / tts.wav / asr.srt）作输入，
只把 ffmpeg 执行替换为「记录命令 + 写占位文件」，其余全走产品代码：

  - 字幕开关 → 是否生成 ASS
  - 画质档位 → -crf / LGPL -b:v
  - UI 字幕样式 → ASS Style 行
  - 编辑后的 SRT → subs_edited.srt 与事件数
  - BGM/人声音量 → ffmpeg volume 滤镜
  - 封面两行标题 → cover worker 的 title1/title2

用法：
  python scripts/probe_controls.py             # 用 data/probe_offline_mpeg4 的产物
  python scripts/probe_controls.py --strict   # 校验不通过则 exit 1
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from adapters.local import editor  # noqa: E402

ARTIFACTS = ROOT / "data" / "probe_offline_mpeg4" / "artifacts"
OUT = ROOT / "data" / "controls_probe"
REPORT = ROOT / "data" / "controls_probe_report.json"


def _find_assets() -> dict:
    files = {p.name: str(p) for p in ARTIFACTS.rglob("*") if p.is_file()}
    out = {}
    for key, name in (("mp4", "avatar.mp4"), ("wav", "tts.wav"),
                      ("srt", "asr.srt")):
        out[key] = next((v for k, v in files.items() if k == name), "")
    return out


def _ctx(outdir: Path, assets: dict, params: dict) -> dict:
    return {
        "job_id": "probe-controls", "stage": "editor",
        "artifacts_dir": str(outdir), "params": params,
        "inputs": {"tts": {"wav": assets["wav"]},
                   "asr": {"srt": assets["srt"]},
                   "avatar": {"mp4": assets["mp4"]}},
    }


def _run_case(name: str, assets: dict, params: dict,
              vcodec: str = "libx264") -> dict:
    outdir = OUT / name
    if outdir.exists():
        import shutil
        shutil.rmtree(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    captured = []

    def fake_ffmpeg(cmd: list, timeout: int = 900, cwd: str | None = None):
        captured.append(cmd)
        Path(cmd[-1]).write_bytes(b"probe-placeholder")

    with patch.object(editor, "_run_ffmpeg", fake_ffmpeg), \
         patch.dict("os.environ", {"AIV_FFMPEG_VCODEC": vcodec}):
        art = editor.run(_ctx(outdir, assets, params))

    cmd = captured[-1] if captured else []
    ass = outdir / "subs.ass"
    ass_text = ass.read_text(encoding="utf-8") if ass.is_file() else ""
    style_line = next((l for l in ass_text.splitlines()
                       if l.startswith("Style: Default")), "")
    return {
        "name": name, "params": params,
        "error": art.error.message if art.error else None,
        "payload": art.payload,
        "ffmpeg_cmd": cmd,
        "cmd_text": " ".join(cmd),
        "ass_exists": ass.is_file(),
        "ass_style_line": style_line,
        "ass_events": ass_text.count("Dialogue: "),
        "edited_srt_exists": (outdir / "subs_edited.srt").is_file(),
    }


def _cover_case(assets: dict) -> dict:
    captured = {}

    def fake_cover(**kw):
        captured.update(kw)
        Path(kw["out_png"]).write_bytes(b"probe")
        return {"used_frame": False, "elapsed_sec": 0.0}

    outdir = OUT / "cover_user_titles"
    outdir.mkdir(parents=True, exist_ok=True)
    ctx = {"job_id": "probe-controls", "stage": "cover",
           "artifacts_dir": str(outdir),
           "params": {"titles": ["自动标题1", "自动标题2"],
                      "title1": "用户主标题", "title2": "用户副标题"},
           "inputs": {}}
    with patch.object(editor.engines, "cover", fake_cover):
        art = editor.run(ctx)
    return {"name": "cover_user_titles", "captured": captured,
            "error": art.error.message if art.error else None,
            "payload": art.payload}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--strict", action="store_true")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()

    assets = _find_assets()
    if not all(assets.values()):
        print(json.dumps({"ok": False,
                          "error": "缺少 E2E 真实产物，请先跑 probe_isolated_e2e.py",
                          "assets": assets}, ensure_ascii=False, indent=2))
        return 1
    OUT.mkdir(parents=True, exist_ok=True)

    cases = [
        _run_case("default", assets, {}),
        _run_case("subtitle_off", assets, {"subtitle_on": False}),
        _run_case("high_quality_ui_style", assets, {
            "quality": "高档",
            "subtitle_style": {"font": "", "size": 88, "color": "#FF2200",
                               "outline": "#000000", "outlineW": 5,
                               "shadow": "#000000", "shadowX": 0,
                               "shadowY": 2, "align": "右对齐", "margin": 90}}),
        _run_case("edited_srt", assets, {
            "subtitle_text": "1\n00:00:00,000 --> 00:00:02,000\n我改过的字幕\n"}),
        _run_case("volume_and_bgm", assets, {
            "bgm_on": True, "bgm_url": assets["wav"],
            "bgm_volume": 50, "voice_volume": 120}),
        _run_case("lgpl_quality", assets, {"quality": "低档"}, vcodec="mpeg4"),
    ]
    cover = _cover_case(assets)
    by = {c["name"]: c for c in cases}

    checks = {
        "default_crf_21": "-crf" in by["default"]["cmd_text"] and " 21" in by["default"]["cmd_text"],
        "default_subtitle_on": by["default"]["ass_exists"] is True,
        "default_style_is_4_0": "Microsoft YaHei,64" in by["default"]["ass_style_line"],
        "subtitle_off_no_ass": by["subtitle_off"]["ass_exists"] is False
                               and by["subtitle_off"]["payload"].get("subtitle_on") is False,
        "high_quality_crf_18": "-crf" in by["high_quality_ui_style"]["cmd_text"]
                               and " 18" in by["high_quality_ui_style"]["cmd_text"],
        # #FF2200 → ASS BGR &H000022FF
        "ui_style_in_ass": "88" in by["high_quality_ui_style"]["ass_style_line"]
                           and "0022FF" in by["high_quality_ui_style"]["ass_style_line"].upper(),
        "edited_srt_used": by["edited_srt"]["edited_srt_exists"] is True
                           and by["edited_srt"]["ass_events"] == 1,
        "volume_in_filter": "volume=0.5" in by["volume_and_bgm"]["cmd_text"]
                            and "volume=1.2" in by["volume_and_bgm"]["cmd_text"],
        "lgpl_no_crf_bitrate": "-crf" not in by["lgpl_quality"]["cmd_text"]
                               and "1800k" in by["lgpl_quality"]["cmd_text"],
        "cover_user_titles": cover["captured"].get("title1") == "用户主标题"
                             and cover["captured"].get("title2") == "用户副标题",
        "no_errors": all(c["error"] is None for c in cases)
                     and cover["error"] is None,
    }
    ok = all(checks.values())
    report = {"ok": ok, "checks": checks, "assets": assets,
              "cases": [{k: v for k, v in c.items() if k != "ffmpeg_cmd"}
                        for c in cases],
              "cover": cover}
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2),
                      encoding="utf-8")
    if a.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print("控件生效探针 · " + ("PASS" if ok else "FAIL"))
        for k, v in checks.items():
            print(f"  {'✓' if v else '×'} {k}")
        print(f"报告：{REPORT}")
    return 0 if (ok or not a.strict) else 1


if __name__ == "__main__":
    sys.exit(main())
