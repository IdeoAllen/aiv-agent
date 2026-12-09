"""发布 worker：Playwright 持久化浏览器逐平台自动发布（照搬 4.0 publish(C) 契约）。

4.0 真值（release-CfZ-uod4.js）：
    for (const g of e) {                       // e = 用户勾选平台
      const C = {platform:g, video_file:s, auto_publish, title:r, topics:n, cover:u};
      await I.project.publish(C);             // → JsBridge publishVideo(C)
    }
即「逐平台各调一次 publish(C)」，平台数组国内版 = 抖音/视频号/小红书(禁用)/快手。
本 worker 用自研等效层（Playwright 持久化浏览器）承载同一契约：
    - douyin    → 抖音创作者中心 creator.douyin.com
    - shipinhao → 视频号助手 channels.weixin.qq.com/platform/post/create

浏览器内核按「包内 Playwright Chromium → 系统 Edge → 系统 Chrome → 已缓存
chromium」自动回退（同 全站验收/run_acceptance.py::_launch_browser），客户机
内核修订号与包内 Playwright 不匹配时也能真正打开浏览器；
- 持久化 user_data_dir（默认 data/chrome_profile）：登录一次，之后免扫码；
  同一 profile 内各平台 cookie 按域名隔离，逐平台依次复用；
- 头显模式（headless=False）：登录/扫码需要用户肉眼参与；
- 失败时浏览器保留 90 秒再关闭，给用户手动发布的机会，绝不吞掉成片；
- 只有真正观察到成功信号才 published=True（红线，不谎报）。

payload:
    video        成片绝对路径（必填）
    title        发布标题
    topics       话题列表
    profile_dir  浏览器配置目录
    platforms    用户勾选平台 id 列表（4.0 e）；空则默认 ["douyin"]
    dry_run      true = 只逐平台生成发布单，不开浏览器
    package_path dry_run 时发布包 JSON 输出路径（汇总）
    login_wait_s 等登录秒数（默认 300）
输出：stdout 最后一行 JSON {ok, published, by_platform:[...], ...}
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

# 4.0 逐平台 publish(C) 的真实落点（平台 id 对齐 GET /video/publish/platforms/ value）
UPLOAD_URLS = {
    "douyin": "https://creator.douyin.com/creator-micro/content/upload",
    # 搜证：视频号助手「视频管理 / 发表动态」真实页（含上传控件/描述/短标题/发表）
    "shipinhao": "https://channels.weixin.qq.com/platform/post/create",
}
# 4.0 国内版平台数组：抖音/视频号/快手未 disabled，小红书 disabled。
# 本轮按成哥「把发视频号跑通先」接通视频号；快手/小红书仍未接通（如实登记）。
SUPPORTED = ("douyin", "shipinhao")


def _emit(d: dict) -> None:
    print(json.dumps(d, ensure_ascii=False), flush=True)


_FALLBACK_OPENED = False


def _launch_ctx(sp, profile: str, *, headless: bool = False, viewport: dict):
    """打开持久化浏览器：自带 Chromium 不可用时自动回退系统浏览器。

    包内 Playwright 修订号可能高于客户机已缓存的 chromium（本机实测要求
    chromium-1255、实际只到 1254），默认 launch 会抛 "Executable doesn't
    exist"，浏览器根本打不开。回退顺序与
    工程底座/全站验收/run_acceptance.py::_launch_browser 一致：
    自带内核 → channel=msedge → 系统 Edge/Chrome → 已缓存 chromium。
    全部不可用时按 4.0「发布页会打开在电脑下方任务栏右侧」打开系统默认
    浏览器到创作后台，并如实抛错，绝不谎报为「需登录」。
    """
    global _FALLBACK_OPENED
    kw = dict(user_data_dir=profile, headless=headless, viewport=viewport,
              args=["--disable-blink-features=AutomationControlled"],
              timeout=60_000)
    tried = []
    try:
        return sp.chromium.launch_persistent_context(**kw), "playwright-chromium"
    except Exception as e:
        tried.append("playwright-chromium: %s" % str(e)[:110])
    # 系统浏览器走 channel，由 Playwright 按注册表解析安装位置，
    # 不在发行包里写任何本机绝对路径（release_check HARD 红线）。
    for channel in ("msedge", "chrome"):
        try:
            return sp.chromium.launch_persistent_context(
                channel=channel, **kw), "system-" + channel
        except Exception as e:
            tried.append("channel=%s: %s" % (channel, str(e)[:90]))
    import glob as _glob
    import os as _os
    cands = []
    for pat in (r"%LOCALAPPDATA%\ms-playwright\chromium-*\chrome-win64\chrome.exe",
                r"%LOCALAPPDATA%\ms-playwright\chromium-*\chrome-win\chrome.exe"):
        cands += sorted(_glob.glob(_os.path.expandvars(pat)), reverse=True)
    for exe in cands:
        if _os.path.isfile(exe):
            try:
                return sp.chromium.launch_persistent_context(executable_path=exe, **kw), exe
            except Exception as e:
                tried.append("%s: %s" % (_os.path.basename(exe), str(e)[:70]))
    if not _FALLBACK_OPENED:
        _FALLBACK_OPENED = True
        import webbrowser
        try:
            webbrowser.open_new_tab(UPLOAD_URLS["douyin"])
        except Exception:
            pass
    raise RuntimeError(
        "未找到可用的浏览器内核（Playwright Chromium / 系统 Edge / Chrome 均不可用）；"
        "已打开系统默认浏览器到创作后台，请手动登录后重试。诊断：" + " | ".join(tried)[:280])


def _build_title(p: dict) -> str:
    title = (p.get("title") or "").strip()
    if not title:
        title = " ".join(f"#{t.strip().lstrip('#')}" for t in (p.get("topics") or []) if t)
    return title[:120]


def _desc(p: dict) -> str:
    """4.0 C 的 title + topics：视频号把话题并入「视频描述」（#话题 串）。"""
    title = (p.get("title") or "").strip()
    tags = " ".join(f"#{str(t).strip().lstrip('#')}" for t in (p.get("topics") or []) if str(t).strip())
    return (title + (" " + tags if tags else "")).strip()[:1000]


def _platforms(p: dict) -> list:
    ps = p.get("platforms") or ["douyin"]
    if isinstance(ps, str):
        try:
            ps = json.loads(ps)
        except Exception:
            ps = ["douyin"]
    out = []
    for x in ps:
        pid = x.get("id") or x.get("platform") if isinstance(x, dict) else str(x)
        pid = str(pid or "").strip().lower()
        if pid and pid not in out:
            out.append(pid)
    return out or ["douyin"]


def _dry_run(p: dict) -> int:
    """按 4.0 C 契约逐平台各生成一份发布单（离线、零依赖、可验证）。"""
    video = p.get("video") or ""
    if not video or not Path(video).is_file():
        _emit({"ok": False, "error": f"缺少成片文件：{video}"})
        return 2
    plats = _platforms(p)
    packages = []
    for plat in plats:
        packages.append({
            "platform": plat,                       # 4.0 C.platform（逐平台）
            "video_file": str(video),               # 4.0 C.video_file
            "auto_publish": bool(p.get("auto_publish")),  # 4.0 C.auto_publish
            "title": _build_title(p),               # 4.0 C.title
            "topics": [str(t).lstrip("#") for t in (p.get("topics") or []) if t],  # C.topics
            "cover": str(p.get("cover") or ""),     # 4.0 C.cover
            "upload_url": UPLOAD_URLS.get(plat, ""),
            "connected": plat in SUPPORTED,
            "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        })
    data = {
        "schema": "4.0 publish(C) × N platforms",
        "platforms": plats,
        "packages": packages,
        "note": "发布单已就绪；到第⑤步点「发布」打开浏览器逐平台自动上传（首次需扫码登录）",
    }
    pkg = p.get("package_path") or ""
    if pkg:
        Path(pkg).parent.mkdir(parents=True, exist_ok=True)
        Path(pkg).write_text(json.dumps(data, ensure_ascii=False, indent=2),
                             encoding="utf-8")
    _emit({"ok": True, "published": False, "dry_run": True,
           "by_platform": [{"platform": x["platform"], "connected": x["connected"],
                            "published": False, "dry_run": True} for x in packages],
           "package": data})
    return 0


def _publish_douyin(p: dict) -> dict:
    """抖音创作者中心真实上传（ADR-0008 既有逻辑，逐字保留）。"""
    from playwright.sync_api import sync_playwright

    video = p["video"]
    profile = p.get("profile_dir") or ""
    Path(profile).mkdir(parents=True, exist_ok=True)
    login_wait = float(p.get("login_wait_s", 300))
    title = _build_title(p)
    r = {"platform": "douyin", "published": False, "step": "open"}
    with sync_playwright() as sp:
        ctx, _browser = _launch_ctx(sp, profile, headless=False,
                                    viewport={"width": 1280, "height": 900})
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        try:
            page.goto(UPLOAD_URLS["douyin"], wait_until="domcontentloaded", timeout=60_000)

            # 登录判据：上传控件渲染（抖音 SPA 未登录时盖扫码墙，URL 不跳 /login）
            r["step"] = "login"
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

            r["step"] = "upload"
            page.set_input_files("input[type=file]", video)
            t0 = time.time()
            while time.time() - t0 < 900:
                try:
                    if page.locator("text=重新上传").count() > 0 or \
                       page.locator("text=上传完成").count() > 0:
                        break
                except Exception:
                    pass
                page.wait_for_timeout(3000)
            else:
                raise RuntimeError("视频上传超时（15 分钟）")

            r["step"] = "title"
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

            r["step"] = "publish"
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

            r["step"] = "confirm"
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
            r.update({"ok": True, "published": True, "step": "done", "title": title})
            page.wait_for_timeout(4000)
            return r
        except Exception as e:
            r.update({"ok": False, "published": False, "error": str(e)[:600],
                      "hint": "浏览器保留 90 秒，可手动完成发布"})
            try:
                page.wait_for_timeout(90_000)
            except Exception:
                pass
            return r
        finally:
            try:
                ctx.close()
            except Exception:
                pass


def _publish_shipinhao(p: dict) -> dict:
    """视频号助手真实上传（与抖音同款自研等效层，按 4.0 publish(C) 参数）。

    搜证真值：https://channels.weixin.qq.com/platform/post/create
      「视频管理 / 发表动态」—— 上传区 input[type=file]、视频描述(contenteditable,
      含 #话题 按钮)、短标题、底部「发表」按钮。Chrome 可发（h265 编码除外）。
    严格红线：只有观察到成功信号（离开发表页 / 「发表成功」）才 published=True。
    """
    from playwright.sync_api import sync_playwright

    video = p["video"]
    profile = p.get("profile_dir") or ""
    Path(profile).mkdir(parents=True, exist_ok=True)
    login_wait = float(p.get("login_wait_s", 300))
    desc = _desc(p)
    short_title = _build_title(p)[:22]          # 视频号「短标题」有字数上限
    r = {"platform": "shipinhao", "published": False, "step": "open"}
    with sync_playwright() as sp:
        ctx, _browser = _launch_ctx(sp, profile, headless=False,
                                    viewport={"width": 1360, "height": 900})
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        try:
            page.goto(UPLOAD_URLS["shipinhao"], wait_until="domcontentloaded", timeout=60_000)

            # 登录判据：视频号助手未登录时跳扫码登录墙，登录后出现上传控件。
            r["step"] = "login"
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
                    f"等待登录超时({int(login_wait)}s)：视频号助手仍显示扫码登录墙。"
                    "请在弹出的浏览器里用微信扫码登录视频号助手，登录后自动继续上传")

            r["step"] = "upload"
            page.set_input_files("input[type=file]", video)
            # 等待上传完成：出现「删除」/封面预览/描述框可编辑，或上传进度消失
            t0 = time.time()
            while time.time() - t0 < 900:
                try:
                    if page.locator("text=删除").count() > 0 or \
                       page.locator("text=添加描述").count() > 0 or \
                       page.locator("[contenteditable='true']").count() > 0:
                        break
                except Exception:
                    pass
                page.wait_for_timeout(3000)
            else:
                raise RuntimeError("视频上传超时（15 分钟）")

            r["step"] = "desc"
            editor = None
            for sel in ("[contenteditable='true']", "textarea",
                        ".post-album-desc [contenteditable]", "[placeholder*='描述']"):
                loc = page.locator(sel).first
                try:
                    loc.wait_for(state="visible", timeout=8_000)
                    editor = loc
                    break
                except Exception:
                    continue
            if editor is not None:
                try:
                    editor.click()
                    editor.fill("")
                    page.keyboard.type(desc, delay=20)
                except Exception:
                    editor.fill(desc)

            # 短标题（可选控件，找不到不阻断主链路）
            try:
                st = page.locator("[placeholder*='短标题']").first
                if st.count() and st.is_visible():
                    st.fill(short_title)
            except Exception:
                pass

            r["step"] = "publish"
            btn = None
            for sel in ("button:has-text('发表')", "[class*='publish'] button",
                        "button:has-text('发布')"):
                loc = page.locator(sel).first
                try:
                    if loc.count() and loc.is_enabled():
                        btn = loc
                        break
                except Exception:
                    continue
            if btn is None:
                raise RuntimeError("未找到「发表」按钮")
            btn.click()

            r["step"] = "confirm"
            confirmed = False
            t0 = time.time()
            while time.time() - t0 < 120:
                if "post/create" not in page.url:
                    confirmed = True
                    break
                try:
                    if page.locator("text=发表成功").count() > 0 or \
                       page.locator("text=发布成功").count() > 0:
                        confirmed = True
                        break
                except Exception:
                    pass
                page.wait_for_timeout(2000)
            if not confirmed:
                raise RuntimeError(
                    "已点击发表，但 120s 内未观察到成功信号（页面未跳转、无「发表成功」提示）。"
                    "状态标记为「未确认」，请在保留的浏览器里人工核对，不要重复发表")
            r.update({"ok": True, "published": True, "step": "done", "title": short_title})
            page.wait_for_timeout(4000)
            return r
        except Exception as e:
            r.update({"ok": False, "published": False, "error": str(e)[:600],
                      "hint": "浏览器保留 90 秒，可手动完成发表"})
            try:
                page.wait_for_timeout(90_000)
            except Exception:
                pass
            return r
        finally:
            try:
                ctx.close()
            except Exception:
                pass


PUBLISHERS = {
    "douyin": _publish_douyin,
    "shipinhao": _publish_shipinhao,
}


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

    # 4.0：for (const g of e) { await publish({platform:g, ...C}) }
    # 逐平台各调一次；未接通的平台如实回 connected=false，不伪造结果。
    plats = _platforms(p)
    results = []
    for plat in plats:
        fn = PUBLISHERS.get(plat)
        if fn is None:
            results.append({"platform": plat, "ok": True, "published": False,
                            "connected": False, "dry_run": True,
                            "note": "该平台暂未接通真发通道，仅记录选择（4.0 同口径）"})
            continue
        try:
            res = fn(p)
        except Exception as e:
            res = {"platform": plat, "ok": False, "published": False,
                   "connected": True, "error": str(e)[:600]}
        res.setdefault("connected", True)
        results.append(res)

    published_all = bool(results) and all(x.get("published") for x in results if x.get("connected"))
    ok = all(x.get("ok", False) for x in results)
    errs = ["%s：%s" % (x.get("platform"), x.get("error"))
            for x in results if x.get("error")]
    _emit({"ok": ok, "published": published_all, "by_platform": results,
           "platforms": plats, "step": "done" if ok else "partial",
           "error": "；".join(errs)[:600]})
    # rc 恒为 0：让 engines._call 走 JSON 分支，把逐平台真实原因原样带回，
    # 而不是把 stdout/stderr 里的 Playwright 框线塞进错误（4.0 A.error(B.message) 同口径）。
    return 0


if __name__ == "__main__":
    sys.exit(main())
