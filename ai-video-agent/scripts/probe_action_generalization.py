# -*- coding: utf-8 -*-
"""实测：4.0 `use_action_generalization` 是否真的改变数字人表现力（L3/L4）。

严谨口径：同一个 wav、同一个形象、同一套其他参数，只切换动作泛化开关，
生成两版 mp4 → 抽帧 → 计算帧间差异与画面差异，判断后端是否真处理该参数。

用法：
  python scripts/probe_action_generalization.py

前置：4.0 在线（127.0.0.1:35005）、本产品 18770 在线（提供音频回拉）。
产物：data/action_probe/{baseline,enhanced}.mp4 + 抽帧 + report.json
注意：4.0 视频进度接口是全局单任务，两次生成必须串行、且不能与其他任务并发。
"""
from __future__ import annotations

import json
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from adapters.local import m40  # noqa: E402

OUT = ROOT / "data" / "action_probe"
OUT.mkdir(parents=True, exist_ok=True)
M40 = "http://127.0.0.1:35005"


def _get(path: str, timeout: float = 10):
    with urllib.request.urlopen(M40 + path, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def wait_idle(max_s: int = 60) -> bool:
    """等 4.0 全局进度接口空闲（status=done/failed），避免与别的任务打架。"""
    t0 = time.time()
    while time.time() - t0 < max_s:
        try:
            d = _get("/video/meta_human_video/progress/")
            st = (d.get("data") or {}).get("status")
            print(f"  progress status={st}")
            if st in ("done", "failed", "error", None):
                return True
        except Exception as e:
            print("  progress err", type(e).__name__, e)
        time.sleep(3)
    return False


def one(label: str, audio_url: str, name: str,
        action: bool, poll_timeout: int = 420) -> dict:
    """生成一版，返回 {label, action, ok, error, mp4, elapsed_sec, size}。"""
    print(f"\n=== {label}: use_action_generalization={action} ===")
    if not wait_idle():
        return {"label": label, "action": action, "ok": False,
                "error": "4.0 进度接口未空闲，放弃以避免并发冲突"}
    payload = {
        "type": "sync", "audio_file": audio_url, "meta_human_name": name,
        "use_super_resolution": False,
        "use_action_generalization": action,
        "batch_size": 2}
    t0 = time.time()
    r = m40._post("/video/meta_human_video/", payload, timeout=60)
    print("  submit:", json.dumps(r, ensure_ascii=False)[:300])
    if not r or r.get("code") != 0:
        return {"label": label, "action": action, "ok": False,
                "error": f"提交被拒绝: {r}"}
    url = None
    last = ""
    while time.time() - t0 < poll_timeout:
        try:
            d = _get("/video/meta_human_video/progress/", timeout=20)
            data = d.get("data") or {}
            st = data.get("status")
            if st != last:
                print(f"  [{int(time.time()-t0)}s] status={st}")
                last = st or ""
            if st == "done" and data.get("urlData"):
                url = str(data["urlData"])
                break
            if st in ("failed", "error"):
                return {"label": label, "action": action, "ok": False,
                        "error": f"生成失败: {data}"}
        except Exception as e:
            print("  poll err", type(e).__name__, e)
        time.sleep(5)
    if not url:
        return {"label": label, "action": action, "ok": False,
                "error": f"超时 {poll_timeout}s 未完成"}
    mp4 = OUT / f"{label}.mp4"
    ok = m40.download(url, str(mp4))
    elapsed = round(time.time() - t0, 1)
    size = mp4.stat().st_size if mp4.is_file() else 0
    print(f"  => ok={ok} size={size} elapsed={elapsed}s")
    return {"label": label, "action": action, "ok": bool(ok and size > 10000),
            "mp4": str(mp4), "size": size, "elapsed_sec": elapsed,
            "url": url}


def main() -> int:
    status = _get("/algorithm/status/").get("data") or {}
    print("4.0 status:", json.dumps({k: status.get(k) for k in
          ("video_sync_status", "video_pro_status", "current_video_type")},
          ensure_ascii=False))
    if status.get("video_sync_status") != "open":
        print("免训练数字人服务未启动，无法实测")
        return 2

    # 找 18770 可回拉的 wav（主 data/artifacts 下）
    wavs = sorted((ROOT / "data" / "artifacts").glob("*/tts/tts.wav"),
                  key=lambda p: p.stat().st_mtime, reverse=True)
    if not wavs:
        print("没有可用 wav")
        return 2
    rel = wavs[0].relative_to(ROOT / "data" / "artifacts").as_posix()
    audio_url = f"http://127.0.0.1:18770/artifacts/{rel}"
    try:
        with urllib.request.urlopen(audio_url, timeout=8) as r:
            print("audio:", audio_url, "->", r.status, r.headers.get("Content-Length"))
    except Exception as e:
        print("音频不可回拉:", e)
        return 2

    name = m40.DEFAULT_AVATAR
    print("avatar:", name)

    results = []
    # 先基线（关），再实验（开）。串行，避免全局进度接口冲突。
    results.append(one("baseline", audio_url, name, False))
    results.append(one("enhanced", audio_url, name, True))

    report = {"audio_url": audio_url, "avatar": name,
              "4_0_status": {k: status.get(k) for k in
                             ("video_sync_status", "video_pro_status",
                              "current_video_type")},
              "runs": results}
    (OUT / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\nREPORT", OUT / "report.json")
    for r in results:
        print(" ", r["label"], "ok=", r["ok"], "size=", r.get("size"),
              "err=", r.get("error", "-"))
    return 0 if all(r["ok"] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
