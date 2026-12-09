"""ADR-0070 mobile viewport probe.

Read-only against the running 8765 UI: real mobile viewports, per-route
screenshots + horizontal overflow / out-of-viewport elements / step-statusbar
button geometry / canvas child overlap data. No product code is modified.

usage: python _adr0070_mobile_probe.py <output_dir> [project_id]
"""
import json
import re
import sys
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = "http://10.2.239.57:8766"
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("mobile_baseline")
OUT.mkdir(parents=True, exist_ok=True)

VIEWPORTS = [
    ("phone375", 375, 812),
    ("phone390", 390, 844),
    ("tablet768", 768, 1024),
]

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
    if (r.right > vw + 2 || r.left < -2) {
      bad.push({tag: el.tagName.toLowerCase(),
                cls: String(el.className || '').slice(0, 70),
                l: Math.round(r.left), r: Math.round(r.right), w: Math.round(r.width)});
    }
  });
  const bar = document.querySelector('.step-statusbar');
  let barInfo = null;
  if (bar) {
    const btns = [...bar.querySelectorAll('button')]
      .filter(b => getComputedStyle(b).display !== 'none');
    const rects = btns.map(b => {
      const q = b.getBoundingClientRect();
      return {t: b.innerText.trim().slice(0, 24),
              l: Math.round(q.left), r: Math.round(q.right),
              w: Math.round(q.width)};
    });
    let clash = 0;
    for (let i = 0; i < rects.length; i++)
      for (let j = i + 1; j < rects.length; j++)
        if (Math.min(rects[i].r, rects[j].r) - Math.max(rects[i].l, rects[j].l) > 2) clash++;
    const br = bar.getBoundingClientRect();
    barInfo = {h: Math.round(br.height), l: Math.round(br.left),
               r: Math.round(br.right), clash, btns: rects};
  }
  const cards = [...document.querySelectorAll('.canvas > *')]
    .filter(e => e.getBoundingClientRect().height > 4);
  const overlaps = [];
  for (let i = 0; i < cards.length; i++)
    for (let j = i + 1; j < cards.length; j++) {
      const a = cards[i].getBoundingClientRect(), b = cards[j].getBoundingClientRect();
      const ox = Math.min(a.right, b.right) - Math.max(a.left, b.left);
      const oy = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
      if (ox > 4 && oy > 4) overlaps.push([i, j, Math.round(ox), Math.round(oy)]);
    }
  return {vw, overflowX, scrollW: de.scrollWidth, clientW: de.clientWidth,
          bad: bad.slice(0, 15), badCount: bad.length,
          barInfo, overlaps: overlaps.slice(0, 8), overlapCount: overlaps.length,
          bodyLen: document.body.innerText.length};
}"""


def launch(p):
    last = None
    for kw in ({"channel": "msedge"}, {"channel": "chrome"}, {}):
        try:
            return p.chromium.launch(headless=True, **kw)
        except Exception as e:
            last = e
    raise last


def pid():
    if len(sys.argv) > 2:
        return sys.argv[2]
    try:
        with urllib.request.urlopen(BASE + "/api/projects", timeout=8) as r:
            d = json.load(r)
        items = d.get("items") or []
        return items[0]["id"] if items else ""
    except Exception:
        return ""


PID = pid()
ROUTES = ["", "assets", "voices", "avatars", "models", "history", "settings"]
if PID:
    ROUTES += ["project/%s/step/%d" % (PID, i) for i in range(1, 7)]

report = {"base": BASE, "project_id": PID, "viewports": [], "errors": []}
errors = []

with sync_playwright() as p:
    b = launch(p)
    for tag, w, h in VIEWPORTS:
        ctx = b.new_context(viewport={"width": w, "height": h},
                            device_scale_factor=2, is_mobile=True, has_touch=True)
        pg = ctx.new_page()
        pg.on("pageerror", lambda e, t=tag: errors.append("%s pageerror: %s" % (t, e)))
        pg.on("console", lambda m, t=tag: errors.append("%s console.error: %s" % (t, m.text))
              if m.type == "error" else None)

        # login page (pre-auth) screenshot + geometry
        try:
            pg.goto(BASE + "/#/login", wait_until="domcontentloaded", timeout=20000)
            pg.wait_for_timeout(700)
            pg.screenshot(path=str(OUT / ("%s_00_login.png" % tag)))
            d = pg.evaluate(JS)
            report["viewports"].append({"tag": tag, "w": w, "h": h,
                                        "route": "login", **d})
        except Exception as e:
            errors.append("%s login: %s" % (tag, e))

        # authenticate
        try:
            pg.goto(BASE + "/#/login", wait_until="domcontentloaded", timeout=20000)
            pg.wait_for_timeout(400)
            pg.locator("input[type='text']").first.fill("review_v9")
            pg.locator("input[type='password']").first.fill("ReviewV9!2026")
            pg.get_by_role("button", name=re.compile("登录并验证授权")).first.click()
            pg.wait_for_timeout(2200)
        except Exception as e:
            errors.append("%s auth: %s" % (tag, e))

        for idx, r in enumerate(ROUTES):
            name = "%s_%02d_%s" % (tag, idx + 1, (r or "home").replace("/", "_"))
            try:
                pg.goto(BASE + "/#/" + r, wait_until="domcontentloaded", timeout=20000)
                pg.wait_for_timeout(650)
                pg.screenshot(path=str(OUT / (name + ".png")))
                d = pg.evaluate(JS)
                report["viewports"].append({"tag": tag, "w": w, "h": h,
                                            "route": r or "home", "shot": name + ".png", **d})
            except Exception as e:
                errors.append("%s %s: %s" % (tag, r or "home", e))
        ctx.close()
    b.close()

report["errors"] = errors
(OUT / "mobile_report.json").write_text(
    json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

rows = report["viewports"]
issues = [x for x in rows if x["overflowX"] > 0 or x["badCount"] > 0
          or x["overlapCount"] > 0 or (x.get("barInfo") or {}).get("clash", 0) > 0]
print("viewports=%d pages=%d issues=%d errors=%d" % (
    len(VIEWPORTS), len(rows), len(issues), len(errors)))
for x in issues:
    bi = x.get("barInfo") or {}
    print("  [%s %s] overflowX=%d bad=%d overlap=%d barClash=%s bar=%s" % (
        x["tag"], x["route"], x["overflowX"], x["badCount"], x["overlapCount"],
        bi.get("clash"), json.dumps(bi.get("btns", []), ensure_ascii=False)))
    for b in x["bad"][:5]:
        print("      out:", b["tag"], b["cls"], "l=%d r=%d w=%d" % (b["l"], b["r"], b["w"]))
for e in errors[:10]:
    print("  ERR", e)
print("REPORT", OUT / "mobile_report.json")
