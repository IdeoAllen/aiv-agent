"""发布 worker：Playwright 持久化浏览器自动发布抖音（照搬 4.0 / social-auto-upload 流）。

复用本机 3.11 venv（playwright 1.63 + chromium）。
- 持久化 user_data_dir（默认 data/chrome_profile）：登录一次，之后免扫码；
- 头显模式（headless=False）：登录/验证码需要用户肉眼参与；
- 失败时浏览器保留 90 秒再关闭，给用户手动发布的机会，绝不吞掉成片。

payload:
    video        成片绝对路径（必填）
    title        发布标题（含话题 #xx 串）
    topics       话题列表（与 title 二选一拼接）
    profile_dir  浏览器配置目录
    platforms    ["douyin"]（一期只实现抖音）
    dry_run      true = 只生成发布包，不开浏览器
    package_path dry_run 时发布包 JSON 输出路径
    login_wait_s 等登录秒数（默认 300）
输出：stdout 最后一行 JSON {ok, step, published, ...}
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

UPLOAD_URL = "https://creator.douyin.com/creator-micro/content/upload"


def _emit(d: dict) -> None:
    print(json.dumps(d, ensure_ascii=False), flush=True)


def _build_title(p: dict) -> str:
    title = (p.get("title") or "").strip()
    if not title:
        title = " ".join(f"#{t.strip().lstrip('#')}" for t in (p.get("topics") or []) if t)
    return title[:120]


def _dry_run(p: dict) -> int:
    video = p.get("video") or ""
    pkg = p.get("package_path") or ""
    if not video or not Path(video).is_file():
        _emit({"ok": False, "error": f"缺少成片文件：{video}"})
        return 2
    data = {
        "platform": "douyin",
        "video": str(video),
        "title": _build_title(p),
        "topics": [t.lstrip("#") for t in (p.get("topics") or []) if t],
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "note": "发布包已就绪：到第⑤步点「发布」将打开浏览器自动上传",
    }
    if pkg:
        Path(pkg).parent.mkdir(parents=True, exist_ok=True)
        Path(pkg).write_text(json.dumps(data, ensure_ascii=False, indent=2),
                             encoding="utf-8")
    _emit({"ok": True, "published": False, "dry_run": True,
           "package": data})
    return 0


def _publish_douyin(p: dict) -> int:
    from playwright.sync_api import sync_playwright

    video = p["video"]
    profile = p.get("profile_dir") or ""
    Path(profile).mkdir(parents=True, exist_ok=True)
    login_wait = float(p.get("login_wait_s", 300))
    title = _build_title(p)

    with sync_playwright() as sp:
        ctx = sp.chromium.launch_persistent_context(
            user_data_dir=profile, headless=False,
            viewport={"width": 1280, "height": 900},
            args=["--disable-blink-features=AutomationControlled"],
            timeout=60_000)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        step = "open"
        try:
            page.goto(UPLOAD_URL, wait_until="domcontentloaded", timeout=60_000)

            # —— 登录等待：抖音创作者中心是 SPA，未登录时 URL 不跳 /login，
            #    而是在 /content/upload 上盖一层「扫码登录」墙（真机探针已验证）。
            #    因此用「上传控件是否渲染」作为唯一可靠的登录成功判据。
            step = "login"
            t0 = time.time()
            while time.time() - t0 < login_wait:
                try:
                    if page.locator("input[type=file]").count() > 0:
                        break
                except Exception:
                    pass
                page.wait_for_timeout(2000)
            if page.locator("input[type=file]").count() == 0:
                raise RuntimeError(
                    f"等待登录超时({int(login_wait)}s)：页面仍显示扫码登录墙。"
                    "请在弹出的浏览器里用抖音 App 扫码，登录后会自动继续上传")

            # —— 上传视频 ——
            step = "upload"
            page.set_input_files("input[type=file]", video)
            # 等待上传完成：出现「重新上传」或上传进度消失
            t0 = time.time()
            while time.time() - t0 < 900:
                try:
                    if page.locator("text=重新上传").count() > 0:
                        break
                    if page.locator("text=上传完成").count() > 0:
                        break
                except Exception:
                    pass
                page.wait_for_timeout(3000)
            else:
                raise RuntimeError("视频上传超时（15 分钟）")

            # —— 填标题/话题 ——
            step = "title"
            editor = None
            for sel in ("[contenteditable='true']", ".ql-editor",
                        ".public-DraftStyleDefault-block"):
                loc = page.locator(sel).first
                try:
                    loc.wait_for(state="visible", timeout=10_000)
                    editor = loc
                    break
                except Exception:
                    continue
            if editor is None:
                raise RuntimeError("未找到标题输入框")
            editor.click()
            editor.fill("")
            page.keyboard.type(title, delay=30)

            # —— 发布 ——
            step = "publish"
            btn = None
            for sel in ("button:has-text('发布')", "button:has-text('发布视频')",
                        "[class*='publish'] button"):
                loc = page.locator(sel).first
                try:
                    if loc.count() and loc.is_enabled():
                        btn = loc
                        break
                except Exception:
                    continue
            if btn is None:
                raise RuntimeError("未找到「发布」按钮")
            btn.click()
            # 等待发布确认：上传页跳走 或 出现成功提示。
            # 只有真正观察到信号才算成功；超时不得谎报 published=True（红线）。
            step = "confirm"
            confirmed = False
            t0 = time.time()
            while time.time() - t0 < 120:
                if "content/upload" not in page.url:
                    confirmed = True
                    break
                try:
                    if page.locator("text=发布成功").count() > 0:
                        confirmed = True
                        break
                except Exception:
                    pass
                page.wait_for_timeout(2000)
            if not confirmed:
                raise RuntimeError(
                    "已点击发布，但 120s 内未观察到成功信号（页面未跳转、无「发布成功」提示）。"
                    "状态标记为「未确认」，请在保留的浏览器里人工核对，不要重复发布")

            _emit({"ok": True, "published": True, "step": "done",
                   "title": title, "profile": str(profile),
                   "elapsed_note": "浏览器将自动关闭；下次发布免登录"})
            page.wait_for_timeout(4000)
            return 0
        except Exception as e:
            _emit({"ok": False, "published": False, "step": step,
                   "error": str(e)[:600],
                   "hint": "浏览器保留 90 秒，可手动完成发布"})
            try:
                page.wait_for_timeout(90_000)
            except Exception:
                pass
            return 1
        finally:
            try:
                ctx.close()
            except Exception:
                pass


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--payload", required=True)
    args = ap.parse_args()
    try:
        p = json.loads(args.payload)
    except json.JSONDecodeError as e:
        _emit({"ok": False, "error": f"payload JSON 无效: {e}"})
        return 2

    if p.get("dry_run"):
        return _dry_run(p)

    video = p.get("video") or ""
    if not video or not Path(video).is_file():
        _emit({"ok": False, "error": f"缺少成片文件：{video}",
               "hint": "先完成第④步视频剪辑，再发布"})
        return 2

    platforms = p.get("platforms") or ["douyin"]
    if "douyin" not in platforms:
        _emit({"ok": False, "error": f"暂不支持平台：{platforms}（一期仅抖音）"})
        return 2
    return _publish_douyin(p)


if __name__ == "__main__":
    sys.exit(main())
