import asyncio, json, time, urllib.request
from playwright.async_api import async_playwright

PORT = 9222
SHOT = r"C:\Users\43594\WorkBuddy\spaces\2026_11_26_13-20-38\real_instance_shot.png"


def wait_cdp(timeout=75):
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json/version", timeout=2) as r:
                return json.load(r)
        except Exception:
            time.sleep(1)
    return None


async def main():
    v = wait_cdp()
    print("CDP_VERSION", (v or {}).get("Browser", "TIMEOUT"), flush=True)
    if not v:
        return
    async with async_playwright() as p:
        b = await p.chromium.connect_over_cdp(f"http://127.0.0.1:{PORT}")
        ctx = b.contexts[0]
        page = ctx.pages[0]
        print("PAGE_COUNT", len(ctx.pages), flush=True)
        print("TITLE", await page.title(), flush=True)
        errs = []
        page.on("pageerror", lambda e: errs.append(str(e)))
        await page.wait_for_timeout(1500)
        dom = await page.evaluate("""() => {
          const v = document.getElementById('v');
          const tb = document.querySelector('.titlebar');
          return {
            ready: v.readyState, dur: Math.round(v.duration*100)/100,
            w: v.videoWidth, h: v.videoHeight,
            poster: (v.poster||'').split('/').pop(),
            items: document.querySelectorAll('.item').length,
            acts: [...document.querySelectorAll('[data-act]')].map(e=>e.dataset.act),
            titlebar_h: tb ? Math.round(tb.getBoundingClientRect().height) : null,
            stageTitle: (document.getElementById('stageTitle')||{}).textContent
          };
        }""")
        print("DOM", json.dumps(dom, ensure_ascii=False), flush=True)
        await page.screenshot(path=SHOT)
        print("SHOT", SHOT, flush=True)
        try:
            await page.click("#playbtn", timeout=3000)
        except Exception:
            await page.evaluate("document.getElementById('v').play().catch(()=>{})")
        await page.wait_for_timeout(2200)
        play = await page.evaluate("""() => ({paused: document.getElementById('v').paused,
                                              t: Math.round(document.getElementById('v').currentTime*100)/100,
                                              cur: (document.getElementById('cur')||{}).textContent})""")
        print("AFTER_PLAY", json.dumps(play, ensure_ascii=False), flush=True)
        print("ERRORS", errs if errs else "none", flush=True)


asyncio.run(main())
