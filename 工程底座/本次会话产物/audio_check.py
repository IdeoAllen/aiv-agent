import asyncio
import json
import pathlib
from playwright.async_api import async_playwright

HTML = pathlib.Path(r"C:\Users\43594\Desktop\5.产品\5.8爆款口播智能体\爆款素材播放器.html")
MP3 = pathlib.Path(r"C:\Users\43594\WorkBuddy\spaces\2026_11_26_13-20-38\codec_test.mp3")
SHOT = r"C:\Users\43594\AppData\Local\Temp\audio_check.png"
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
        await page.goto(HTML.as_uri())
        await page.wait_for_timeout(2200)

        base = await page.evaluate("""() => {
          const v = document.getElementById('v');
          return {
            ready: v.readyState,
            dur: document.getElementById('dur').textContent,
            poster: v.poster ? v.poster.split('/').pop() : null,
            items: document.querySelectorAll('.playlist .item').length,
            audioMode: document.getElementById('stage').classList.contains('audio-mode')
          };
        }""")

        res = await page.evaluate("""async (u) => {
          list.push({title:'测试 MP3 · codec_test', sub:'本地拖入 · 0.3 MB', name:'codec_test.mp3',
                     src:u, cover:'', dur:'--:--', star:false, url:u});
          load(list.length-1, true);
          await new Promise(r => setTimeout(r, 1800));
          const v = document.getElementById('v');
          return {
            audioMode: document.getElementById('stage').classList.contains('audio-mode'),
            acTitle: document.getElementById('acTitle').textContent,
            acSub: document.getElementById('acSub').textContent,
            dur: document.getElementById('dur').textContent,
            listDur: list[list.length-1].dur,
            vw: v.videoWidth,
            t: +v.currentTime.toFixed(2),
            paused: v.paused,
            filename: document.getElementById('filename').textContent,
            ready: v.readyState
          };
        }""", MP3.as_uri())

        await page.screenshot(path=SHOT)
        print(json.dumps({"base": base, "mp3": res, "errors": errs}, ensure_ascii=False, indent=2))
        await b.close()


asyncio.run(main())
