"""ADR-0069 end-to-end: three states, real params, safe persistence, screenshots.

Runs against the live 8765 backend. Creates ONE dedicated test project,
drives the real UI (voice params -> generate audio), captures input /
generating / done screenshots, then verifies the DB payload and the clip
template preview videos.
"""
from __future__ import annotations

import json
import re
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:8765"
ROOT = Path(__file__).resolve().parents[2]
EV = ROOT / "工程底座" / "验证证据_ADR0069" / "E2E"
EV.mkdir(parents=True, exist_ok=True)
REPORT = {"steps": []}


def api(method, path, body=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        BASE + path, data=data,
        headers={"Content-Type": "application/json"}, method=method)
    with urllib.request.urlopen(req, timeout=40) as r:
        return json.loads(r.read().decode("utf-8"))


def add(name, ok, detail):
    REPORT["steps"].append({"name": name, "ok": bool(ok), "detail": detail})
    print(("PASS " if ok else "FAIL ") + name + " | " + str(detail)[:220])


def main():
    # ---- 1. dedicated project with real text + a selected timbre ----
    proj = api("POST", "/api/projects", {
        "title": "ADR-0069 音频读稿核查",
        "source_text": "各位老板好，今天讲一个特别实用的方法。第一，先把文案写好。第二，再配上合适的声音。第三，就能自动出片了。",
        "rewritten_text": "各位老板好，今天讲一个特别实用的方法。第一，先把文案写好。第二，再配上合适的声音。第三，就能自动出片了。",
        "voice_id": "voice:voices:专业播音男1.mp3",
        "meta": json.dumps({"titleKind": "四字标题"}, ensure_ascii=False),
    })
    pid = proj.get("id") or proj.get("project_id")
    if not pid:
        raise SystemExit("no project id: " + json.dumps(proj, ensure_ascii=False)[:300])
    REPORT["pid"] = pid
    print("PID", pid)

    with sync_playwright() as p:
        try:
            b = p.chromium.launch(headless=True)
        except Exception:
            b = p.chromium.launch(headless=True, channel="msedge")
        ctx = b.new_context(viewport={"width": 1440, "height": 950})
        pg = ctx.new_page()
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))

        # ---- login (engineering UI) ----
        pg.goto(BASE + "/", wait_until="networkidle", timeout=30000)
        pg.wait_for_timeout(600)
        pg.locator("input[type='text']").first.fill("review_v9")
        pg.locator("input[type='password']").first.fill("ReviewV9!2026")
        pg.get_by_role("button", name=re.compile("登录并验证授权")).first.click()
        pg.wait_for_timeout(2200)

        # ---- Step3: input state ----
        pg.goto(BASE + "/#/project/" + pid + "/step/3",
                wait_until="networkidle", timeout=30000)
        pg.wait_for_timeout(900)
        n_audio_before = pg.locator("section audio.u-audio").count()
        has_pending = "尚未生成口播音频" in pg.inner_text("body")
        add("STEP3 输入态：只有音色试听播放器、结果区占位",
            n_audio_before == 1 and has_pending,
            f"audio={n_audio_before} pending_text={has_pending}")
        pg.screenshot(path=str(EV / "01_输入参数态.png"), full_page=True)

        # ---- voice params dialog: real non-default values ----
        pg.get_by_role("button", name="声音参数").first.click()
        pg.wait_for_timeout(300)
        modal = pg.locator(".u-modal").last

        def set_range(idx, val):
            el = modal.locator("input.u-range").nth(idx)
            el.evaluate("(e,v)=>{e.value=v;e.dispatchEvent(new Event('input',{bubbles:true}));"
                        "e.dispatchEvent(new Event('change',{bubbles:true}))}", str(val))

        set_range(0, "1.3")   # speed
        set_range(1, "1.4")   # volume
        nums = modal.locator("input[type='number']")
        nums.nth(0).fill("0.2")   # pause in sentence
        nums.nth(0).dispatch_event("change")
        nums.nth(1).fill("0.5")  # pause between sentences
        nums.nth(1).dispatch_event("change")
        modal.locator("select").nth(3).select_option(label="逐句生成")
        pg.screenshot(path=str(EV / "02_声音参数输入.png"), full_page=True)
        params_ui = {
            "speed": modal.locator("input.u-range").nth(0).input_value(),
            "volume": modal.locator("input.u-range").nth(1).input_value(),
            "pauseIn": nums.nth(0).input_value(),
            "pauseBetween": nums.nth(1).input_value(),
            "mode": modal.locator("select").nth(3).input_value(),
        }
        add("STEP3 声音参数已设置（非默认）",
            params_ui["speed"] == "1.3" and params_ui["mode"] == "逐句生成",
            params_ui)
        pg.get_by_role("button", name="完成").last.click()
        pg.wait_for_timeout(250)

        # ---- generate: capture progress state immediately ----
        t0 = time.time()
        pg.get_by_role("button", name="生成音频").first.click()
        pg.wait_for_timeout(350)
        mask = pg.locator(".lm-mask")
        mask_visible = mask.count() > 0 and mask.first.is_visible()
        pct_text = pg.locator(".lm-pct").inner_text() if pg.locator(".lm-pct").count() else ""
        bar_det = pg.locator(".lm-bar.det").count()
        pg.screenshot(path=str(EV / "03_生成中进度与反馈.png"), full_page=True)
        add("STEP3 生成中：全局遮罩 + 确定进度条",
            mask_visible,
            f"mask={mask_visible} pct='{pct_text}' determinate_bar={bar_det}")

        # ---- wait for done ----
        try:
            mask.first.wait_for(state="hidden", timeout=150000)
        except Exception as e:
            add("STEP3 遮罩关闭", False, str(e)[:120])
        elapsed = round(time.time() - t0, 2)
        pg.wait_for_timeout(900)
        n_audio_after = pg.locator("section audio.u-audio").count()
        srcs = pg.locator("section audio.u-audio").evaluate_all(
            "(els)=>els.map(e=>e.getAttribute('src'))")
        body = pg.inner_text("body")
        pg.screenshot(path=str(EV / "04_生成完成结果反馈.png"), full_page=True)
        add("STEP3 完成态：新增一条可播放音频",
            n_audio_after == 2 and bool(srcs[-1] and srcs[-1] != srcs[0]),
            f"audio={n_audio_after} srcs={srcs} elapsed={elapsed}s")
        add("STEP3 完成态：成功反馈 + 已生成口播音频",
            "已生成口播音频" in body,
            "success_text_present=" + str("已生成口播音频" in body))

        # ---- DB payload: params actually applied ----
        jobs = api("GET", "/api/jobs?project_id=" + pid + "&limit=30")
        tts = [j for j in (jobs.get("items") or []) if j.get("stage") == "tts"]
        j = tts[0] if tts else {}
        r = j.get("result_json")
        if isinstance(r, str):
            try:
                r = json.loads(r)
            except Exception:
                r = {}
        payload = (r or {}).get("payload") or {}
        applied = payload.get("params_applied") or {}
        add("DB 落库：本次 TTS 产物参数真实生效",
            applied.get("stitched") is True
            and int(applied.get("speech_segments") or 0) > 1
            and int(applied.get("pause_between_ms") or 0) == 500
            and float(applied.get("speed") or 0) == 1.3,
            {"state": j.get("state"), "voice_applied": payload.get("voice_applied"),
             "speed": applied.get("speed"), "volume": applied.get("volume"),
             "pause_in_ms": applied.get("pause_in_ms"),
             "pause_between_ms": applied.get("pause_between_ms"),
             "speech_segments": applied.get("speech_segments"),
             "silence_segments": applied.get("silence_segments"),
             "stitched": applied.get("stitched"),
             "engine": payload.get("engine")})
        p = api("GET", "/api/projects/" + pid)
        # project list/detail shape guard
        proj_after = p if isinstance(p, dict) and "id" in p else (p.get("project") or {})
        add("DB 落库：audio_url 回写项目",
            bool(proj_after.get("audio_url")), str(proj_after.get("audio_url") or "")[:160])

        # ---- Step4: real template preview videos ----
        pg.goto(BASE + "/#/project/" + pid + "/step/4",
                wait_until="networkidle", timeout=30000)
        pg.wait_for_timeout(900)
        vids = pg.locator("video.clip-template-video-player")
        n = vids.count()
        srcset = vids.evaluate_all("(els)=>els.map(e=>e.getAttribute('src'))") if n else []
        pg.screenshot(path=str(EV / "05_剪辑模板真实预览.png"), full_page=True)
        add("STEP4 模板卡：3 套真实预览视频且各不相同",
            n == 3 and len(set(srcset)) == 3 and all(s for s in srcset),
            f"video_count={n} srcs={srcset}")
        for s in srcset:
            try:
                with urllib.request.urlopen(BASE + s, timeout=10) as rr:
                    add("STEP4 预览资源可达 " + s, rr.status == 200,
                        f"http={rr.status} bytes={len(rr.read())}")
            except Exception as e:
                add("STEP4 预览资源可达 " + s, False, str(e)[:120])

        add("全程无页面脚本错误", len(errs) == 0, errs[:3])
        b.close()

    (EV / "e2e_report.json").write_text(
        json.dumps(REPORT, ensure_ascii=False, indent=2), encoding="utf-8")
    fails = [x for x in REPORT["steps"] if not x["ok"]]
    print("RESULT", len(REPORT["steps"]) - len(fails), "/", len(REPORT["steps"]),
          "PASS; FAIL", len(fails))
    print("REPORT", EV / "e2e_report.json")


if __name__ == "__main__":
    main()
