# -*- coding: utf-8 -*-
"""用成哥音色（声音克隆）重新合成原片文案，输出 TTS wav。

链路：POST /audio/generate/ (prompt_audio=成哥音频) -> 轮询 /audio/progress/ -> 下载 wav
只做 TTS 合成，不碰历史项目数据。生成物统一放工程底座/成哥音色验证/。
"""
import json
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

BASE = "http://127.0.0.1:35005"
OUT = Path(r"C:\Users\43594\Desktop\5.产品\5.8爆款口播智能体\工程底座\成哥音色验证")
# 引擎把 prompt_audio 当 HTTP URL 处理（requests 下载），不能用本地路径。
# 成哥音色 wav 已复制到引擎「参考音频」目录，通过 /files/ 静态路由访问。
PROMPT_URL = ("http://127.0.0.1:35005/files/%E5%8F%82%E8%80%83%E9%9F%B3%E9%A2%91/"
              "%E6%88%90%E5%93%A5%E9%9F%B3%E8%89%B2_20261127.wav")
PROMPT = OUT / "成哥音色_20261127.wav"          # 仅用于存在性校验的本地副本
TEXT = ("普通的人也能靠AI在30天内狂赚270万美元。"
        "这不是什么科幻剧情，而是一个叫做Sinorities的国外播助，"
        "真实干出来的事情。更关键的是他们用的方法90%的人都能够照搬。")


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
    if not PROMPT.is_file():
        sys.exit("[错误] 缺少成哥音色 wav: " + str(PROMPT))
    OUT.mkdir(parents=True, exist_ok=True)

    # 基线：记录生成前的进度 url，用于判断是否产出新音频
    try:
        before = get("/audio/progress/").get("data", {}).get("url", "")
    except Exception:
        before = ""
    print("[基线] 上次生成的音频 url =", before or "(无)")

    payload = {
        "version": "2",                 # voiceModelType=2 -> IndexTTS 2.0（v2_voice_status=open）
        "emo": "",                     # 2.0 情感，留空=中性
        "tts_type": "direct",          # 逐句生成走 pro，整段走 direct
        "text": TEXT,
        "speed": 1.0,
        "prompt_audio": PROMPT_URL,     # 成哥本人音色（声音克隆参考，HTTP URL）
        "pause": {"pause1": 0, "pause2": 0},
    }
    print("[POST] /audio/generate/")
    print("       " + json.dumps(payload, ensure_ascii=False))
    try:
        resp = post("/audio/generate/", payload)
    except Exception as e:
        sys.exit("[错误] 发起 TTS 失败: " + repr(e))
    print("[响应] " + json.dumps(resp, ensure_ascii=False)[:800])
    if resp.get("code") not in (0, "0"):
        sys.exit("[终止] 引擎未接受参数，未继续轮询。")

    t0 = time.time()
    last = ""
    while time.time() - t0 < 300:
        try:
            d = get("/audio/progress/").get("data", {}) or {}
        except Exception as e:
            d = {"_err": str(e)}
        line = json.dumps(d, ensure_ascii=False)[:260]
        if line != last:
            print("[{:4d}s] {}".format(int(time.time() - t0), line))
            last = line
        st = str(d.get("status", "")).lower()
        url = d.get("url") or ""
        if st in ("done", "success", "finish") and url and url != before:
            print("[完成] 新音频 url =", url)
            # 下载到工作目录
            dst = OUT / "成哥音色_口播配音.wav"
            try:
                with urllib.request.urlopen(url, timeout=30) as r:
                    dst.write_bytes(r.read())
                print("[落盘]", dst, dst.stat().st_size, "bytes")
            except Exception as e:
                print("[警告] 下载失败（可直接用 url 渲染）:", repr(e))
                dst = None
            (OUT / "tts_result.json").write_text(
                json.dumps({"url": url, "local": str(dst) if dst else "",
                            "prompt": str(PROMPT), "text": TEXT},
                           ensure_ascii=False, indent=2), encoding="utf-8")
            return 0
        time.sleep(3)
    print("[超时] 300s 内未拿到新音频")
    return 1


if __name__ == "__main__":
    sys.exit(main())
