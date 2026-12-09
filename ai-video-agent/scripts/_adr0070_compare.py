"""Side-by-side before/after screenshot (paths via argv, source stays ASCII)."""
import sys
from pathlib import Path
from PIL import Image, ImageDraw

a = Image.open(sys.argv[1]).convert("RGB")
b = Image.open(sys.argv[2]).convert("RGB")
out = Path(sys.argv[3])
w, h = a.size
b = b.resize((w, h))
canvas = Image.new("RGB", (w * 2 + 30, h + 44), (245, 246, 250))
d = ImageDraw.Draw(canvas)
canvas.paste(a, (10, 40))
canvas.paste(b, (w + 20, 40))
d.text((12, 13), "BEFORE", fill=(30, 34, 42))
d.text((w + 22, 13), "AFTER", fill=(30, 34, 42))
out.parent.mkdir(parents=True, exist_ok=True)
canvas.save(out)
print("saved", out, canvas.size)
