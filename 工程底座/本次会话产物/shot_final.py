# -*- coding: utf-8 -*-
"""最终验证：多页面 × 窄视口，检查重叠 / 横向溢出 / JS 错误。"""
import os, json, urllib.request
from playwright.sync_api import sync_playwright

OUT = r"C:\Users\43594\Desktop\5.产品\5.8爆款口播智能体\工程底座\移动端修复验证"
PID = "94569b4c-fd37-461d-8cf9-b150d773d45c"

req = urllib.request.Request(
    "http://127.0.0.1:8766/api/auth/login-account",
    data=json.dumps({"username": "review_v9", "password": "ReviewV9!2026"}).encode(),
    headers={"Content-Type": "application/json"},
)
TOKEN = json.load(urllib.request.urlopen(req, timeout=10))["token"]
BASE = f"http://127.0.0.1:8766/?token={TOKEN}#"

PAGES = [
    ("step1", f"/project/{PID}/step/1"),
    ("step5", f"/project/{PID}/step/5"),
    ("home", "/"),
    ("settings", "/settings"),
]

PROBE = """() => {
  const r=e=>{if(!e)return null;const b=e.getBoundingClientRect();return {y:Math.round(b.y),h:Math.round(b.height),sh:e.scrollHeight,ch:e.clientHeight};};
  const cards=[...document.querySelectorAll('.u-card')].map(r);
  const overlaps=[];
  for(let i=0;i<cards.length;i++)for(let j=i+1;j<cards.length;j++){
    const a=cards[i],b=cards[j];
    if(a.y < b.y+b.h && b.y < a.y+a.h) overlaps.push([i,j,a.y,a.y+a.h,b.y,b.y+b.h]);
  }
  const body=document.querySelector('.body');
  const sb=document.querySelector('.statusbar');
  return {
    viewport:[innerWidth,innerHeight],
    docScrollWidth:document.documentElement.scrollWidth,
    horizontalOverflow:document.documentElement.scrollWidth>innerWidth,
    body:r(body), statusbar:r(sb),
    cards, cardOverlaps:overlaps,
    canvas:r(document.querySelector('.canvas')),
    themeButtons:document.querySelectorAll('.theme-grid button, .theme-opt').length
  };
}"""

with sync_playwright() as p:
    browser = p.chromium.launch(channel="msedge", headless=True)
    for name, hashpath in PAGES:
        for w, h in ([(590, 1250)] if name == "step1" else []) + [(390, 844)]:
            ctx = browser.new_context(viewport={"width": w, "height": h})
            page = ctx.new_page()
            errs = []
            page.on("pageerror", lambda e: errs.append(str(e)))
            page.goto(BASE + hashpath, wait_until="networkidle", timeout=30000)
            page.wait_for_timeout(900)
            d = page.evaluate(PROBE)
            shot = os.path.join(OUT, f"final_{name}_w{w}.png")
            page.screenshot(path=shot)
            print(f"\n=== final {name} w{w} ===")
            print(json.dumps({
                "viewport": d["viewport"],
                "horizontalOverflow": d["horizontalOverflow"],
                "docScrollWidth": d["docScrollWidth"],
                "body": d["body"],
                "statusbar": d["statusbar"],
                "cards": d["cards"],
                "cardOverlaps": d["cardOverlaps"],
                "canvas": d["canvas"],
                "pageerrors": errs[:2],
            }, ensure_ascii=False))
            ctx.close()
    browser.close()
print("\n输出目录:", OUT)
