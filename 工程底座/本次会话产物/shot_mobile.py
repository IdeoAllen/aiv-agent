# -*- coding: utf-8 -*-
"""窄视口截图验证：叙影工作台第 1 章。用法: python shot_mobile.py <标签>"""
import sys, os, json, time
from playwright.sync_api import sync_playwright

TAG = sys.argv[1] if len(sys.argv) > 1 else "shot"
OUT = r"C:\Users\43594\Desktop\5.产品\5.8爆款口播智能体\工程底座\移动端修复验证"
os.makedirs(OUT, exist_ok=True)

PID = "94569b4c-fd37-461d-8cf9-b150d773d45c"
TOKEN = "871d69462ad44caf8152bc9d5301f2c0"
URL = f"http://127.0.0.1:8766/?token={TOKEN}#/project/{PID}/step/1"

VIEWPORTS = [("w590", 590, 1250), ("w390", 390, 844)]

with sync_playwright() as p:
    try:
        browser = p.chromium.launch(channel="msedge", headless=True)
    except Exception as e:
        print("msedge 启动失败, 尝试默认 chromium:", e)
        browser = p.chromium.launch(headless=True)
    for name, w, h in VIEWPORTS:
        ctx = browser.new_context(viewport={"width": w, "height": h}, device_scale_factor=1)
        page = ctx.new_page()
        errs = []
        page.on("pageerror", lambda e: errs.append(str(e)))
        page.goto(URL, wait_until="networkidle", timeout=30000)
        page.wait_for_timeout(1200)
        # 滚动到内容中部，贴近用户截图视角
        page.evaluate("""() => { const c=document.querySelector('.canvas'); if(c) c.scrollTop = Math.min(c.scrollHeight/2, 520); }""")
        page.wait_for_timeout(300)
        vp = os.path.join(OUT, f"{TAG}_{name}_viewport.png")
        fp = os.path.join(OUT, f"{TAG}_{name}_full.png")
        page.screenshot(path=vp)
        page.screenshot(path=fp, full_page=True)

        info = page.evaluate("""() => {
          const q=s=>document.querySelector(s);
          const r=e=>{if(!e)return null;const b=e.getBoundingClientRect();return {x:Math.round(b.x),y:Math.round(b.y),w:Math.round(b.width),h:Math.round(b.height),sh:e.scrollHeight,ch:e.clientHeight};};
          const cards=[...document.querySelectorAll('.u-card')].map(r);
          const sb=q('.statusbar');
          const canvas=q('.canvas');
          return {
            viewport:[innerWidth,innerHeight],
            canvas:r(canvas), canvasScroll:canvas?canvas.scrollTop:null,
            stepPage:r(q('.step-page')), body:r(q('.body')),
            grid:r(q('.step1-grid')), statusbar:r(sb),
            cards,
            bodyScrollHeight:document.body.scrollHeight,
            rail:r(q('.rail'))
          };
        }""")
        print(f"\n=== {TAG} {name} ===")
        print(json.dumps(info, ensure_ascii=False, indent=2))
        print("pageerrors:", errs[:3])
        ctx.close()
    browser.close()
print("\n输出目录:", OUT)
