# -*- coding: utf-8 -*-
"""ADR-0078 evidence board: left = user's stale-window screenshot (16/9 crop),
right = current 8765 truth (real 9/16 portrait, full frame). Read-only."""
from pathlib import Path
from PIL import Image, ImageDraw

ROOT = Path(r"C:\Users\43594\Desktop\5.产品\5.8爆款口播智能体")
EVID = ROOT / "工程底座" / "验证证据_ADR0078"
SRC = Path(r"C:\Users\43594\.workbuddy\clipboard-images\clipboard-2026-12-01T05-04-10-034Z-cd887c22.png")
AFTER = EVID / "after_step4_desk1440.png"
OUT = EVID / "对比_模板卡_旧横屏窗口_vs_竖屏真值.png"

left = Image.open(SRC).convert("RGB")
right = Image.open(AFTER).convert("RGB")
# crop the three template tiles from the full-page desktop shot
rw, rh = right.size
right = right.crop((190, 400, min(rw, 1050), min(rh, 900)))

H = 520


def fit(im, h=H):
    w = int(im.width * h / im.height)
    return im.resize((w, h), Image.LANCZOS)


l = fit(left)
r = fit(right)
pad, gap, top = 16, 20, 44
W = pad * 2 + l.width + gap + r.width
board = Image.new("RGB", (W, H + top + pad), (245, 245, 247))
board.paste(l, (pad, top))
board.paste(r, (pad + l.width + gap, top))
d = ImageDraw.Draw(board)
d.text((pad, 14), "LEFT  : stale Electron window -> aspect-ratio:16/9 + cover (cropped)", fill=(180, 40, 40))
d.text((pad + l.width + gap, 14), "RIGHT : 8765 current build -> real 360x640 = 9/16 portrait + contain", fill=(20, 110, 70))
d.line([(pad + l.width + gap // 2, top), (pad + l.width + gap // 2, top + H)], fill=(210, 210, 214), width=2)
board.save(OUT)
print("saved:", OUT, board.size)
