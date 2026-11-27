import asyncio
import pathlib
from playwright.async_api import async_playwright

HTML = pathlib.Path(r"C:\Users\43594\Desktop\5.产品\5.8爆款口播智能体\爆款素材播放器.html")
SHOT = r"C:\Users\43594\AppData\Local\Temp\player_check.png"
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"


async def main():
    async with async_playwright() as p:
        kw = {"headless": True, "args": ["--autoplay-policy=no-user-gesture-required"]}
        if pathlib.Path(EDGE).exists():
            kw["executable_path"] = EDGE
        b = await p.chromium.launch(**kw)
        page = await b.new_page(viewport={"width": 1280, "height": 760})
        errs = []
        page.on("pageerror", lambda e: errs.append("PAGEERROR " + str(e)))
        page.on("console", lambda m: errs.append("CONSOLE " + m.text) if m.type == "error" else None)
        await page.goto(HTML.as_uri())
        await page.wait_for_timeout(2200)

        geom = await page.evaluate("""() => {
          const s = document.getElementById('stage').getBoundingClientRect();
          const b = document.getElementById('bigplay').getBoundingClientRect();
          return {stage:[s.left,s.top,s.width,s.height],
                  big:[b.left,b.top,b.width,b.height],
                  dx:Math.abs((b.left+b.width/2)-(s.left+s.width/2)),
                  dy:Math.abs((b.top+b.height/2)-(s.top+s.height/2))};
        }""")
        print("CENTER_DELTA", round(geom["dx"], 1), round(geom["dy"], 1))
        await page.screenshot(path=SHOT)

        # 播放
        await page.click("#playbtn")
        await page.wait_for_timeout(1600)
        play = await page.evaluate("""() => ({paused:document.getElementById('v').paused,
                                              t:document.getElementById('v').currentTime,
                                              cur:document.getElementById('cur').textContent})""")
        print("AFTER_PLAY", play)

        # 列表切到第 2 个
        await page.click(".item:nth-child(2)")
        await page.wait_for_timeout(1200)
        sw = await page.evaluate("""() => ({src:document.getElementById('v').currentSrc.split('/').pop(),
                                            title:document.getElementById('stageTitle').textContent,
                                            active:document.querySelectorAll('.item.active').length})""")
        print("AFTER_SWITCH", sw)
        print("ERRORS", errs[:8] if errs else "none")
        await b.close()


asyncio.run(main())
