# -*- coding: utf-8 -*-
"""ADR-0077 before-evidence: asset grid + preview, read-only product behavior."""
import json
import urllib.request
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(r"C:\Users\43594\Desktop\5.产品\5.8爆款口播智能体")
EVID = ROOT / "工程底座" / "验证证据_ADR0077"
EVID.mkdir(parents=True, exist_ok=True)
BASE = "http://127.0.0.1:8765"


def login_token():
    body = json.dumps({"username": "review_v9",
                       "password": "ReviewV9!2026"}).encode()
    r = urllib.request.Request(BASE + "/api/auth/login-account", data=body,
                               method="POST",
                               headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=10).read())["token"]


GRID_JS = """() => {
  const cards = [...document.querySelectorAll('.acard')];
  return cards.slice(0, 12).map(c => {
    const shot = c.querySelector('.ashot');
    const im = c.querySelector('.ashot img');
    const vd = c.querySelector('.ashot video');
    const cs = shot ? getComputedStyle(shot) : null;
    const r = shot ? shot.getBoundingClientRect() : null;
    return {
      name: (c.querySelector('.aname') || {}).textContent || '',
      sub: (c.querySelector('.asub') || {}).textContent || '',
      shotAR: cs ? cs.aspectRatio : null,
      shotW: r ? Math.round(r.width) : null,
      shotH: r ? Math.round(r.height) : null,
      natural: im ? [im.naturalWidth, im.naturalHeight]
               : (vd ? [vd.videoWidth, vd.videoHeight] : null),
      objFit: im ? getComputedStyle(im).objectFit
              : (vd ? getComputedStyle(vd).objectFit : null),
      tag: im ? 'img' : (vd ? 'video' : 'other')
    };
  });
}"""

PREVIEW_JS = """() => {
  const im = document.querySelector('.pv-stage > img');
  const mp = document.querySelector('.pv-stage .mp-frame');
  const stage = document.querySelector('.pv-stage');
  const r = im ? im.getBoundingClientRect() : null;
  const sr = stage ? stage.getBoundingClientRect() : null;
  return {
    hasImg: !!im,
    natural: im ? [im.naturalWidth, im.naturalHeight] : null,
    shown: r ? [Math.round(r.width), Math.round(r.height)] : null,
    stage: sr ? [Math.round(sr.width), Math.round(sr.height)] : null,
    objFit: im ? getComputedStyle(im).objectFit : null,
    maxH: im ? getComputedStyle(im).maxHeight : null,
    mpAR: mp ? getComputedStyle(mp).aspectRatio : null,
    orientationText: (() => {
      const dl = [...document.querySelectorAll('.pv-meta dl > div')];
      const d = dl.find(x => (x.querySelector('dt')||{}).textContent === '方向');
      return d ? (d.querySelector('dd')||{}).textContent : null;
    })()
  };
}"""


def main():
    token = login_token()
    report = {"base": BASE, "grid": [], "preview": None, "shots": []}
    with sync_playwright() as p:
        try:
            b = p.chromium.launch(channel="msedge", headless=True)
        except Exception:
            b = p.chromium.launch(headless=True)
        pg = b.new_page(viewport={"width": 1440, "height": 1000})
        pg.goto(BASE + "/?token=" + token + "#/assets",
                wait_until="domcontentloaded", timeout=25000)
        pg.wait_for_timeout(2800)
        report["login_ok"] = "/login" not in pg.url
        report["grid"] = pg.evaluate(GRID_JS)
        g = EVID / "before_grid.png"
        pg.screenshot(path=str(g), full_page=True)
        report["shots"].append(g.name)

        # click first image card (png) to open preview
        cards = pg.locator(".acard")
        n = cards.count()
        target = None
        for i in range(n):
            if cards.nth(i).locator(".ashot img").count():
                target = i
                break
        if target is not None:
            cards.nth(target).click()
            pg.wait_for_timeout(1600)
            report["preview"] = pg.evaluate(PREVIEW_JS)
            pv = EVID / "before_preview.png"
            pg.screenshot(path=str(pv), full_page=True)
            report["shots"].append(pv.name)
        b.close()
    (EVID / "before_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2)[:4000])


if __name__ == "__main__":
    main()
