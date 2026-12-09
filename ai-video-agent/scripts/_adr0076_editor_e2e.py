# -*- coding: utf-8 -*-
"""ADR-0076 后端链路 E2E：验证 editor.py cover 分支不再把模板样张当底图，
而是把「成片视频」传给 cover_worker 抽第一帧，且四档排版真实生效。
直接用发行包 runtime 解释器调用 adapters.local.editor.run(ctx)，零服务重启。
"""
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PKG = ROOT / "工程底座" / "发行包" / "爆款口播智能体"
SERVER = PKG / "server"
BIN = PKG / "bin"
VIDEO = PKG / "data" / "artifacts" / "0ca0952e-3618-4b6f-b2a7-5dddc8f9eb10" / "editor" / "final.mp4"
TPL = SERVER / "app" / "static_media" / "cover_templates" / "封面模板1.png"
OUT = ROOT / "工程底座" / "本次会话产物" / "tpl_frames" / "editor_e2e"
OUT.mkdir(parents=True, exist_ok=True)

os.environ["PATH"] = str(BIN) + os.pathsep + os.environ.get("PATH", "")
sys.path.insert(0, str(SERVER))

from adapters.local import engines, editor  # noqa: E402

calls = []
_orig = engines.cover


def spy(**kw):
    calls.append({k: str(v) for k, v in kw.items()})
    return _orig(**kw)


engines.cover = spy

results = []
for kind in ("二字标题", "四字标题", "短句短标题", "长句长标题"):
    ctx = {
        "job_id": "adr0076-" + kind,
        "stage": "cover",
        "project_id": "adr0076",
        "params": {
            "titles": ["祖传三色梅干菜", "现剁梅干菜+七揉面皮，饼香到路人驻足"],
            "title1": "祖传三色梅干菜",
            "title2": "现剁梅干菜+七揉面皮，饼香到路人驻足",
            "title_kind": kind,
            # 关键：模拟前端仍把模板样张 URL 放进 cover_meta.template
            "cover_meta": {"template": "/media/cover_templates/封面模板1.png",
                           "bgSource": "形象封面", "customBg": ""},
            "cover_style": {},
        },
        "inputs": {"editor": {"mp4": str(VIDEO)}, "avatar": {"mp4": str(VIDEO)}},
        "artifacts_dir": OUT / kind,
    }
    r = editor.run(ctx)
    payload = dict(r.payload or {})
    c = calls[-1]
    ok = (payload.get("real") is True
          and payload.get("used_frame") is True
          and c.get("bg_image", "") == ""
          and c.get("video") == str(VIDEO)
          and (OUT / kind / "cover.png").is_file())
    results.append({"kind": kind, "ok": ok, "used_frame": payload.get("used_frame"),
                    "title_kind": payload.get("title_kind"),
                    "bg_image_sent": c.get("bg_image", ""),
                    "video_sent": c.get("video", "")[-60:],
                    "png": str(OUT / kind / "cover.png")})
    print(f"  {kind:<8} ok={ok} used_frame={payload.get('used_frame')} "
          f"bg_image={c.get('bg_image','')!r} video=...{c.get('video','')[-40:]}")

report = {"video": str(VIDEO), "template_sample": str(TPL),
          "results": results, "all_pass": all(x["ok"] for x in results)}
(OUT / "editor_e2e.json").write_text(
    json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
print("ALL PASS:", report["all_pass"])
sys.exit(0 if report["all_pass"] else 1)
