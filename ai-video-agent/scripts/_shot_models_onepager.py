# -*- coding: utf-8 -*-
"""Render the model-inventory one-pager HTML to PNG (read-only evidence)."""
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(r"C:\Users\43594\Desktop\5.产品\5.8爆款口播智能体")
EVID = ROOT / "工程底座" / "验证证据_模型清单_20261201"
HTML = EVID / "本地与云端模型清单_一页纸.html"
PNG = EVID / "本地与云端模型清单_一页纸.png"

with sync_playwright() as p:
    try:
        b = p.chromium.launch(channel="msedge", headless=True)
    except Exception:
        b = p.chromium.launch(headless=True)
    pg = b.new_page(viewport={"width": 1480, "height": 1200}, device_scale_factor=1.5)
    pg.goto(HTML.as_uri(), wait_until="load", timeout=20000)
    pg.wait_for_timeout(500)
    pg.screenshot(path=str(PNG), full_page=True)
    print("saved", PNG, "size", pg.evaluate("() => ({w:document.documentElement.scrollWidth,h:document.documentElement.scrollHeight})"))
    b.close()
