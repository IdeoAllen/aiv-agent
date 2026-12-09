# -*- coding: utf-8 -*-
"""ADR-0074: capture a same-viewport (768x1024, paper theme) AFTER screenshot
so it can be compared 1:1 with ADR-0070 baseline tablet768_05_models.png."""
from __future__ import annotations
import re
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "工程底座" / "验证证据_ADR0074" / "修后" / "tablet768.png"
BASE = "http://127.0.0.1:8765"


def launch(p):
    last = None
    for kw in ({"channel": "msedge"}, {"channel": "chrome"}, {}):
        try:
            return p.chromium.launch(headless=True, **kw)
        except Exception as e:
            last = e
    raise last


with sync_playwright() as p:
    b = launch(p)
    ctx = b.new_context(viewport={"width": 768, "height": 1024}, device_scale_factor=2)
    pg = ctx.new_page()
    pg.goto(BASE + "/#/login", wait_until="domcontentloaded", timeout=20000)
    pg.wait_for_timeout(500)
    pg.locator("input[type='text']").first.fill("review_v9")
    pg.locator("input[type='password']").first.fill("ReviewV9!2026")
    pg.get_by_role("button", name=re.compile("登录并验证授权")).first.click()
    pg.wait_for_timeout(2200)
    pg.evaluate("() => { document.documentElement.dataset.theme = 'paper'; }")
    pg.goto(BASE + "/#/models", wait_until="domcontentloaded", timeout=20000)
    pg.wait_for_timeout(800)
    pg.screenshot(path=str(OUT), full_page=True)
    ctx.close()
    b.close()
print("saved", OUT)
