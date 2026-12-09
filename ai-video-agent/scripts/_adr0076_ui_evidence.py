# -*- coding: utf-8 -*-
"""ADR-0076 真视口取证：5 个修复点在 8765 新前端上的真实呈现。
只读产品行为，不改代码/数据。产出截图 + JSON 报告。
"""
import json
import urllib.request
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(r"C:\Users\43594\Desktop\5.产品\5.8爆款口播智能体")
EVID = ROOT / "工程底座" / "验证证据_ADR0076"
EVID.mkdir(parents=True, exist_ok=True)
BASE = "http://127.0.0.1:8765"


def api(path):
    return json.loads(urllib.request.urlopen(BASE + path, timeout=10).read())


def login_token():
    body = json.dumps({"username": "review_v9",
                       "password": "ReviewV9!2026"}).encode()
    r = urllib.request.Request(BASE + "/api/auth/login-account", data=body,
                               method="POST",
                               headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=10).read())["token"]


def main():
    projs = api("/api/projects")
    items = projs.get("items", []) if isinstance(projs, dict) else projs
    pid = (items[0].get("id") if items else "") or ""
    token = login_token()
    report = {"base": BASE, "project_id": pid, "viewports": {}, "checks": {}}

    with sync_playwright() as p:
        try:
            b = p.chromium.launch(channel="msedge", headless=True)
        except Exception:
            b = p.chromium.launch(headless=True)

        def open_step(pg, n, tag, vp):
            url = f"{BASE}/#/project/{pid}/step/{n}"
            pg.goto(url, wait_until="domcontentloaded", timeout=25000)
            pg.wait_for_timeout(2200)
            shot = EVID / f"{tag}_step{n}.png"
            pg.screenshot(path=str(shot), full_page=True)
            return shot.name

        # ---------- 桌面 1440 ----------
        pg = b.new_page(viewport={"width": 1440, "height": 900})
        pg.goto(BASE + "/?token=" + token, wait_until="domcontentloaded", timeout=20000)
        pg.wait_for_timeout(1200)
        report["checks"]["login_ok"] = "/login" not in pg.url

        s3 = open_step(pg, 3, "desk1440", "desk")
        # 选中态卡片边框：不应有 inset 1px 叠加
        box = pg.evaluate("""() => {
            const e = document.querySelector('.u-thumb.on');
            if (!e) return null;
            const s = getComputedStyle(e);
            return {border: s.borderTopWidth, boxShadow: s.boxShadow,
                    borderColor: s.borderTopColor};
        }""")
        report["checks"]["thumb_on"] = box
        report["viewports"]["desk_step3"] = s3

        s4 = open_step(pg, 4, "desk1440", "desk")
        c4 = pg.evaluate("""() => {
            const hs = [...document.querySelectorAll('.u-card h2')].map(e => e.textContent.trim());
            const shot = document.querySelector('.tpl-shot');
            const v = shot ? shot.querySelector('video') : null;
            const ar = shot ? getComputedStyle(shot).aspectRatio : '';
            const of = v ? getComputedStyle(v).objectFit : '';
            const audio = document.querySelector('audio.bgm-player');
            const players = [...document.querySelectorAll('.u-card')].map(c => ({
                h: (c.querySelector('h2')||{}).textContent || '',
                video: !!c.querySelector('video'),
                media: !!c.querySelector('.step-player, .final-player video, .final-player')
            }));
            return {headers: hs, aspectRatio: ar, objectFit: of,
                    bgmAudio: audio ? {src: audio.getAttribute('src'),
                                       controls: audio.hasAttribute('controls')} : null,
                    tplVideos: document.querySelectorAll('.tpl-shot video').length,
                    players};
        }""")
        report["checks"]["step4"] = c4
        report["viewports"]["desk_step4"] = s4

        s5 = open_step(pg, 5, "desk1440", "desk")
        c5 = pg.evaluate("""() => {
            const pv = document.querySelector('.pv-cover');
            if (!pv) return {found: false};
            const img = pv.querySelector('img');
            const vid = pv.querySelector('video');
            const lines = [...pv.querySelectorAll('.pv-line')].map(e => e.textContent.trim());
            const cards = document.querySelectorAll('.cover-template-card').length;
            return {found: true, hasImg: !!img,
                    imgSrc: img ? img.getAttribute('src') : null,
                    hasVideo: !!vid,
                    videoSrc: vid ? vid.getAttribute('src') : null,
                    overlayLines: lines, templateCards: cards};
        }""")
        report["checks"]["step5"] = c5
        report["viewports"]["desk_step5"] = s5
        pg.close()

        # ---------- 移动 375 ----------
        pm = b.new_page(viewport={"width": 375, "height": 812},
                        device_scale_factor=2, is_mobile=True, has_touch=True)
        pm.goto(BASE + "/?token=" + token, wait_until="domcontentloaded", timeout=20000)
        pm.wait_for_timeout(1200)
        m4 = open_step(pm, 4, "phone375", "phone")
        m5 = open_step(pm, 5, "phone375", "phone")
        def overflow(pg):
            return pg.evaluate("""() => ({
                scrollW: document.documentElement.scrollWidth,
                clientW: document.documentElement.clientWidth,
                diff: document.documentElement.scrollWidth - document.documentElement.clientWidth
            })""")
        ov4 = overflow(pm)
        # 回到 step5 测溢出
        pm.goto(f"{BASE}/#/project/{pid}/step/5", wait_until="domcontentloaded", timeout=20000)
        pm.wait_for_timeout(1800)
        ov5 = overflow(pm)
        report["checks"]["overflow_step4"] = ov4
        report["checks"]["overflow_step5"] = ov5
        report["viewports"]["phone_step4"] = m4
        report["viewports"]["phone_step5"] = m5
        pm.close()
        b.close()

    # 判据
    c = report["checks"]
    h = c["step4"]["headers"]
    report["pass"] = {
        "four_sections_in_order": all(any(k in x for x in h) for k in
                                      ["① 选剪辑模板", "② 生成字幕", "③ 选择背景音乐", "④ 成品预览"]),
        "tpl_portrait_contain": "9 / 16" in c["step4"]["aspectRatio"].replace("9/16", "9 / 16")
                                and c["step4"]["objectFit"] == "contain",
        "bgm_audio_present": bool(c["step4"]["bgmAudio"] and c["step4"]["bgmAudio"]["controls"]),
        "final_preview_present": any(p["media"] or p["video"] for p in c["step4"]["players"]
                                     if "④" in p["h"]),
        "cover_uses_video_first_frame": bool(c["step5"]["hasVideo"]
                                             and "#t=0.1" in (c["step5"]["videoSrc"] or "")),
        "cover_no_template_sample_bg": not c["step5"]["hasImg"],
        "cover_overlay_lines": len(c["step5"]["overlayLines"]) >= 1,
        "thumb_no_inset_extra_px": c["thumb_on"] is None or c["thumb_on"]["boxShadow"] in ("none", ""),
        "phone_no_overflow": c["overflow_step4"]["diff"] <= 0 and c["overflow_step5"]["diff"] <= 0,
    }
    report["all_pass"] = all(report["pass"].values())
    (EVID / "ui_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"pid": pid, "pass": report["pass"],
                      "all_pass": report["all_pass"],
                      "step4_headers": h,
                      "thumb_on": c["thumb_on"],
                      "step5": c["step5"],
                      "overflow4": c["overflow_step4"], "overflow5": c["overflow_step5"]},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
