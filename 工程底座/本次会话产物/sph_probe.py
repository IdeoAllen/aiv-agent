import asyncio, sys
from playwright.async_api import async_playwright

URL = "https://channels.weixin.qq.com/finder-preview/pages/sph?id=A9gbYJNeyH"
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
UA_MOBILE = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148 MicroMessenger/8.0.49(0x18003128) NetType/WIFI Language/zh_CN"
UA_PC = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"

async def run(ua, label, mobile):
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path=EDGE, headless=True, args=["--no-sandbox"])
        ctx = await b.new_context(user_agent=ua, viewport={"width": 390, "height": 844}, is_mobile=mobile, has_touch=mobile)
        page = await ctx.new_page()
        hits = []
        def on_resp(r):
            u = r.url
            if any(k in u.lower() for k in ["video", "feed", "api", "cgi", "sph", "preview", "finder"]):
                hits.append((r.status, u))
        page.on("response", on_resp)
        page.on("console", lambda m: print("CONSOLE:", m.type, m.text[:200]) if m.type == "error" else None)
        try:
            await page.goto(URL, wait_until="networkidle", timeout=40000)
        except Exception as e:
            print("goto err:", e)
        await page.wait_for_timeout(4000)
        print("===", label, "===")
        for s, u in hits:
            print(s, u[:400])
        print("--- video tags ---")
        try:
            vs = await page.eval_on_selector_all("video", "els => els.map(e => ({src:e.src, cur:e.currentSrc, html:e.outerHTML.slice(0,400)}))")
            print(vs)
        except Exception as e:
            print("video err", e)
        txt = await page.content()
        print("HTML len:", len(txt))
        print(txt[:800])
        await b.close()

if __name__ == "__main__":
    which = sys.argv[1] if len(sys.argv) > 1 else "mobile"
    if which == "mobile":
        asyncio.run(run(UA_MOBILE, "mobile-wechat", True))
    else:
        asyncio.run(run(UA_PC, "pc", False))
