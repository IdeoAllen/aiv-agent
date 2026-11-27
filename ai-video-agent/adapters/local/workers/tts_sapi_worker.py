"""TTS worker —— 真本地语音合成（Windows SAPI COM），零网络 / 零下载 / 零授权风险。

ADR-0015 离线自足：4.0 不可用时不再回落到 edge-tts（微软在线服务），
改用操作系统自带的 SAPI 语音引擎，通过 win32com 直接合成 wav。
- 中文语音优先（Language=804 / 名称含 Huihui / Yaoyao / Kangkang）
- 无中文语音时明确报错，不静默用英文念中文、不伪成功
- 输出统一用 ffmpeg 转 24kHz 单声道 pcm_s16le，与 4.0 链路产物对齐

由 adapters/local/engines.py 以子进程调用（hermes venv 内有 win32com）。
结果以 stdout 最后一行 JSON 返回。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path


def _ffprobe_duration(path: Path) -> float:
    try:
        r = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=nw=1:nk=1", str(path)],
            capture_output=True, text=True, timeout=20)
        return round(float(r.stdout.strip()), 2)
    except Exception:
        return 0.0


def _pick_chinese_voice(sp_voice):
    """返回中文 SAPI voice 对象；找不到返回 None（调用方明确报错）。"""
    voices = sp_voice.GetVoices()
    best = None
    for i in range(voices.Count):
        v = voices.Item(i)
        lang = str(v.GetAttribute("Language") or "")
        name = str(v.GetAttribute("Name") or "")
        if lang in ("804", "0x804") or any(
                k in name.lower() for k in ("huihui", "yaoyao", "kangkang",
                                           "chinese", "zh-cn")):
            return v
        if best is None:
            best = v
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--payload", required=True)
    p = json.loads(ap.parse_args().payload)

    out_wav = Path(p["out_wav"])
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    raw_wav = out_wav.with_name(out_wav.stem + ".sapi.wav")
    text = (p.get("text") or "").strip()
    sample_rate = int(p.get("sample_rate", 24000))
    if not text:
        raise RuntimeError("TTS 文本为空")

    import win32com.client
    stream = win32com.client.Dispatch("SAPI.SpFileStream")
    voice = win32com.client.Dispatch("SAPI.SpVoice")
    chosen = _pick_chinese_voice(voice)
    if chosen is None:
        raise RuntimeError("本机 SAPI 未安装中文语音，无法做本地中文配音")
    voice.Voice = chosen
    voice_name = str(chosen.GetAttribute("Name") or "sapi-zh")
    if p.get("rate"):
        # SAPI Rate 范围 -10..10；edge-tts 的 +20% 之类字符串只做粗映射
        try:
            pct = int(str(p["rate"]).replace("%", "").replace("+", ""))
            voice.Rate = max(-10, min(10, round(pct / 10)))
        except Exception:
            pass

    # SSFMCreateForWrite = 3；SAPI 直接写 wav，再由 ffmpeg 统一采样率
    stream.Open(str(raw_wav), 3)
    voice.AudioOutputStream = stream
    t0 = time.time()
    voice.Speak(text)
    stream.Close()
    synth_sec = round(time.time() - t0, 2)

    if not raw_wav.is_file() or raw_wav.stat().st_size < 1000:
        raise RuntimeError("SAPI 未产出有效 wav")

    subprocess.run(
        [p.get("ffmpeg", "ffmpeg"), "-y", "-loglevel", "error",
         "-i", str(raw_wav), "-ar", str(sample_rate), "-ac", "1",
         "-c:a", "pcm_s16le", str(out_wav)],
        check=True, capture_output=True, text=True, timeout=60)
    duration = _ffprobe_duration(out_wav)
    try:
        raw_wav.unlink()
    except Exception:
        pass

    print(f"[tts-sapi] voice={voice_name} synth={synth_sec}s wav={duration}s",
          file=sys.stderr)
    print(json.dumps({
        "ok": True, "wav": str(out_wav),
        "duration": duration, "sample_rate": sample_rate,
        "size": out_wav.stat().st_size, "elapsed_sec": synth_sec,
        "voice": voice_name, "text_chars": len(text),
        "engine": "sapi-local", "network": False,
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        print(f"[tts-sapi] {type(e).__name__}: {e}", file=sys.stderr)
        print(json.dumps({"ok": False, "error": f"{type(e).__name__}: {e}"},
                         ensure_ascii=False))
        sys.exit(0)
