"""ADR-0021 视觉回归：应用壳层 / 工作台双视图 / 素材页 / 专业播放器 / 形象页 / 三主题。

用法：
  python scripts/shot_adr0021.py [输出目录，默认 data/visual_adr0021]
依赖：本机 18770 服务已启动、webapp 已构建、playwright + msedge 可用。
只读截图，不改任何业务数据；账号复用既有 review 账号。
"""
from __future__ import annotations

import json
import pathlib
import sys
import urllib.request

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:18770"
OUT = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "data/visual_adr0021")
OUT.mkdir(parents=True, exist_ok=True)
USER, PWD = "review_v9", "ReviewV9!2026"


def post(path: str, data: dict) -> dict:
    req = urllib.request.Request(
        BASE + path, data=json.dumps(data).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read())


def token() -> str:
    try:
        post("/api/auth/register-account",
             {"username": USER, "password": PWD, "confirm": PWD})
    except Exception:
        pass
    return post("/api/auth/login-account",
                {"username": USER, "password": PWD})["token"]


def main() -> int:
    tok = token()
    errors: list[str] = []
    with sync_playwright() as pw:
        b = pw.chromium.launch(channel="msedge")
        pg = b.new_page(viewport={"width": 1440, "height": 960}, device_scale_factor=1)
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.goto(BASE + "/?token=" + tok, wait_until="networkidle")
        pg.wait_for_timeout(700)

        # 1 工作台（默认卡片）
        pg.screenshot(path=str(OUT / "home_card.png"), full_page=True)

        # 2 工作台（列表视图）
        pg.get_by_title("列表视图").click()
        pg.wait_for_timeout(400)
        pg.screenshot(path=str(OUT / "home_list.png"), full_page=True)
        # 切回卡片，保持默认
        pg.get_by_title("卡片视图").click()
        pg.wait_for_timeout(300)

        # 3 素材页
        pg.goto(BASE + "/#/assets", wait_until="networkidle")
        pg.wait_for_timeout(900)
        pg.screenshot(path=str(OUT / "assets.png"), full_page=True)

        # 4 素材页：专业视频预览弹窗
        vid = pg.locator(".acard:has(.atype.v)").first
        if vid.count():
            vid.click()
            pg.wait_for_timeout(1000)
            pg.screenshot(path=str(OUT / "assets_preview.png"), full_page=True)
            pg.keyboard.press("Escape")
            pg.wait_for_timeout(300)

        # 5 墨夜主题素材页
        pg.click(".theme-btn")
        pg.wait_for_timeout(500)
        print("theme after 1 click =", pg.evaluate("document.documentElement.dataset.theme"))
        pg.screenshot(path=str(OUT / "assets_ink.png"), full_page=True)

        # 6 形象页（墨夜）+ 7 纸白形象页
        pg.goto(BASE + "/#/avatars", wait_until="networkidle")
        pg.wait_for_timeout(900)
        pg.screenshot(path=str(OUT / "avatars_ink.png"), full_page=True)
        pg.click(".theme-btn")  # ink -> sage
        pg.click(".theme-btn")  # sage -> paper
        pg.wait_for_timeout(500)
        print("theme after 3 clicks =", pg.evaluate("document.documentElement.dataset.theme"))
        pg.screenshot(path=str(OUT / "avatars.png"), full_page=True)

        # 8 发布页播放器
        pg.goto(BASE + "/#/project/ec132579-2ada-47a6-ab80-f6db54c968c1/step/5",
                wait_until="networkidle")
        pg.wait_for_timeout(900)
        pg.screenshot(path=str(OUT / "step5_player.png"), full_page=True)

        b.close()
    print("JS errors:", errors or 0)
    print("shots:", len(list(OUT.glob("*.png"))), "->", OUT)
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
