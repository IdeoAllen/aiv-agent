# -*- coding: utf-8 -*-
"""
一念口播智能体 · 本地调度脚本（零第三方依赖，Python 3.8+）

链路：已有 TTS wav  ->  POST /video/meta_human_video/  ->  轮询进度  ->  输出成片
前提：口播系统在运行（KrLongAI.exe 监听 127.0.0.1:35005）。

用法：
  python run_talk.py --audio "C:\\path\\to\\voice.wav"
  python run_talk.py --audio <wav本地路径或http URL> --model "站立测试数字人.mp4" --out "D:\\out.mp4"
  python run_talk.py --audio <wav> --timeout 900 --interval 5

注意：
  - meta_human_name 必须带 .mp4 后缀，否则后端去找训练模型 info.json 会报错。
  - 本地 wav 不在 tts音频 目录时，脚本会复制一份进去（复制，不移动原件）。
  - 本脚本不删任何文件，不修改系统配置。
"""
import argparse
import glob
import json
import os
import shutil
import sys
import time
import urllib.parse
import urllib.request

BASE = "http://127.0.0.1:35005"
DATA_DIR = r"C:\Users\43594\Desktop\爆款口播视频智能体数据"
TTS_DIR = os.path.join(DATA_DIR, "tts音频")
VIDEO_DIR = os.path.join(DATA_DIR, "数字人视频")
DEFAULT_MODEL = "站立测试数字人.mp4"


def _read(req, timeout):
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "ignore"))


def post(path, payload, timeout=30):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        BASE + path, data=body,
        headers={"Content-Type": "application/json"}, method="POST")
    return _read(req, timeout)


def get(path, timeout=10):
    return _read(urllib.request.Request(BASE + path), timeout)


def build_audio_url(arg):
    """本地路径 -> 放进 tts音频 目录 -> 转成后端可访问的 /files/ URL。"""
    if arg.startswith("http://") or arg.startswith("https://"):
        return arg
    p = os.path.abspath(arg)
    if not os.path.isfile(p):
        sys.exit("[错误] wav 不存在: " + p)
    if os.path.dirname(p).lower() != TTS_DIR.lower():
        os.makedirs(TTS_DIR, exist_ok=True)
        dst = os.path.join(TTS_DIR, os.path.basename(p))
        if os.path.abspath(dst) != os.path.abspath(p):
            shutil.copy2(p, dst)
            print("[复制] 已放入 TTS 目录(原件保留):", dst)
        p = dst
    return "{}/files/{}/{}".format(
        BASE,
        urllib.parse.quote("tts音频"),
        urllib.parse.quote(os.path.basename(p)),
    )


def is_done(status):
    s = json.dumps(status, ensure_ascii=False).replace(" ", "")
    return ('"done":true' in s or '"progress":100' in s
            or '"status":"done"' in s or '"state":"done"' in s)


def main():
    ap = argparse.ArgumentParser(description="wav -> 数字人口播成片")
    ap.add_argument("--audio", required=True, help="本地 wav 路径或 http URL")
    ap.add_argument("--model", default=DEFAULT_MODEL, help="免训练数字人文件名，必须带 .mp4")
    ap.add_argument("--out", default="", help="成片另存路径（可选）")
    ap.add_argument("--timeout", type=int, default=600, help="最长等待秒数，默认 600")
    ap.add_argument("--interval", type=int, default=5, help="轮询间隔秒，默认 5")
    a = ap.parse_args()

    os.makedirs(VIDEO_DIR, exist_ok=True)
    before = set(glob.glob(os.path.join(VIDEO_DIR, "*.mp4")))

    payload = {
        "audio_file": build_audio_url(a.audio),
        "type": "sync",
        "meta_human_name": a.model,
    }
    print("[POST] /video/meta_human_video/")
    print("       " + json.dumps(payload, ensure_ascii=False))
    try:
        resp = post("/video/meta_human_video/", payload)
    except Exception as e:
        sys.exit("[错误] 发起渲染失败（后端是否在 35005 运行？）: " + str(e))
    print("[响应] " + json.dumps(resp, ensure_ascii=False)[:600])

    t0 = time.time()
    while time.time() - t0 < a.timeout:
        try:
            st = get("/video/meta_human_video/progress/")
        except Exception as e:
            st = {"_err": str(e)}
        print("[{:4d}s] {}".format(int(time.time() - t0),
                                  json.dumps(st, ensure_ascii=False)[:240]))
        if is_done(st):
            break
        time.sleep(a.interval)
    else:
        print("[警告] 等待超时，请查后端日志")

    new = [p for p in glob.glob(os.path.join(VIDEO_DIR, "*.mp4")) if p not in before]
    if not new:
        print("[结果] 未在输出目录发现新成片，请检查后端日志：")
        print("       " + r"C:\qiboshi\4.0\MetaHuman-V2\resources\backend\logs\log.txt")
        return
    v = max(new, key=os.path.getmtime)
    print("[成片] {}  {} bytes  ({:.2f} MB)".format(
        v, os.path.getsize(v), os.path.getsize(v) / 1024 / 1024))
    if a.out:
        out = os.path.abspath(a.out)
        os.makedirs(os.path.dirname(out), exist_ok=True)
        shutil.copy2(v, out)
        print("[另存] " + out)


if __name__ == "__main__":
    main()
