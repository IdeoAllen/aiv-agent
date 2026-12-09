# -*- coding: utf-8 -*-
"""ADR-0074: model-config page visual + truth probe (read-only against 8765).

Checks desktop 6 themes + 375 mobile:
  - direction layer renders editions truth (cloud/local, vendor, model, cost)
  - three 4.0-style service groups + all 6 cards present, verbs unchanged
  - zero horizontal overflow / out-of-view elements / card overlaps
  - control count identical to the pre-change backup (zero deletion)
usage: python _adr0074_models_probe.py <output_dir>
"""
from __future__ import annotations
import json
import re
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:8765"
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("models_probe")
OUT.mkdir(parents=True, exist_ok=True)
THEMES = ["deep", "light", "brand", "paper", "ink", "sage"]

JS = r"""() => {
  const vw = window.innerWidth, vh = window.innerHeight;
  const de = document.documentElement;
  const overflowX = de.scrollWidth - de.clientWidth;
  const bad = [];
  document.querySelectorAll('body *').forEach(el => {
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) return;
    if (r.bottom < 0 || r.top > vh) return;
    const cs = getComputedStyle(el);
    if (cs.visibility === 'hidden' || cs.display === 'none' || cs.opacity === '0') return;
    if (r.right > vw + 2 || r.left < -2) bad.push({
      tag: el.tagName.toLowerCase(), cls: String(el.className || '').slice(0, 60),
      l: Math.round(r.left), r: Math.round(r.right), w: Math.round(r.width)});
  });
  const txt = document.body.innerText;
  const heads = [...document.querySelectorAll('.cfg-cap')].map(e => e.innerText.trim());
  const cards = [...document.querySelectorAll('.cfg-grid .u-card h3')].map(e => e.innerText.trim());
  const dirNames = [...document.querySelectorAll('.dir-name')].map(e => e.innerText.trim());
  const dirRows = [...document.querySelectorAll('.dir-row')].map(e => e.innerText.replace(/\n/g, ' ').trim());
  const foot = document.querySelector('.dir-foot')?.innerText.replace(/\n/g, ' | ').trim() || '';
  const controls = document.querySelectorAll('.cfg-grid input, .cfg-grid select, .cfg-grid button').length;
  const dirRects = [...document.querySelectorAll('.dir-card')].map(e => {
    const r = e.getBoundingClientRect(); return {l: Math.round(r.left), r: Math.round(r.right), w: Math.round(r.width)};
  });
  const cardRects = [...document.querySelectorAll('.cfg-grid > .u-card')].map(e => {
    const r = e.getBoundingClientRect(); return {l: Math.round(r.left), r: Math.round(r.right),
      t: Math.round(r.top), b: Math.round(r.bottom)};
  });
  let overlap = 0;
  for (let i = 0; i < cardRects.length; i++)
    for (let j = i + 1; j < cardRects.length; j++) {
      const a = cardRects[i], b = cardRects[j];
      if (Math.min(a.r, b.r) - Math.max(a.l, b.l) > 4 &&
          Math.min(a.b, b.b) - Math.max(a.t, b.t) > 4) overlap++;
    }
  return {vw, vh, overflowX, scrollW: de.scrollWidth, clientW: de.clientWidth,
          bad: bad.slice(0, 12), badCount: bad.length, overlap,
          heads, cards, dirNames, dirRows, foot, controls, dirRects,
          hasTitle: txt.includes('服务与模型配置'),
          hasAutoSave: txt.includes('配置会自动保存'),
          bodyLen: txt.length};
}"""


def launch(p):
    last = None
    for kw in ({"channel": "msedge"}, {"channel": "chrome"}, {}):
        try:
            return p.chromium.launch(headless=True, **kw)
        except Exception as e:
            last = e
    raise last


report = {"base": BASE, "pages": [], "errors": [], "checks": []}
errors = []

with sync_playwright() as p:
    b = launch(p)
    ctx = b.new_context(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
    pg = ctx.new_page()
    pg.on("pageerror", lambda e: errors.append("pageerror: %s" % e))
    pg.on("console", lambda m: errors.append("console.error: %s" % m.text)
          if m.type == "error" else None)
    try:
        pg.goto(BASE + "/#/login", wait_until="domcontentloaded", timeout=20000)
        pg.wait_for_timeout(500)
        pg.locator("input[type='text']").first.fill("review_v9")
        pg.locator("input[type='password']").first.fill("ReviewV9!2026")
        pg.get_by_role("button", name=re.compile("登录并验证授权")).first.click()
        pg.wait_for_timeout(2200)
    except Exception as e:
        errors.append("auth: %s" % e)

    cases = [(t, 1440, 900) for t in THEMES] + [("mobile375", 375, 812)]
    for tag, w, h in cases:
        pg.set_viewport_size({"width": w, "height": h})
        try:
            if tag in THEMES:
                pg.evaluate("t => { document.documentElement.dataset.theme = t; }", tag)
            pg.goto(BASE + "/#/models", wait_until="domcontentloaded", timeout=20000)
            pg.wait_for_timeout(750)
            pg.screenshot(path=str(OUT / ("%s.png" % tag)), full_page=True)
            d = pg.evaluate(JS)
            d["tag"] = tag
            report["pages"].append(d)
        except Exception as e:
            errors.append("%s: %s" % (tag, e))
    ctx.close()
    b.close()

report["errors"] = errors


def chk(name, ok, detail=""):
    report["checks"].append({"name": name, "ok": bool(ok), "detail": detail})
    print("[%s] %s %s" % ("PASS" if ok else "FAIL", name, detail))


pages = report["pages"]
print("\n=== %d pages, %d errors ===" % (len(pages), len(errors)))
for d in pages:
    print("  %-10s overflowX=%-3d bad=%-2d overlap=%d controls=%d cards=%d heads=%d dirs=%d" % (
        d["tag"], d["overflowX"], d["badCount"], d["overlap"],
        d["controls"], len(d["cards"]), len(d["heads"]), len(d["dirNames"])))

EXPECT_CARDS = ["文案生成与改写", "标题话题生成", "音频服务配置",
                "视频服务配置", "数字人视频服务", "视频剪辑配置"]
EXPECT_HEADS = ["文案与标题服务", "音视频服务", "本地渲染与剪辑"]

chk("C1 6 主题 + 移动端全部渲染", len(pages) == 7)
chk("C2 4.0 页头原文保留", all(d["hasTitle"] and d["hasAutoSave"] for d in pages))
chk("C3 三段分组标题齐全", all(d["heads"] == EXPECT_HEADS for d in pages),
    str(pages[0]["heads"]) if pages else "")
chk("C4 六张卡逐字未动", all(d["cards"] == EXPECT_CARDS for d in pages),
    str(pages[0]["cards"]) if pages else "")
chk("C5 方向层渲染云端版/本地版", all(len(d["dirNames"]) == 2 and
    "云端版" in d["dirNames"][0] and "本地版" in d["dirNames"][1] for d in pages),
    str(pages[0]["dirNames"]) if pages else "")
chk("C6 方向层含阿里百炼与 qwen-plus 真值",
    all(any("阿里百炼" in r for r in d["dirRows"]) and
        any("qwen-plus" in r for r in d["dirRows"]) for d in pages))
chk("C7 方向层含成本真值 ¥0.11~0.24 与 ¥0",
    all(any("0.11~0.24" in r for r in d["dirRows"]) and
        any("¥0" in r for r in d["dirRows"]) for d in pages))
chk("C8 底部如实标注发行态与恒本地边界",
    all("发行态" in d["foot"] and "恒本地" in d["foot"] for d in pages),
    pages[0]["foot"][:120] if pages else "")
# C9 源码级硬判据：改动前后 6 张卡去缩进后逐字一致 + 两个函数一致 + 控件标签数相等
def src_zero_change():
    import re
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    bk = root / "工程底座" / "模型配置页分层设计备份_20261201_094345" / \
         "ai-video-agent" / "webapp" / "src" / "pages" / "ModelsPage.vue"
    nw = root / "ai-video-agent" / "webapp" / "src" / "pages" / "ModelsPage.vue"
    if not bk.exists():
        return False, "backup not found"
    a = bk.read_text(encoding="utf-8")
    b = nw.read_text(encoding="utf-8")
    cs = lambda t: re.findall(r'<section class="card u-card">.*?</section>', t, re.S)
    norm = lambda s: "\n".join(l.strip() for l in s.strip().splitlines())
    ca, cb = cs(a), cs(b)
    if len(ca) != 6 or len(cb) != 6:
        return False, "card count %d/%d" % (len(ca), len(cb))
    if any(norm(x) != norm(y) for x, y in zip(ca, cb)):
        return False, "card body changed"
    blk = lambda t, s, e: t[t.find(s):t.find(e, t.find(s))]
    if blk(a, "async function save()", "async function toggleVideo") != \
       blk(b, "async function save()", "async function toggleVideo"):
        return False, "save() changed"
    if blk(a, "async function toggleVideo", "</script>") != \
       blk(b, "async function toggleVideo", "</script>"):
        return False, "toggleVideo() changed"
    cnt = lambda t: sum("".join(cs(t)).count(k) for k in ("<input", "<select", "<button"))
    if cnt(a) != cnt(b):
        return False, "control count %d/%d" % (cnt(a), cnt(b))
    return True, "cards 6/6 verbatim (indent only), save/toggle identical, controls %d=%d" % (cnt(a), cnt(b))


_zc, _zd = src_zero_change()
chk("C9 源码级零删改（六卡逐字 + 两函数 + 控件数）", _zc, _zd)
chk("C9b 运行态 7 视口控件数一致", len(set(d["controls"] for d in pages)) == 1,
    "controls=%s" % (pages[0]["controls"] if pages else "?"))
chk("C10 全视口零横向溢出/零越界/零卡片重叠",
    all(d["overflowX"] == 0 and d["badCount"] == 0 and d["overlap"] == 0 for d in pages))
chk("C11 桌面双列 / 移动端单列方向卡",
    all(len(d["dirRects"]) == 2 and d["dirRects"][0]["r"] < d["dirRects"][1]["l"]
        for d in pages if d["tag"] in THEMES) and
    all(len(d["dirRects"]) == 2 and abs(d["dirRects"][0]["l"] - d["dirRects"][1]["l"]) < 4
        for d in pages if d["tag"] == "mobile375"))
chk("C12 无 pageerror / console.error", len(errors) == 0, str(errors[:3]))

ok = sum(1 for c in report["checks"] if c["ok"])
report["summary"] = {"passed": ok, "total": len(report["checks"]), "errors": len(errors)}
(OUT / "models_probe_report.json").write_text(
    json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
print("\n=== SUMMARY %d/%d PASS ===" % (ok, len(report["checks"])))
sys.exit(0 if ok == len(report["checks"]) else 1)
