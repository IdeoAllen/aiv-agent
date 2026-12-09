# -*- coding: utf-8 -*-
"""ADR-0075 UI 复现（v2）：经 8765 新前端 chunk，用 ?token= 深链直登，
打开用户截图项目第 03 章，连点两次「生成音频」，抓 toast 文案。
只读产品行为，不改代码/数据。
"""
import json, time, urllib.request
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(r"C:\Users\43594\Desktop\5.产品\5.8爆款口播智能体")
EVID = ROOT / r"工程底座\验证证据_ADR0075"
EVID.mkdir(parents=True, exist_ok=True)
BASE = "http://127.0.0.1:8765"
PID = "7ff7c679-1912-4549-a09b-cfbd4808111e"

# 登录拿 token（session.ts 支持 ?token= 深链）
body = json.dumps({"username": "review_v9",
                   "password": "ReviewV9!2026"}).encode()
r = urllib.request.Request(BASE + "/api/auth/login-account", data=body,
                           method="POST",
                           headers={"Content-Type": "application/json"})
TOKEN = json.loads(urllib.request.urlopen(r, timeout=10).read())["token"]

report = {"base": BASE, "project_id": PID, "toasts": [], "checks": {}}
try:
    with sync_playwright() as p:
        try:
            b = p.chromium.launch(channel="msedge", headless=True)
        except Exception:
            b = p.chromium.launch(headless=True)
        pg = b.new_page(viewport={"width": 1440, "height": 900})

        pg.goto(BASE + "/?token=" + TOKEN, wait_until="domcontentloaded",
                timeout=20000)
        pg.wait_for_timeout(1500)
        url = BASE + "/#/project/" + PID + "/step/3"
        pg.goto(url, wait_until="domcontentloaded", timeout=20000)
        pg.wait_for_timeout(2500)
        pg.screenshot(path=str(EVID / "ui_step3_before.png"))
        report["url"] = pg.url
        report["login_ok"] = "/login" not in pg.url

        btn = pg.locator('button:has-text("生成音频")').first
        report["gen_button_found"] = btn.count() > 0

        def visible_texts():
            return pg.evaluate("""() => {
                const out = [];
                document.querySelectorAll('body *').forEach(el => {
                    if (el.children.length === 0) {
                        const t = (el.textContent || '').trim();
                        if (t && (t.includes('音频生成') || t.includes('已生成口播')
                                  || t.includes('音频生成中'))) out.push(t);
                    }
                });
                return [...new Set(out)];
            }""")

        for rnd in (1, 2):
            if not btn.count():
                report.setdefault("click_errors", []).append("button missing")
                break
            try:
                btn.click(timeout=5000)
            except Exception as e:
                report.setdefault("click_errors", []).append(repr(e))
            t0 = time.time()
            while time.time() - t0 < 150:
                pg.wait_for_timeout(900)
                texts = visible_texts()
                if any("音频生成成功" in t or "音频生成失败" in t for t in texts):
                    break
                # 遮罩关闭 + 音频条出现也算完成
                if not pg.locator('.loading-mask, .u-loading, [class*="mask"]').count() \
                        and any("已生成口播音频" in t for t in texts) and rnd == 2:
                    break
            texts = visible_texts()
            report["toasts"].append({"round": rnd, "visible": texts})
            pg.screenshot(path=str(EVID / ("ui_step3_round%d.png" % rnd)))
            print("ROUND", rnd, "texts=", texts, flush=True)

        c = report["checks"]
        r1 = report["toasts"][0]["visible"] if report["toasts"] else []
        r2 = report["toasts"][1]["visible"] if len(report["toasts"]) >= 2 else []
        c["round1_no_failure"] = not any("音频生成失败" in t for t in r1)
        c["round2_no_failure"] = not any("音频生成失败" in t for t in r2)
        c["round2_has_audio_bar"] = any("已生成口播音频" in t for t in r2)
        c["no_failure_toast_both_rounds"] = c["round1_no_failure"] and c["round2_no_failure"]
        c["all_pass"] = all(c.values())
        b.close()
except Exception as e:
    report["error"] = repr(e)

(EVID / "ui_repro_report.json").write_text(
    json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
print("RESULT:", json.dumps(report["checks"], ensure_ascii=False), flush=True)
print("FULL:", json.dumps(report, ensure_ascii=False)[:1800], flush=True)
