# -*- coding: utf-8 -*-
"""ADR-0078 read-only probe: measure the clip-template tiles as served on 8765.

No product code or data is modified. Outputs a JSON report + full-page shot.
Usage: python _adr0078_probe.py <tag>   e.g. before / after
"""
import json
import sys
import urllib.request
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(r"C:\Users\43594\Desktop\5.产品\5.8爆款口播智能体")
EVID = ROOT / "工程底座" / "验证证据_ADR0078"
EVID.mkdir(parents=True, exist_ok=True)
BASE = "http://127.0.0.1:8765"
TAG = sys.argv[1] if len(sys.argv) > 1 else "probe"


def api(path):
    return json.loads(urllib.request.urlopen(BASE + path, timeout=10).read())


def login_token():
    body = json.dumps({"username": "review_v9",
                       "password": "ReviewV9!2026"}).encode()
    r = urllib.request.Request(BASE + "/api/auth/login-account", data=body,
                               method="POST",
                               headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=10).read())["token"]


MEASURE = """() => {
  const shots = [...document.querySelectorAll('.tpl-shot')];
  return {
    page: {url: location.href, scrollW: document.documentElement.scrollWidth,
           clientW: document.documentElement.clientWidth},
    grid: (() => { const g = document.querySelector('.tpl-grid');
      if (!g) return null; const s = getComputedStyle(g);
      return {cols: s.gridTemplateColumns, alignItems: s.alignItems,
              rect: g.getBoundingClientRect().toJSON()}; })(),
    tiles: shots.map(sh => {
      const v = sh.querySelector('video');
      const s = getComputedStyle(sh);
      const vs = v ? getComputedStyle(v) : null;
      const r = sh.getBoundingClientRect();
      const card = sh.closest('.tpl-card');
      return {
        rect: {w: +r.width.toFixed(1), h: +r.height.toFixed(1),
               ratio: +(r.width / r.height).toFixed(4)},
        aspectRatio: s.aspectRatio,
        inlineAspect: sh.style.aspectRatio || '',
        video: v ? {src: v.getAttribute('src'),
                    naturalW: v.videoWidth, naturalH: v.videoHeight,
                    naturalRatio: v.videoWidth && v.videoHeight
                      ? +(v.videoWidth / v.videoHeight).toFixed(4) : null,
                    objectFit: vs.objectFit, controls: v.hasAttribute('controls'),
                    readyState: v.readyState} : null,
        card: card ? {w: +card.getBoundingClientRect().width.toFixed(1),
                      h: +card.getBoundingClientRect().height.toFixed(1)} : null
      };
    }),
    mediaFiles: [...document.querySelectorAll('.tpl-shot video')]
      .map(v => v.getAttribute('src'))
  };
}"""


def main():
    projs = api("/api/projects")
    items = projs.get("items", []) if isinstance(projs, dict) else projs
    pid = (items[0].get("id") if items else "") or ""
    token = login_token()
    out = {"base": BASE, "project_id": pid, "tag": TAG}

    with sync_playwright() as p:
        try:
            b = p.chromium.launch(channel="msedge", headless=True)
        except Exception:
            b = p.chromium.launch(headless=True)
        pg = b.new_page(viewport={"width": 1440, "height": 900})
        pg.goto(BASE + "/?token=" + token, wait_until="domcontentloaded", timeout=20000)
        pg.wait_for_timeout(1200)
        pg.goto(f"{BASE}/#/project/{pid}/step/4", wait_until="domcontentloaded", timeout=25000)
        pg.wait_for_timeout(2800)
        out["login_ok"] = "/login" not in pg.url
        out["measure"] = pg.evaluate(MEASURE)
        shot = EVID / f"{TAG}_step4_desk1440.png"
        pg.screenshot(path=str(shot), full_page=True)
        out["screenshot"] = shot.name

        pm = b.new_page(viewport={"width": 375, "height": 812},
                        device_scale_factor=2, is_mobile=True, has_touch=True)
        pm.goto(BASE + "/?token=" + token, wait_until="domcontentloaded", timeout=20000)
        pm.wait_for_timeout(1000)
        pm.goto(f"{BASE}/#/project/{pid}/step/4", wait_until="domcontentloaded", timeout=25000)
        pm.wait_for_timeout(2500)
        out["mobile"] = pm.evaluate(MEASURE)
        mshot = EVID / f"{TAG}_step4_phone375.png"
        pm.screenshot(path=str(mshot), full_page=True)
        out["mobile_screenshot"] = mshot.name
        b.close()

    (EVID / f"{TAG}_report.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"tag": TAG, "login_ok": out["login_ok"],
                      "grid": out["measure"]["grid"],
                      "tiles": out["measure"]["tiles"]}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
