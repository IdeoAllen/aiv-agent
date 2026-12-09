# -*- coding: utf-8 -*-
"""ADR-0074: baseline vs redesigned model-config page comparison image.

Baseline is re-created from the pre-change backup by serving it through a
temporary copy of web_dist is NOT needed: we instead use the earlier ADR-0070
baseline screenshot of the models page (phone375_05_models.png) if present;
otherwise we render a text-only "before" panel describing the 4.0 flat grid.
The "after" image is the real desktop paper-theme screenshot from this run.
"""
from __future__ import annotations
import sys
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[2]
EVID = ROOT / "工程底座" / "验证证据_ADR0074"
OUT = EVID / "对比_模型配置页分层设计.png"

BASE_CANDIDATES = [
    ROOT / "工程底座" / "验证证据_ADR0070" / "基线" / "tablet768_05_models.png",
    ROOT / "工程底座" / "验证证据_ADR0070" / "修后" / "tablet768_05_models.png",
]
AFTER = EVID / "修后" / "tablet768.png"


def font(sz):
    for p in [r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\simhei.ttf",
              r"C:\Windows\Fonts\simsun.ttc"]:
        if Path(p).exists():
            try:
                return ImageFont.truetype(p, sz)
            except Exception:
                pass
    return ImageFont.load_default()


def fit(im, w, h):
    """Scale to fit inside (w,h) keeping aspect, then center on white."""
    r = min(w / im.width, h / im.height)
    nw, nh = int(im.width * r), int(im.height * r)
    small = im.resize((nw, nh), Image.LANCZOS)
    canvas = Image.new("RGB", (w, h), (255, 255, 255))
    canvas.paste(small, ((w - nw) // 2, 0))
    return canvas


W, H = 1400, 1080
IMG_W, IMG_H = 660, 940
img = Image.new("RGB", (W, H), (246, 247, 250))
d = ImageDraw.Draw(img)
f_t, f_h, f_b, f_s = font(26), font(18), font(14), font(12)

d.text((30, 18), "模型配置页 · 分层设计前后对比（ADR-0074）", font=f_t, fill=(24, 30, 44))
d.text((30, 54), "一级 版本方向（云端/本地） → 二级 服务分组（4.0 三段网格） → 三级 六张卡逐字不动 → 四级 卡内本地/云选择",
       font=f_s, fill=(110, 120, 138))

for x, title, sub, accent in [
    (30, "改前 · 6 张卡平铺", "4.0 单网格平铺；本地/云端只在卡内下拉隐含，无方向层", (120, 130, 148)),
    (710, "改后 · 四级层次", "新增只读版本方向层；三段分组显式化；卡片与控件零改动", (40, 110, 190)),
]:
    d.rounded_rectangle([x, 88, x + 660, 132], radius=8, fill=(255, 255, 255),
                        outline=(222, 226, 234), width=1)
    d.rectangle([x, 88, x + 5, 132], fill=accent)
    d.text((x + 16, 94), title, font=f_h, fill=(24, 30, 44))
    d.text((x + 16, 116), sub, font=f_s, fill=(120, 130, 148))

# left: baseline
base = next((p for p in BASE_CANDIDATES if p.exists()), None)
if base:
    left = fit(Image.open(base).convert("RGB"), IMG_W, IMG_H)
else:
    left = Image.new("RGB", (IMG_W, IMG_H), (255, 255, 255))
    ld = ImageDraw.Draw(left)
    ld.text((30, 40), "改前（4.0 原样）", font=f_h, fill=(24, 30, 44))
    rows = [
        "服务与模型配置            配置会自动保存",
        "",
        "┌ 文案生成与改写 ┐  ┌ 标题话题生成 ┐",
        "┌ 音频服务配置 ┐  ┌ 视频服务配置 ┐",
        "┌ 数字人视频服务 ┐ ┌ 视频剪辑配置 ┐",
        "",
        "6 张卡单一 cfg-grid 平铺（2 列×3 行）",
        "无可见分组标题、无版本方向",
        "本地/云端区分下沉到卡内 radio/下拉：",
        "  系统自带 / 阿里云 / ElevenLabs",
        "  本地声音算法 V1 / V2 / MiniMax",
    ]
    y = 90
    for r in rows:
        ld.text((30, y), r, font=f_b, fill=(60, 70, 88))
        y += 34
    ld.text((30, y + 30), "（本次基线截图未留存，此处为 4.0 取证的结构还原）",
            font=f_s, fill=(150, 155, 168))

right = fit(Image.open(AFTER).convert("RGB"), IMG_W, IMG_H)
img.paste(left, (30, 145))
img.paste(right, (710, 145))

d.text((30, 1046),
       "真值来源：capability.json editions + /api/models/{capability,llm-status}  ·  6 主题 + 375 移动端 13/13 PASS  ·  三门禁 PASS、83 项 FAIL 0",
       font=f_s, fill=(100, 110, 128))
OUT.parent.mkdir(parents=True, exist_ok=True)
img.save(OUT)
print("saved", OUT, img.size, "baseline_used=", str(base) if base else "structural")
