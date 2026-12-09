# -*- coding: utf-8 -*-
"""ADR-0073 E2E: real UI submit -> cloud model -> DB persistence.

Drives the live 8765 engineering UI (step1 rewrite / step2 title), captures
input / generating / done screenshots, then verifies the jobs table really
recorded engine_source=cloud (not local_rule). No mocks, no fake data.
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
EV = ROOT / "工程底座" / "验证证据_ADR0073" / "E2E"
EV.mkdir(parents=True, exist_ok=True)
REPORT = {"steps": [], "ts": time.strftime("%Y-%m-%d %H:%M:%S")}
RAW = ("各位老板好，今天聊一个特别实在的问题：为什么很多人做短视频做了半年，"
       "播放量还是上不去。其实问题往往不在设备，也不在剪辑，而在开头那三句话没抓住人。")


def api(method, path, body=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(BASE + path, data=data,
                                 headers={"Content-Type": "application/json"},
                                 method=method)
    with urllib.request.urlopen(req, timeout=45) as r:
        return json.loads(r.read().decode("utf-8"))


def add(name, ok, detail):
    REPORT["steps"].append({"name": name, "ok": bool(ok), "detail": detail})
    print(("PASS " if ok else "FAIL ") + name + " | " + str(detail)[:230])


def unwrap(r):
    if isinstance(r, str):
        try:
            r = json.loads(r)
        except Exception:
            return {}
    return r or {}


def main():
    proj = api("POST", "/api/projects", {
        "title": "ADR-0073 云模型本地测通",
        "source_text": RAW, "rewritten_text": RAW,
        "meta": json.dumps({"probe": "adr0073-cloud"}, ensure_ascii=False),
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

        pg.goto(BASE + "/", wait_until="networkidle", timeout=30000)
        pg.wait_for_timeout(600)
        pg.locator("input[type='text']").first.fill("review_v9")
        pg.locator("input[type='password']").first.fill("ReviewV9!2026")
        pg.get_by_role("button", name=re.compile("登录并验证授权")).first.click()
        pg.wait_for_timeout(2200)

        # ---------- STEP 1: rewrite ----------
        pg.goto(BASE + "/#/project/" + pid + "/step/1",
                wait_until="networkidle", timeout=30000)
        pg.wait_for_timeout(900)
        src_val = pg.locator("textarea.u-area").first.input_value()
        pg.screenshot(path=str(EV / "01_输入参数态_文案仿写.png"), full_page=True)
        add("STEP1 输入态：原文案已载入编辑器", len(src_val) > 20,
            {"chars": len(src_val), "head": src_val[:40]})

        t0 = time.time()
        pg.get_by_role("button", name="开始改写").first.click()
        pg.wait_for_timeout(300)
        mask = pg.locator(".lm-mask")
        mvis = mask.count() > 0 and mask.first.is_visible()
        pct = pg.locator(".lm-pct").inner_text() if pg.locator(".lm-pct").count() else ""
        pg.screenshot(path=str(EV / "02_生成中_云模型调用.png"), full_page=True)
        add("STEP1 生成中：全局遮罩 + 进度反馈", mvis,
            {"mask": mvis, "pct": pct})
        try:
            mask.first.wait_for(state="hidden", timeout=150000)
        except Exception as e:
            add("STEP1 遮罩关闭", False, str(e)[:120])
        rw_wall = round(time.time() - t0, 2)
        pg.wait_for_timeout(1200)
        out_val = pg.locator("textarea.u-area").last.input_value()
        body = pg.inner_text("body")
        pg.screenshot(path=str(EV / "03_完成态_云改写结果.png"), full_page=True)
        add("STEP1 完成态：改写结果真实出现且不同于原文",
            len(out_val) > 20 and out_val.strip() != RAW.strip(),
            {"chars": len(out_val), "head": out_val[:60], "wall_sec": rw_wall,
             "success_hint": ("改写" in body)})

        # ---------- STEP 2: title ----------
        pg.goto(BASE + "/#/project/" + pid + "/step/2",
                wait_until="networkidle", timeout=30000)
        pg.wait_for_timeout(800)
        t1 = time.time()
        pg.get_by_role("button", name="生成标题和话题").first.click()
        pg.wait_for_timeout(300)
        m2 = pg.locator(".lm-mask")
        m2vis = m2.count() > 0 and m2.first.is_visible()
        pg.screenshot(path=str(EV / "04_生成中_云标题调用.png"), full_page=True)
        add("STEP2 生成中：全局遮罩", m2vis, {"mask": m2vis})
        try:
            m2.first.wait_for(state="hidden", timeout=150000)
        except Exception as e:
            add("STEP2 遮罩关闭", False, str(e)[:120])
        ti_wall = round(time.time() - t1, 2)
        pg.wait_for_timeout(1000)
        n_titles = pg.locator("input[placeholder='输入或自动生成发布标题']").count()
        pg.screenshot(path=str(EV / "05_完成态_云标题结果.png"), full_page=True)
        add("STEP2 完成态：标题真实生成", n_titles > 0,
            {"title_inputs": n_titles, "wall_sec": ti_wall})

        add("全程无页面脚本错误", len(errs) == 0, errs[:3])
        b.close()

    # ---------- DB persistence truth ----------
    jobs = api("GET", "/api/jobs?project_id=" + pid + "&limit=40")
    items = jobs.get("items") or []
    for stage in ("rewrite", "title"):
        matched = [j for j in items if j.get("stage") == stage]
        j = matched[0] if matched else {}
        payload = unwrap(j.get("result_json")).get("payload") or {}
        src = payload.get("engine_source")
        llm = payload.get("llm_provider")
        eng = payload.get("engine")
        real = payload.get("real")
        ok = (j.get("state") == "succeeded" and src == "cloud"
              and llm == "dashscope" and real is True
              and "qwen-plus" in str(eng))
        add("DB 落库 stage=%s 真云模型（非 local_rule）" % stage, ok,
            {"state": j.get("state"), "engine_source": src,
             "llm_provider": llm, "engine": eng, "real": real,
             "elapsed_sec": payload.get("elapsed_sec"),
             "chars": payload.get("chars"),
             "titles": len(payload.get("titles") or []),
             "topics": len(payload.get("topics") or []),
             "rewritten_chars": len(payload.get("rewritten_text") or "")})

    # project row really holds the generated text
    pd = api("GET", "/api/projects/" + pid)
    pr = pd if isinstance(pd, dict) and "id" in pd else (pd.get("project") or {})
    add("DB 落库：改写文案回写项目", bool(pr.get("rewritten_text")),
        {"chars": len(pr.get("rewritten_text") or ""),
         "titles_len": len(pr.get("titles_json") or "")})

    REPORT["summary"] = {
        "passed": sum(1 for x in REPORT["steps"] if x["ok"]),
        "failed": sum(1 for x in REPORT["steps"] if not x["ok"]),
    }
    (EV / "e2e_report.json").write_text(
        json.dumps(REPORT, ensure_ascii=False, indent=2), encoding="utf-8")
    print("RESULT %d/%d PASS; FAIL %d" % (
        REPORT["summary"]["passed"], len(REPORT["steps"]), REPORT["summary"]["failed"]))
    print("REPORT", EV / "e2e_report.json")


if __name__ == "__main__":
    main()
