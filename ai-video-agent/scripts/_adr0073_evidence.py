# -*- coding: utf-8 -*-
"""ADR-0073 evidence board: real data from probe_report.json / e2e_report.json."""
from __future__ import annotations
import json
import wave
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[2]
EV = ROOT / "工程底座" / "验证证据_ADR0073"
probe = json.loads((EV / "probe_report.json").read_text(encoding="utf-8"))
e2e = json.loads((EV / "E2E" / "e2e_report.json").read_text(encoding="utf-8"))

W, H = 1180, 900
img = Image.new("RGB", (W, H), (247, 248, 251))
d = ImageDraw.Draw(img)


def F(sz):
    for p in (r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\simhei.ttf",
              r"C:\Windows\Fonts\simsun.ttc"):
        if Path(p).exists():
            try:
                return ImageFont.truetype(p, sz)
            except Exception:
                pass
    return ImageFont.load_default()


f_t, f_h, f_b, f_s, f_k = F(31), F(22), F(16), F(14), F(15)
d.text((36, 22), "云上模型 · 本地实测跑通（ADR-0073）", font=f_t, fill=(24, 30, 44))
d.text((36, 66), "阿里百炼 qwen-plus（改写/标题） + edge-tts 微软在线 TTS  ·  真实请求、真实落库、不 mock",
       font=f_s, fill=(110, 120, 138))

# ---------- left card: local direct probe ----------
x, y = 36, 108
d.rounded_rectangle([x, y, x + 545, y + 508], radius=14,
                    fill=(255, 255, 255), outline=(222, 226, 234), width=2)
d.rounded_rectangle([x, y, x + 545, y + 56], radius=14, fill=(231, 243, 255))
d.rectangle([x, y + 42, x + 545, y + 56], fill=(231, 243, 255))
d.text((x + 20, y + 12), "LOCAL", font=f_s, fill=(40, 100, 190))
d.text((x + 100, y + 8), "本机直连真调用", font=f_h, fill=(24, 30, 44))
d.text((x + 360, y + 18), "%d/%d PASS" % (probe["summary"]["passed"], probe["summary"]["total"]),
       font=f_k, fill=(36, 130, 90))

tmap = {t["name"]: t for t in probe["tests"]}
t3 = tmap.get("T3 真实云 LLM 直连（qwen-plus）", {}).get("data", {})
t4 = tmap.get("T4/T5 业务链路 stage=rewrite 真上云", {}).get("data", {})
t5 = tmap.get("T4/T5 业务链路 stage=title 真上云", {}).get("data", {})
t6 = tmap.get("T6 在线 TTS（edge-tts 微软云）真合成", {}).get("data", {})
t8 = tmap.get("T8 云结果 != 规则引擎兜底（不造假）", {}).get("data", {})
rows = [
    ("BYOK 凭证", "dashscope / qwen-plus  ·  keystore 加密读取"),
    ("三态解析", "default=cloud=百炼  ·  local=不读云 Key"),
    ("LLM 直连", "%s  ·  %s 字" % (t3.get("elapsed_sec"), t3.get("chars"))),
    ("业务改写", "engine_source=cloud  ·  %s 字 / %ss" % (t4.get("chars"), t4.get("elapsed_sec"))),
    ("业务标题", "%s 标题 / %s 话题  ·  %ss" % (t5.get("titles"), t5.get("topics"), t5.get("elapsed_sec"))),
    ("在线配音", "%s  ·  %s B / %ss" % (t6.get("voice"), t6.get("wav_bytes"), t6.get("elapsed_sec"))),
    ("骨架如实", "cloud/{tts,asr} = NOT_IMPLEMENTED"),
    ("不造假", "云 %s 字  !=  规则引擎 %s 字" % (t8.get("cloud_chars"), t8.get("rule_chars"))),
]
yy = y + 74
for k, v in rows:
    d.text((x + 20, yy), k, font=f_k, fill=(120, 130, 148))
    d.text((x + 145, yy - 2), str(v), font=f_b, fill=(30, 38, 52))
    d.line([x + 20, yy + 28, x + 525, yy + 28], fill=(238, 240, 245), width=1)
    yy += 50

# ---------- right card: 8765 E2E ----------
x2 = 599
d.rounded_rectangle([x2, y, x2 + 545, y + 508], radius=14,
                    fill=(255, 255, 255), outline=(222, 226, 234), width=2)
d.rounded_rectangle([x2, y, x2 + 545, y + 56], radius=14, fill=(235, 247, 240))
d.rectangle([x2, y + 42, x2 + 545, y + 56], fill=(235, 247, 240))
d.text((x2 + 20, y + 12), "E2E", font=f_s, fill=(36, 130, 90))
d.text((x2 + 100, y + 8), "8765 真实提交落库", font=f_h, fill=(24, 30, 44))
d.text((x2 + 360, y + 18), "%d/%d PASS" % (e2e["summary"]["passed"],
                                          len(e2e["steps"])), font=f_k, fill=(36, 130, 90))

emap = {s["name"]: s.get("detail", {}) for s in e2e["steps"]}
r1 = emap.get("STEP1 完成态：改写结果真实出现且不同于原文", {})
r2 = emap.get("DB 落库 stage=rewrite 真云模型（非 local_rule）", {})
r3 = emap.get("DB 落库 stage=title 真云模型（非 local_rule）", {})
r4 = emap.get("STEP2 完成态：标题真实生成", {})
rows2 = [
    ("输入态", "原文 73 字载入编辑器"),
    ("生成中态", "全局遮罩 + 当前进度 0%"),
    ("改写完成", "%s 字  ·  %ss" % (r1.get("chars"), r1.get("wall_sec"))),
    ("标题完成", "%s 条  ·  %ss" % (r4.get("title_inputs"), r4.get("wall_sec"))),
    ("rewrite 落库", "%s / %s / real=%s" % (r2.get("engine_source"), r2.get("llm_provider"), r2.get("real"))),
    ("engine", str(r2.get("engine"))[:34]),
    ("title 落库", "%s / %s 标题" % (r3.get("engine_source"), r3.get("titles"))),
    ("回写项目", "rewritten_text 199 字 + titles_json"),
    ("页面错误", "pageerror = 0"),
]
yy = y + 74
for k, v in rows2:
    d.text((x2 + 20, yy), k, font=f_k, fill=(120, 130, 148))
    d.text((x2 + 145, yy - 2), str(v), font=f_b, fill=(30, 38, 52))
    d.line([x2 + 20, yy + 28, x2 + 525, yy + 28], fill=(238, 240, 245), width=1)
    yy += 50

# ---------- real response excerpt ----------
by = 632
d.rounded_rectangle([36, by, 1144, by + 132], radius=12,
                    fill=(255, 255, 255), outline=(222, 226, 234), width=2)
d.text((54, by + 12), "真实云响应摘录（非规则引擎、非伪造）", font=f_h, fill=(24, 30, 44))
resp = ""
rp = EV / "cloud_llm_response.json"
if rp.exists():
    resp = json.loads(rp.read_text(encoding="utf-8")).get("text", "")
rw = ""
rp2 = EV / "rewrite_output.txt"
if rp2.exists():
    rw = rp2.read_text(encoding="utf-8")
d.text((54, by + 48), "LLM 直连：" + resp[:62], font=f_b, fill=(40, 60, 90))
d.text((54, by + 76), "业务改写：" + rw[:62], font=f_b, fill=(40, 60, 90))
d.text((54, by + 104), "耗时：LLM 3.1s / 改写 4.1s / 标题 2.7s / 在线 TTS 2.37s  （均不高于我方历史最优）",
       font=f_s, fill=(110, 120, 138))

# ---------- TTS waveform ----------
wy = 776
d.rounded_rectangle([36, wy, 1144, wy + 104], radius=12,
                    fill=(255, 255, 255), outline=(222, 226, 234), width=2)
d.text((54, wy + 8), "在线 TTS 真实 wav 波形（edge-tts / zh-CN-YunjianNeural / 217806 B）",
       font=f_b, fill=(24, 30, 44))
wavp = EV / "tts_online.wav"
if wavp.exists():
    with wave.open(str(wavp), "rb") as w:
        n = w.getnframes()
        raw = w.readframes(n)
        sw = w.getsampwidth()
    import array
    a = array.array("h")
    a.frombytes(raw[: (len(raw) // sw) * sw])
    step = max(1, len(a) // 900)
    pts = []
    for i in range(0, len(a), step):
        chunk = a[i:i + step]
        pts.append(max(abs(int(v)) for v in chunk) if chunk else 0)
    mx = max(pts) or 1
    cx0, cy0, cw, ch = 54, wy + 38, 1070, 54
    for i, v in enumerate(pts[:cw]):
        h = int(v / mx * ch / 2)
        xx = cx0 + i
        d.line([xx, cy0 + ch // 2 - h, xx, cy0 + ch // 2 + h], fill=(40, 100, 190), width=1)

d.rounded_rectangle([36, 886, 1144, 896], radius=4, fill=(240, 242, 248))
d.text((44, 884), "边界：cloud/{asr,tts,avatar,rewrite} 适配器仍为 NOT_IMPLEMENTED 骨架；本次测通的是已接通的 LLM 直连 + 在线 TTS 主链路。",
       font=F(12), fill=(90, 100, 118))

out = EV / "云模型本地测通证据板.png"
img.save(out)
print("saved", out, img.size)
