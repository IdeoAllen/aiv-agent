# -*- coding: utf-8 -*-
"""ADR-0103 离线验证：4.0 逐句画中画（源仓，真实 ffmpeg 出片 + 逐帧取证）。

验证：
  A. 纯函数 video_fx.pip_layout / pip_segments 的 4.0 口径
     - 横屏 16:9 → 1080×608、y=656 垂直居中
     - 竖屏 → 1080×1920 铺满全屏
     - 无尺寸回落 1080×608
     - isOver → end=None；用户 layout 优先
  B. 真实 ffmpeg 逐句出片（_post_fx），逐帧像素取证
     - 句1 [0,2) 横屏图片：铺满宽度居中，字幕时段之外无画中画
     - 句2 [2,4) 竖屏视频：铺满全屏
     - 句3 [4,6) 图片「播完」：显示到片尾
     - 每句显示各自素材（不同颜色），不拿主画面冒充
     - 模板不再触发任何画中画（无 pipRows 时 pip=False）
"""
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("AIV_DATA_DIR", str(ROOT / "data" / "adr0103_verify"))

from adapters.local import engines, video_fx  # noqa: E402
from adapters.local import editor  # noqa: E402

FFMPEG = engines.DEFAULT_FFMPEG
FFPROBE = engines.DEFAULT_FFPROBE
OUT = ROOT / "data" / "adr0103_verify"
OUT.mkdir(parents=True, exist_ok=True)

PASS, FAIL = [], []


def chk(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(("  PASS " if cond else "  FAIL ") + name + ((" | " + detail) if detail else ""))


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", **kw)


def solid(path, color, w, h, dur=None, fps=30):
    """生成纯色图片或视频（画中画素材 / 主视频）。"""
    if dur is None:
        run([FFMPEG, "-y", "-f", "lavfi", "-i",
             f"color=c={color}:s={w}x{h}:d=1", "-frames:v", "1", str(path)])
    else:
        run([FFMPEG, "-y", "-f", "lavfi", "-i",
             f"color=c={color}:s={w}x{h}:r={fps}:d={dur}",
             "-t", str(dur), "-pix_fmt", "yuv420p", str(path)])
    return path


def frame_at(video, t, out_png):
    run([FFMPEG, "-y", "-ss", str(t), "-i", str(video),
         "-frames:v", "1", str(out_png)])


def px(png, x, y):
    from PIL import Image
    im = Image.open(png).convert("RGB")
    return im.getpixel((x, y))


def main():
    print("=== A. 纯函数：4.0 pip_layout / pip_segments ===")
    chk("横屏 16:9 → 1080×608 y=656", video_fx.pip_layout(1920, 1080) == (0, 656, 1080, 608),
        str(video_fx.pip_layout(1920, 1080)))
    chk("横屏 4:3 → 1080×810 居中", video_fx.pip_layout(1024, 768) == (0, 555, 1080, 810),
        str(video_fx.pip_layout(1024, 768)))
    chk("竖屏 9:16 → 1080×1920 全屏", video_fx.pip_layout(720, 1280) == (0, 0, 1080, 1920),
        str(video_fx.pip_layout(720, 1280)))
    chk("无尺寸回落 → 1080×608 居中", video_fx.pip_layout(0, 0) == (0, 656, 1080, 608))
    chk("最小 80×80 约束", video_fx.pip_layout(10000, 1)[3] >= 80)

    # 临时素材（绝对路径，resolve_media 接受）
    img_a = solid(OUT / "pip_a.png", "red", 1600, 900)       # 横屏 16:9
    img_b = solid(OUT / "pip_b.png", "blue", 720, 1280)      # 竖屏
    vid_c = solid(OUT / "pip_c.mp4", "green", 640, 360, 8)   # 横屏视频
    rows = [
        {"index": 1, "file": str(img_a), "start": 0, "end": 2, "metaW": 1600, "metaH": 900},
        {"index": 2, "file": str(vid_c), "start": 2, "end": 4, "isOver": False,
         "metaW": 640, "metaH": 360},
        {"index": 3, "file": str(img_b), "start": 4, "end": None, "isOver": True,
         "metaW": 720, "metaH": 1280},
    ]
    segs = video_fx.pip_segments({"pipRows": rows})
    chk("逐句 3 行全部解析", len(segs) == 3, str(len(segs)))
    if len(segs) == 3:
        chk("句1 横屏按原始比例 1080×608 居中", (segs[0]["x"], segs[0]["y"], segs[0]["w"], segs[0]["h"]) == (0, 656, 1080, 608),
            str((segs[0]["x"], segs[0]["y"], segs[0]["w"], segs[0]["h"])))
        chk("句2 横屏视频 1080×608 居中", (segs[1]["x"], segs[1]["y"], segs[1]["w"], segs[1]["h"]) == (0, 656, 1080, 608))
        chk("句3 竖屏铺满全屏", (segs[2]["x"], segs[2]["y"], segs[2]["w"], segs[2]["h"]) == (0, 0, 1080, 1920))
        chk("句3「播完」end=None", segs[2]["end"] is None and segs[2]["is_over"] is True)
        chk("句1/2 时间轴 [0,2)/[2,4)", (segs[0]["start"], segs[0]["end"], segs[1]["start"], segs[1]["end"]) == (0, 2, 2, 4))
    lay = video_fx.pip_segments({"pipRows": [{"index": 1, "file": str(img_a),
                                              "start": 0, "end": 2,
                                              "layout": {"x": 10, "y": 20, "w": 300, "h": 200}}]})
    chk("用户 layout（全屏/拖拽）优先", len(lay) == 1 and (lay[0]["x"], lay[0]["y"], lay[0]["w"], lay[0]["h"]) == (10, 20, 300, 200))
    chk("无 pipRows 时返回空（模板不触发）", video_fx.pip_segments({"pip": True}) == [])
    chk("素材读不到的行被跳过", video_fx.pip_segments({"pipRows": [{"file": "/media/nope.png"}]}) == [])

    print("\n=== B. 真实 ffmpeg 逐句出片（_post_fx） ===")
    main_mp4 = solid(OUT / "main.mp4", "black", 1080, 1920, 6)  # 主视频纯黑 6s
    params = {
        "pipRows": [
            {"index": 1, "file": str(img_a), "start": 0, "end": 2},
            {"index": 2, "file": str(vid_c), "start": 2, "end": 4},
            {"index": 3, "file": str(img_b), "start": 4, "end": None, "isOver": True},
        ],
    }
    r = editor._post_fx(str(main_mp4), params)
    chk("_post_fx applied=True", r.get("applied") is True, json.dumps(r, ensure_ascii=False)[:300])
    chk("pip_mode=4.0-segments / count=3", r.get("pip_mode") == "4.0-segments" and r.get("pip_count") == 3)
    chk("pip_layouts 3 条", len(r.get("pip_layouts") or []) == 3)
    chk("无 pipSelf 兜底字段", "pipSelf" not in r and "self" not in str(r))
    out_mp4 = OUT / "final_fx.mp4"
    chk("产物存在且非空", out_mp4.is_file() and out_mp4.stat().st_size > 0,
        str(out_mp4.stat().st_size if out_mp4.is_file() else 0) + " B")

    if out_mp4.is_file() and out_mp4.stat().st_size > 0:
        # 主画面纯黑；画中画素材为纯红/绿/蓝。取样点：
        # 横屏带 y=656..1264 居中；竖屏铺满全屏。
        samples = {}
        for t in (0.5, 1.5, 2.5, 3.5, 4.5, 5.5):
            p = OUT / f"t{t}.png"
            frame_at(out_mp4, t, p)
            samples[t] = {
                "band": px(p, 540, 900),        # 横屏带中心（竖屏也覆盖）
                "top": px(p, 540, 200),         # 横屏带之外、竖屏之内
                "corner": px(p, 20, 20),
            }
        def near(c, target, tol=60):
            return all(abs(a - b) <= tol for a, b in zip(c, target))
        RED, GREEN, BLUE, BLACK = (255, 0, 0), (0, 128, 0), (0, 0, 255), (0, 0, 0)
        chk("t=0.5 句1 横屏红带可见", near(samples[0.5]["band"], RED), str(samples[0.5]["band"]))
        chk("t=0.5 横屏带之外仍为主画面黑", near(samples[0.5]["top"], BLACK), str(samples[0.5]["top"]))
        chk("t=1.5 句1 红带仍在", near(samples[1.5]["band"], RED), str(samples[1.5]["band"]))
        chk("t=2.5 句2 绿带可见（非红）", near(samples[2.5]["band"], GREEN), str(samples[2.5]["band"]))
        chk("t=3.5 句2 绿带仍在", near(samples[3.5]["band"], GREEN), str(samples[3.5]["band"]))
        chk("t=4.5 句3 竖屏蓝铺满（带内）", near(samples[4.5]["band"], BLUE), str(samples[4.5]["band"]))
        chk("t=4.5 句3 竖屏蓝铺满（带外 top）", near(samples[4.5]["top"], BLUE), str(samples[4.5]["top"]))
        chk("t=5.5 句3「播完」显示到片尾", near(samples[5.5]["band"], BLUE), str(samples[5.5]["band"]))
        # 每句显示各自不同素材
        chk("三句素材互不相同（红/绿/蓝）",
            near(samples[1.5]["band"], RED) and near(samples[2.5]["band"], GREEN) and near(samples[4.5]["band"], BLUE))

    print("\n=== C. 模板不带 pip 预设 / 兼容入口 ===")
    r2 = editor._post_fx(str(main_mp4), {"templateExtra": {"pip": True, "bgm": True}})
    chk("仅有模板 pip=true 时不出画中画", r2.get("applied") is False, json.dumps(r2))
    r3 = editor._post_fx(str(main_mp4), {"pipUrl": str(img_a), "pipX": 0, "pipY": 656,
                                        "pipW": 1080, "pipH": 608})
    chk("单素材兼容入口仍可用（legacy-single）", r3.get("pip_mode") == "legacy-single", json.dumps(r3)[:200])

    print(f"\n结果：PASS {len(PASS)} / FAIL {len(FAIL)}")
    if FAIL:
        print("FAIL 项：" + "、".join(FAIL))
    print("校验结论：", "PASS" if not FAIL else "FAIL")
    (OUT / "verify_result.json").write_text(json.dumps(
        {"pass": PASS, "fail": FAIL, "fx": r, "r2": r2, "r3": r3},
        ensure_ascii=False, indent=2), encoding="utf-8")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
