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


def _ffprobe_duration(path: Path, ffprobe: str = "ffprobe") -> float:
    try:
        r = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries", "format=duration",
             "-of", "default=nw=1:nk=1", str(path)],
            capture_output=True, text=True, timeout=20)
        return round(float(r.stdout.strip()), 2)
    except Exception:
        return 0.0


def _pick_chinese_voice(sp_voice, hint=""):
    """按 4.0 prompt_audio 语义，用所选音色名做线索挑本机已安装语音。

    本机离线 SAPI 只有系统预置语音（如 Huihui 中文 / Zira 英文），无法做
    声音克隆；这里让「选择的音色」真实参与发音人选择，并把实际发音人如实
    回报，绝不冒充 1:1 复刻。返回 (voice, name)，无中文语音返回 None。
    """
    voices = sp_voice.GetVoices()
    items = []
    for i in range(voices.Count):
        v = voices.Item(i)
        items.append((v, str(v.GetAttribute("Name") or ""),
                      str(v.GetAttribute("Language") or "")))
    zh = [x for x in items if x[2] in ("804", "0x804") or any(
        k in x[1].lower() for k in ("huihui", "yaoyao", "kangkang",
                                    "chinese", "zh-cn"))]
    if not zh:
        return None
    h = (hint or "").lower()
    if any(k in h for k in ("english", "英文", "english")):
        zh_names = {x[1] for x in zh}
        other = [x for x in items if x[1] not in zh_names]
        if other:
            return other[0][0], other[0][1]
    for x in zh:
        if any(k in h for k in ("男", "male", "kangkang")) and "kangkang" in x[1].lower():
            return x[0], x[1]
    return zh[0][0], zh[0][1]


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
    picked = _pick_chinese_voice(voice, str(p.get("voice_hint") or ""))
    if picked is None:
        raise RuntimeError("本机 SAPI 未安装中文语音，无法做本地中文配音")
    chosen, voice_name = picked
    voice.Voice = chosen
    applied_rate, applied_volume = 0, 100
    # ADR-0061：语速（4.0 speed / MiniMax speechRates）
    if p.get("rate"):
        # SAPI Rate 范围 -10..10；rate 形如 +50% / -30%
        try:
            pct = int(str(p["rate"]).replace("%", "").replace("+", ""))
            applied_rate = max(-10, min(10, round(pct / 10)))
            voice.Rate = applied_rate
        except Exception:
            pass
    # ADR-0061：音量（4.0 vol / MiniMax volumes），SAPI Volume 0..100
    if p.get("volume") is not None:
        try:
            applied_volume = max(0, min(100, int(round(float(p["volume"]) * 100))))
            voice.Volume = applied_volume
        except Exception:
            pass

    # ADR-0061：句中/句间停顿（4.0 pause.pause1/pause2）+ 逐句生成
    # （tts_type=pro）。用 SAPI SSML <silence msec>，SVSFIsXML=8；任何异常
    # 回落纯文本朗读并如实回报未生效，绝不静默伪造。
    p1 = float(p.get("pause_in") or 0)
    p2 = float(p.get("pause_between") or 0)
    tts_type = str(p.get("tts_type") or "direct")
    ms1, ms2 = int(p1 * 1000), int(p2 * 1000)
    if tts_type == "pro" and ms2 <= 0:
        ms2 = 300
    speak_text, use_xml = text, False
    if ms1 > 0 or ms2 > 0:
        try:
            import re
            from xml.sax.saxutils import escape
            out = []
            for seg in re.split(r"([，。！？；、,.!?;])", text):
                if not seg:
                    continue
                out.append(escape(seg))
                if seg in "，,、" and ms1:
                    out.append(f'<silence msec="{ms1}"/>')
                elif seg in "。！？；.!?;" and ms2:
                    out.append(f'<silence msec="{ms2}"/>')
            # SAPI5 的 SVSFIsXML 只认裸 <speak>；带 version/xml:lang 属性
            # 会把整段当普通文本朗读，<silence> 被静默丢弃（实测时长不变）。
            speak_text = "<speak>" + "".join(out) + "</speak>"
            use_xml = True
        except Exception:
            speak_text, use_xml = text, False

    # SSFMCreateForWrite = 3；SAPI 直接写 wav，再由 ffmpeg 统一采样率
    stream.Open(str(raw_wav), 3)
    voice.AudioOutputStream = stream
    t0 = time.time()
    if use_xml:
        try:
            voice.Speak(speak_text, 8)      # SVSFIsXML
        except Exception:
            voice.Speak(text)
            use_xml = False
    else:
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
    duration = _ffprobe_duration(out_wav, p.get("ffprobe") or "ffprobe")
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
        # 真实生效值回传给 adapter，写进 payload 供追溯/验收
        "applied": {"voice": voice_name, "rate": applied_rate,
                    "volume": applied_volume,
                    "pause_in_ms": ms1 if use_xml else 0,
                    "pause_between_ms": ms2 if use_xml else 0,
                    "tts_type": tts_type, "ssml": use_xml},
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
