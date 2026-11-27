# -*- coding: utf-8 -*-
"""视觉回归：验证 Step4/Step5 展示真实产物（成片/封面/发布状态）。

用法: python scripts/shot_real_stages.py <project_id> [out_dir]
"""
import sys, os, time, json, urllib.request
from pathlib import Path
from playwright.sync_api import sync_playwright

# 默认对齐用户常驻实例；回归时可用 AIV_SHOT_BASE 指向隔离实例，避免干扰线上服务。
BASE = os.environ.get("AIV_SHOT_BASE", "http://127.0.0.1:18770").rstrip("/")
PROJECT = sys.argv[1] if len(sys.argv) > 1 else ""
OUT = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("/tmp/aiv_v10_shots")
OUT.mkdir(parents=True, exist_ok=True)


def api(path):
    with urllib.request.urlopen(BASE + path, timeout=10) as r:
        return json.loads(r.read())


def post_json(path, data):
    req = urllib.request.Request(
        BASE + path, data=json.dumps(data).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())


def get_token():
    """注册+登录拿会话 token（幂等：已注册则直接登录）。"""
    user, pwd = "review_v9", "ReviewV9!2026"
    try:
        post_json("/api/auth/register-account",
                  {"username": user, "password": pwd, "confirm": pwd})
    except Exception:
        pass
    return post_json("/api/auth/login-account",
                     {"username": user, "password": pwd})["token"]


def main():
    p = api(f"/api/projects/{PROJECT}")
    proj = p.get("project", p)
    print("video_url:", proj.get("video_url"))
    print("cover_url:", proj.get("cover_url"))
    print("publish_json:", (proj.get("publish_json") or "")[:80])

    token = get_token()
    errors = []
    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch(channel="msedge")
        except Exception:
            browser = pw.chromium.launch(channel="chrome")
        page = browser.new_page(viewport={"width": 1440, "height": 960})
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)

        page.goto(f"{BASE}/?token={token}", wait_until="networkidle")
        page.wait_for_timeout(1200)

        # ADR-0010 零废话回归：五步 + 三个管理页 + 设置页 + 首页
        pages = [
            ("step1", f"{BASE}/#/project/{PROJECT}/step/1"),
            ("step2", f"{BASE}/#/project/{PROJECT}/step/2"),
            ("step3", f"{BASE}/#/project/{PROJECT}/step/3"),
            ("step4", f"{BASE}/#/project/{PROJECT}/step/4"),
            ("step5", f"{BASE}/#/project/{PROJECT}/step/5"),
            ("home", f"{BASE}/#/"),
            ("avatars", f"{BASE}/#/avatars"),
            ("voices", f"{BASE}/#/voices"),
            ("assets", f"{BASE}/#/assets"),
            ("models", f"{BASE}/#/models"),
            ("settings", f"{BASE}/#/settings"),
        ]
        for name, url in pages:
            page.goto(url, wait_until="networkidle")
            page.wait_for_timeout(1200)
            page.screenshot(path=str(OUT / f"{name}.png"), full_page=True)
            print(f"  shot {name}: ok")

        # 产物资源本身可达（真实 mp4/png 而非占位）
        for name, url in (("video", proj.get("video_url")), ("cover", proj.get("cover_url"))):
            if url:
                with urllib.request.urlopen(BASE + url, timeout=30) as r:
                    n = len(r.read(1024))
                print(f"{name} first-1KB: {n}B")

        browser.close()
    print("JS errors:", errors or 0)
    print("shots:", sorted(str(x.name) for x in OUT.glob("*.png")))


if __name__ == "__main__":
    main()
