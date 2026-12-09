# -*- coding: utf-8 -*-
"""ADR-0077 after-evidence: real aspect ratios in grid + preview, 1440 / 375."""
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
  return cards.map(c => {
    const shot = c.querySelector('.ashot');
    const im = c.querySelector('.ashot img');
    const vd = c.querySelector('.ashot video');
    const cs = shot ? getComputedStyle(shot) : null;
    const r = shot ? shot.getBoundingClientRect() : null;
    const nat = im ? [im.naturalWidth, im.naturalHeight]
               : (vd ? [vd.videoWidth, vd.videoHeight] : null);
    let expected = null, err = null;
    if (r && nat && nat[0] && nat[1]) {
      expected = Math.round(r.width * nat[1] / nat[0]);
      err = Math.abs(expected - Math.round(r.height));
    }
    return {
      name: (c.querySelector('.aname') || {}).textContent || '',
      sub: (c.querySelector('.asub') || {}).textContent || '',
      shotW: r ? Math.round(r.width) : null,
      shotH: r ? Math.round(r.height) : null,
      shotAR: cs ? cs.aspectRatio : null,
      natural: nat,
      expectedH: expected,
      ratioErrPx: err,
      objFit: im ? getComputedStyle(im).objectFit
              : (vd ? getComputedStyle(vd).objectFit : null),
      tag: im ? 'img' : (vd ? 'video' : 'other')
    };
  });
}"""

FILTER_JS = """() => {
  const out = {};
  document.querySelectorAll('.fchip').forEach(b => {
    const t = b.textContent.trim();
    const i = b.querySelector('i');
    out[t.replace(/\\d+$/, '').trim()] = i ? i.textContent.trim() : null;
  });
  return out;
}"""

PREVIEW_JS = """() => {
  const pv = document.querySelector('.pv');
  const im = document.querySelector('.pv-stage > img');
  const stage = document.querySelector('.pv-stage');
  const r = im ? im.getBoundingClientRect() : null;
  const sr = stage ? stage.getBoundingClientRect() : null;
  const dl = [...document.querySelectorAll('.pv-meta dl > div')];
  const d = dl.find(x => (x.querySelector('dt')||{}).textContent === '方向');
  return {
    pvPort: pv ? pv.classList.contains('pv-port') : null,
    pvWidth: pv ? Math.round(pv.getBoundingClientRect().width) : null,
    natural: im ? [im.naturalWidth, im.naturalHeight] : null,
    shown: r ? [Math.round(r.width), Math.round(r.height)] : null,
    stage: sr ? [Math.round(sr.width), Math.round(sr.height)] : null,
    inlineAR: im ? im.style.aspectRatio : null,
    objFit: im ? getComputedStyle(im).objectFit : null,
    orientationText: d ? (d.querySelector('dd')||{}).textContent : null
  };
}"""

OVERFLOW_JS = """() => ({
  docW: document.documentElement.scrollWidth,
  winW: window.innerWidth,
  overflow: document.documentElement.scrollWidth - window.innerWidth
})"""


def main():
    token = login_token()
    report = {"base": BASE, "viewports": {}, "checks": {}}
    with sync_playwright() as p:
        try:
            b = p.chromium.launch(channel="msedge", headless=True)
        except Exception:
            b = p.chromium.launch(headless=True)

        for tag, vw, vh in (("desk1440", 1440, 1000), ("phone375", 375, 812)):
            pg = b.new_page(viewport={"width": vw, "height": vh})
            pg.goto(BASE + "/?token=" + token + "#/assets",
                    wait_until="domcontentloaded", timeout=25000)
            pg.wait_for_timeout(3500)
            grid = pg.evaluate(GRID_JS)
            filters = pg.evaluate(FILTER_JS)
            ov = pg.evaluate(OVERFLOW_JS)
            shot = EVID / f"after_{tag}_grid.png"
            pg.screenshot(path=str(shot), full_page=True)

            vp = {"grid": grid, "filters": filters, "overflow": ov,
                  "shot": shot.name, "preview": None}
            # open preview of first portrait image card
            cards = pg.locator(".acard")
            for i in range(cards.count()):
                if cards.nth(i).locator(".ashot img").count():
                    cards.nth(i).click()
                    pg.wait_for_timeout(1500)
                    vp["preview"] = pg.evaluate(PREVIEW_JS)
                    pvshot = EVID / f"after_{tag}_preview.png"
                    pg.screenshot(path=str(pvshot), full_page=True)
                    vp["preview_shot"] = pvshot.name
                    break
            report["viewports"][tag] = vp
            pg.close()

        # ---- checks ----
        d = report["viewports"]["desk1440"]
        imgs = [x for x in d["grid"] if x["tag"] in ("img", "video") and x["natural"]]
        report["checks"]["media_cards"] = len(imgs)
        report["checks"]["ratio_ok"] = sum(
            1 for x in imgs if x["ratioErrPx"] is not None and x["ratioErrPx"] <= 2)
        report["checks"]["ratio_bad"] = [
            x["name"] for x in imgs
            if x["ratioErrPx"] is not None and x["ratioErrPx"] > 2]
        report["checks"]["all_contain"] = all(
            x["objFit"] == "contain" for x in imgs)
        report["checks"]["no_fixed_4_3"] = all(
            x["shotAR"] != "4 / 3" for x in d["grid"])
        report["checks"]["portrait_filter_count"] = d["filters"].get("竖屏")
        report["checks"]["portrait_sub_shown"] = sum(
            1 for x in d["grid"] if "竖屏" in x["sub"])
        report["checks"]["portrait_natural_shown"] = sum(
            1 for x in imgs if x["natural"] and x["natural"][1] >= x["natural"][0])
        pv = d["preview"] or {}
        report["checks"]["preview_port_class"] = pv.get("pvPort")
        report["checks"]["preview_orientation_true"] = (
            "544" in (pv.get("orientationText") or "")
            and "竖屏" in (pv.get("orientationText") or ""))
        report["checks"]["preview_fills_stage"] = (
            pv.get("shown") and pv.get("stage")
            and abs(pv["shown"][0] - pv["stage"][0]) <= 4)
        m = report["viewports"]["phone375"]
        report["checks"]["mobile_overflow"] = m["overflow"]["overflow"]
        report["checks"]["mobile_media_cards"] = len(
            [x for x in m["grid"] if x["tag"] in ("img", "video")])
        b.close()

    (EVID / "after_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report["checks"], ensure_ascii=False, indent=2))
    print("\n--- desk grid sample ---")
    for x in d["grid"][:8]:
        print(" ", x["name"][:24], x["natural"], "shot",
              (x["shotW"], x["shotH"]), "exp", x["expectedH"],
              "err", x["ratioErrPx"], x["objFit"], x["sub"])
    print("\n--- filters ---", d["filters"])
    print("--- preview ---", json.dumps(d["preview"], ensure_ascii=False))


if __name__ == "__main__":
    main()
