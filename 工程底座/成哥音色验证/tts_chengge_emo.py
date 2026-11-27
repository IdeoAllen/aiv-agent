# -*- coding: utf-8 -*-
"""成哥音色 · 带情绪配音合成（IndexTTS 2.0）

用法：
    python tts_chengge_emo.py                          # 默认 激昂 / 1.08 语速
    python tts_chengge_emo.py --emo 激昂 --speed 1.08 --tag 激昂版
    python tts_chengge_emo.py --emo "沉稳笃定、有煽动性地讲商业案例" --tag 笃定版
    python tts_chengge_emo.py --emo 平静 --speed 1.05 --tag 平静版

关键：引擎 IndexTTS2 用 qwen0.6bemo4-merge 做文本情绪理解（config.yaml 的
qwen_emo_path），emo 字段是**自然语言情绪描述**，不是固定枚举。
前端 feelOptions 的「正常/高兴/平静/伤心/生气/嫌弃」只是 UI 预设词，
后端 version=2 分支把 emo 原样透传，只有「正常」被转成空串（中性）。
=> 可以传更贴合内容的短描述，如「激昂」「笃定有力」「郑重」等。

情绪与内容匹配（本例文案：AI 商业爆款口播，钩子+真实案例+可复制承诺）：
  - 「高兴」= 愉悦/笑意  -> 讲别人狂赚 270 万美元显得轻浮、幸灾乐祸，不搭
  - 「激昂」= 有气势/号召力 -> 匹配爆款口播的煽动性，推荐
  - 「平静」= 沉稳有分量  -> 偏干货、老板讲案例的稳版，备选
  - 「生气/伤心/嫌弃」   -> 语义与内容冲突，不要用

链路：POST /audio/generate/ (prompt_audio=成哥音色URL, emo=<情绪描述>)
      -> 轮询 /audio/progress/ -> 下载 wav
只做 TTS 合成，不碰历史项目数据；产物放工程底座/成哥音色验证/。
"""
import argparse
import json
import sys
import time
import urllib.request
from pathlib import Path

BASE = "http://127.0.0.1:35005"
OUT = Path(r"C:\Users\43594\Desktop\5.产品\5.8爆款口播智能体\工程底座\成哥音色验证")
# 成哥本人音色（声音克隆参考）已在引擎「参考音频」目录，通过 /files/ 访问
PROMPT_URL = ("http://127.0.0.1:35005/files/%E5%8F%82%E8%80%83%E9%9F%B3%E9%A2%91/"
              "%E6%88%90%E5%93%A5%E9%9F%B3%E8%89%B2_20261127.wav")
TEXT = ("普通的人也能靠AI在30天内狂赚270万美元。"
        "这不是什么科幻剧情，而是一个叫做Sinorities的国外播助，"
        "真实干出来的事情。更关键的是他们用的方法90%的人都能够照搬。")
# 仅作提示，不做 choices 限制：emo 支持任意自然语言情绪描述
PRESETS = ["正常", "高兴", "平静", "伤心", "生气", "嫌弃"]


def post(path, payload, timeout=30):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(BASE + path, data=body,
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "ignore"))


def get(path, timeout=10):
    with urllib.request.urlopen(urllib.request.Request(BASE + path), timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "ignore"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--emo", default="激昂",
                    help="情绪描述（自然语言，可自由指定）；预设：%s" % "/".join(PRESETS))
    ap.add_argument("--speed", type=float, default=1.08)
    ap.add_argument("--tag", default="")
    ap.add_argument("--text", default=TEXT, help="自定义口播文案")
    ap.add_argument("--timeout", type=int, default=300)
    a = ap.parse_args()
    tag = a.tag or a.emo
    OUT.mkdir(parents=True, exist_ok=True)

    try:
        before = get("/audio/progress/").get("data", {}).get("url", "")
    except Exception:
        before = ""
    print("[基线] 上次音频 url =", before or "(无)")

    payload = {
        "version": "2",                 # IndexTTS 2.0（v2_voice_status=open）
        "emo": a.emo,                  # ★ 情绪描述：非「正常」才真正生效
        "tts_type": "direct",
        "text": a.text,
        "speed": a.speed,
        "prompt_audio": PROMPT_URL,     # 成哥本人音色
        "pause": {"pause1": 0, "pause2": 0},
    }
    print("[POST] /audio/generate/  emo=%s speed=%s" % (a.emo, a.speed))
    try:
        resp = post("/audio/generate/", payload)
    except Exception as e:
        sys.exit("[错误] 发起 TTS 失败: " + repr(e))
    print("[响应] " + json.dumps(resp, ensure_ascii=False)[:600])
    if resp.get("code") not in (0, "0"):
        sys.exit("[终止] 引擎未接受参数，未继续轮询。")

    t0, last = time.time(), ""
    while time.time() - t0 < a.timeout:
        try:
            d = get("/audio/progress/").get("data", {}) or {}
        except Exception as e:
            d = {"_err": str(e)}
        line = json.dumps(d, ensure_ascii=False)[:240]
        if line != last:
            print("[{:4d}s] {}".format(int(time.time() - t0), line))
            last = line
        st, url = str(d.get("status", "")).lower(), d.get("url") or ""
        if st in ("done", "success", "finish") and url and url != before:
            dst = OUT / ("成哥音色_口播配音_%s.wav" % tag)
            with urllib.request.urlopen(url, timeout=30) as r:
                dst.write_bytes(r.read())
            print("[落盘]", dst, dst.stat().st_size, "bytes")
            (OUT / ("tts_result_%s.json" % tag)).write_text(
                json.dumps({"url": url, "local": str(dst), "emo": a.emo,
                            "speed": a.speed, "text": a.text},
                           ensure_ascii=False, indent=2), encoding="utf-8")
            return 0
        time.sleep(3)
    print("[超时] %ds 内未拿到新音频" % a.timeout)
    return 1


if __name__ == "__main__":
    sys.exit(main())
