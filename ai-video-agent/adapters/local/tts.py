"""配音 · local 真实实现（ADR-0006 / ADR-0015 修订）。

两级引擎：
1. 4.0 在线 → 代理 IndexTTS2 声音克隆（可透传情感/停顿/整段或逐句生成）；
2. 4.0 离线 → 本机 SAPI 中文语音（零网络、零下载；ADR-0015 默认）。
   仅当显式 AIV_TTS_ENGINE=online|auto 时才可能走 edge-tts 且标注 network。
主后端不装重依赖，经 engines.py 子进程调用本机已有 venv 的 worker。

统一签名 run(ctx) -> Artifacts：provider 恒为 None；usage_units 恒为 0。
输入文本优先级：params.text / rewritten_text / source_text → 上游 ASR 的 SRT 兜底。
输出：wav（files.wav）+ 音频元数据（payload，含实际生效的情感配置）。
"""
from __future__ import annotations

import re
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from . import engines
from ..contracts.model import Artifacts, Error, Files, Metadata
from ..cloud import minimax_tts


def _is_minimax(params: dict) -> bool:
    """所选大模型归一化为 MiniMax / 海螺（前端 audio.model）。

    但所选音色已标注为百炼系统音色（params.tts_voice_provider=dashscope）时
    不再走 MiniMax：那不是 MiniMax 的音色名，投过去只会得到无效音色错误。
    """
    if str(params.get("tts_voice_provider") or "").strip().lower() == "dashscope":
        return False
    m = str(params.get("tts_model") or "").strip().lower()
    return m in ("minimax", "海螺", "minimax speech", "speech")


def _minimax_key() -> str:
    try:
        from license import keyring
        return str(keyring.get_api_key("minimax") or "").strip()
    except Exception:
        return ""


def _wav_duration(wav: str) -> float:
    try:
        r = subprocess.run(
            [engines.DEFAULT_FFMPEG, "-i", wav, "-f", "null", "-"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=60)
        m = re.search(r"time=(\d+):(\d+):(\d+\.?\d*)", r.stderr or "")
        if m:
            return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    except Exception:
        pass
    return 0.0


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _out_dir(ctx: dict) -> Path:
    d = ctx.get("artifacts_dir")
    if d:
        p = Path(d)
        p.mkdir(parents=True, exist_ok=True)
        return p
    return Path(tempfile.mkdtemp(prefix="aiv-tts-"))


def _from_srt(ctx: dict) -> str:
    """上游只给了 files 字典时，从 SRT 抽取纯文本（scheduler 的 inputs 形态）。"""
    for files in (ctx.get("inputs") or {}).values():
        if not isinstance(files, dict) or not files.get("srt"):
            continue
        p = Path(files["srt"])
        if not p.is_file():
            continue
        lines = [l.strip() for l in p.read_text(
            encoding="utf-8", errors="replace").splitlines()]
        text = "".join(l for l in lines
                       if l and not l.isdigit() and "-->" not in l)
        if text.strip():
            return text.strip()
    return ""


def _pick_text(ctx: dict) -> str:
    params = ctx.get("params") or {}
    for key in ("text", "rewritten_text", "source_text"):
        v = params.get(key)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return _from_srt(ctx)


def _pick_voice(ctx: dict) -> Optional[str]:
    """只接受 edge-tts 格式的音色名；项目里的中文音色名不误传给引擎。"""
    params = ctx.get("params") or {}
    for key in ("tts_voice", "edge_voice"):
        v = params.get(key)
        if isinstance(v, str) and "-" in v:
            return v
    return None


def _voice_label(vid: str) -> str:
    """voice_id → 音色显示名（4.0 getSelectedVoiceOption().name 语义）。

    例：voice:voices:深夜电台女1.WAV → 深夜电台女1。仅用于按语言/性别
    线索在本机 SAPI 已安装语音里做最接近的选择，不冒充声音克隆。
    """
    name = str(vid or "").split(":")[-1]
    return Path(name).stem or name


def _edge_voice_for(vid: str) -> str:
    """ADR-0064：所选音色 -> edge-tts 中文音色（4.0 prompt_audio 语义）。

    4.0 在线音色服务按参考音频复刻音色；本机零配置没有声音克隆引擎，
    但包内已带 edge-tts 的中文多音色（男/女/播报）。按音色名线索映射，
    让「选的音色」真实改变听感，而不是全部落成同一个系统女声。
    如实回报实际发音人，不冒充 1:1 声音克隆。
    """
    name = _voice_label(vid)
    # ADR-0069: 8 zh-CN voices ship with the bundled edge-tts. Keep the
    # ADR-0064 base mapping but spread the 11 bundled voice names across
    # distinct speakers so choosing another timbre is actually audible.
    if any(k in name for k in ("新闻", "气象")):
        # ADR-0075：4.0 prompt_audio 按参考音频复刻音色，性别是最基本的语义。
        # 「新闻播音女-成熟」「气象主持人女」是女声音色，此前被「新闻/气象」
        # 风格词抢先命中，落到 zh-CN-YunyangNeural（Male），听感与试听样本
        # 相反。性别线索优先于风格线索，如实回报实际发音人。
        if any(k in name for k in ("女", "性感")):
            return "zh-CN-XiaoxiaoNeural"    # 女声播报（Female）
        return "zh-CN-YunyangNeural"        # news / weather anchor (Male)
    if any(k in name for k in ("深夜", "电台")):
        return "zh-CN-XiaoyiNeural"         # late-night / radio, bright female
    if any(k in name for k in ("男", "中年", "成哥")):
        return "zh-CN-YunjianNeural"         # ADR-0064 male
    if any(k in name for k in ("女", "性感")):
        return "zh-CN-XiaoxiaoNeural"        # ADR-0064 female
    return "zh-CN-YunxiNeural"               # default young male


def _failed(job_id: str, stage: str, code: str, message: str) -> Artifacts:
    return Artifacts(
        job_id=job_id, profile_source="local", provider=None,
        metadata=Metadata(stage=stage, created_at=_now()),
        error=Error(code=code, retryable=False, message=message[:800]))


def _voice_asset(ctx: dict) -> Optional[tuple]:
    """项目选择的音色 → (媒体子目录, 文件名)，用于 4.0 声音克隆。

    ADR-0089：voice_id 有两种来源——内置音色 ``voice:voices:xxx`` 与用户
    上传的本地声音 ``voice:voice_samples:xxx``。此前只查 voices/ 目录，用户
    上传的音色找不到 → prompt_audio 为空 → 克隆接口直接拒绝 → 静默降级
    edge-tts，表现为「选了音色、生成的声音却不是它」。两个目录都查，URL
    前缀按实际子目录走（/media/voices/ 或 /media/voice_samples/）。
    """
    params = ctx.get("params") or {}
    parts = str(params.get("voice_id") or "").split(":")
    name = parts[-1]
    folder = (parts[1] if len(parts) >= 3
              and parts[1] in ("voices", "voice_samples") else "voices")
    if not name:
        return None
    if (engines.STATIC_MEDIA_DIR / folder / name).is_file():
        return folder, name
    return None


def _state_voice_field(voice_id: str, field: str) -> str:
    """ADR-0115：从 media_state/state.json 反查用户上传音色的指定字段。

    与 scheduler._avatar_asset 同口径（DATA_DIR/media_state/state.json），
    但 adapters 层不 import app.config，改用 video_fx.resolve_media 同款的
    AIV_DATA_DIR 环境变量 + 包内 data 回落，避免跨包耦合与循环导入。
    """
    import json
    import os
    vid = str(voice_id or "").strip()
    if not vid:
        return ""
    files = []
    # ADR-0117：优先当前 uid 的分片 state（服务器多用户态）；
    # 单机态 identity.state_file() == config.DATA_DIR/media_state/state.json，零回归。
    try:
        from app import identity
        files.append(identity.state_file())
    except Exception:
        pass
    env = os.environ.get("AIV_DATA_DIR", "").strip()
    if env:
        files.append(Path(env) / "media_state" / "state.json")
    files.append(Path(__file__).resolve().parents[2] / "data" / "media_state" / "state.json")
    for sf in files:
        if not sf.is_file():
            continue
        try:
            data = json.loads(sf.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        item = next((v for v in (data.get("voices") or [])
                     if str(v.get("id") or "") == vid), None)
        if item:
            return str(item.get(field) or "")
    return ""


def _state_voice_url(voice_id: str) -> str:
    return _state_voice_field(voice_id, "url")


def _resolve_prompt(ctx: dict) -> tuple:
    """ADR-0115：返回 (prompt_audio_url, folder, name, has_asset)。

    优先级：
      ① 内置音色（_voice_asset 既有逻辑，逐字不动）→ /media/<folder>/<file>；
      ② 用户上传音色（voice-u-* 或任意 state.voices 里的 id）→ 反查 state 的
         url（/media-uploads/assets/xxx.wav），经 video_fx.resolve_media 校验
         本机文件真实存在后，转成兼容引擎可回拉的绝对 URL；
      ③ 都没有 → 空串（与历史「无参考音频」行为一致，不伪造）。
    返回结构后两字段供 metadata/payload 如实标注，内置音色下标语义不变。
    """
    from . import m40, video_fx
    asset = _voice_asset(ctx)
    if asset:
        return m40.voice_url(asset[1], asset[0]), asset[0], asset[1], True
    params = ctx.get("params") or {}
    vid = str(params.get("voice_id") or "").strip()
    url = _state_voice_url(vid)
    if url and video_fx.resolve_media(url):
        abs_url = m40.media_url(url)
        if abs_url:
            return abs_url, "uploads", vid, True
    return "", "", "", False


def _resolve_ref_path(ctx: dict) -> tuple:
    """ADR-0125：音色 = 动态组成元素，按 voice_id 运行时解析参考音频本机路径。

    与 _resolve_prompt 同口径但返回真实文件（克隆引擎要读字节，不是 URL）：
      ① 内置音色 voices/；② 用户上传音色 voice_samples/ 或 media_state state；
      ③ 都没有 → 空（不伪造，回落既有链路）。
    """
    from . import video_fx
    params = ctx.get("params") or {}
    asset = _voice_asset(ctx)
    if asset:
        p = engines.STATIC_MEDIA_DIR / asset[0] / asset[1]
        if p.is_file():
            return str(p), asset[1], asset[0]
    vid = str(params.get("voice_id") or "").strip()
    url = _state_voice_url(vid)
    if url:
        p = video_fx.resolve_media(url)
        if p:
            return str(p), vid, "uploads"
    return "", "", ""


def _auto_ref_text(ref_path: str, language: str, out_dir: Path) -> str:
    """参考音频缺转写稿时，用本地 ASR（engines.asr 子进程兜底）自动转写。

    失败 / 引擎不可用一律回落空串 → 克隆引擎退回 xvec 模式，不卡死、不伪造。
    """
    if not ref_path:
        return ""
    try:
        txt = out_dir / "ref_asr.txt"
        srt = out_dir / "ref_asr.srt"
        r = engines.asr(audio=ref_path, out_srt=str(srt), out_txt=str(txt),
                        language=language or "zh", timeout=180)
        return str(r.get("text") or "").strip()
    except engines.EngineError:
        return ""
    except Exception:
        return ""


def run(ctx: dict) -> Artifacts:
    """ctx: {job_id, stage, params, inputs, artifacts_dir, ...}"""
    job_id = ctx.get("job_id", "")
    stage = ctx.get("stage") or ctx.get("adapter") or "tts"
    params = ctx.get("params") or {}
    text = _pick_text(ctx)
    if not text:
        return _failed(job_id, stage, "INPUT_MISSING",
                       "TTS 需要配音文本（params.text / rewritten_text / 上游 ASR 的 SRT）")

    out = _out_dir(ctx)
    wav = out / "tts.wav"

    # ⓪' ADR-0125：可插拔声音克隆（本机自部署开源权重 / 客户自费云 API）。
    #    零配置时 enabled()=False，本分支完全不执行，既有链路逐字零回归。
    #    音色按 voice_id 动态加载参考音频；失败统一回落，绝不卡死、绝不伪造。
    from . import tts_clone
    clone_note = ""
    if tts_clone.enabled():
        ref_path, ref_name, ref_folder = _resolve_ref_path(ctx)
        if ref_path:
            try:
                vid = str(params.get("voice_id") or "")
                ref_text = _state_voice_field(vid, "ref_text")
                ref_source = "manual" if ref_text else "none"
                if not ref_text:
                    language = str(params.get("tts_language")
                                   or params.get("language") or "zh")
                    ref_text = _auto_ref_text(ref_path, language, out)
                    if ref_text:
                        ref_source = "asr"
                info = tts_clone.run(
                    text=text, ref_audio=ref_path, out_wav=str(wav),
                    ffmpeg=engines.DEFAULT_FFMPEG,
                    voice_id=vid,
                    job_tag=str(job_id),
                    ref_text=ref_text,
                    emo=str(params.get("tts_emotion") or ""),
                    tts_type=str(params.get("tts_generate_type") or "direct"),
                    speed=float(params.get("tts_speed") or 1.0),
                    pause1=float(params.get("pause_in_sentence") or 0),
                    pause2=float(params.get("pause_between_sentences") or 0))
                dur = _wav_duration(str(wav))
                # 字幕与这份配音同源：合成完顺手产出 SRT，剪辑直接用它烧录。
                from .editor import write_tts_srt
                srt_path, srt_source = write_tts_srt(text, dur, out)
                return Artifacts(
                    job_id=job_id, profile_source="local", provider=None,
                    files=Files(wav=str(wav), srt=srt_path or None),
                    metadata=Metadata(stage=stage, voice_id=ref_name,
                                      duration=dur, created_at=_now()),
                    payload={
                        "voice_id": str(params.get("voice_id") or ""),
                        "voice_selected": str(params.get("voice_id") or ""),
                        "voice_applied": ref_name,
                        "voice_folder": ref_folder,
                        "voice_from_upload": ref_folder == "uploads",
                        "voice_clone_supported": True,
                        "engine": info.get("engine"),
                        "engine_source": info.get("engine_source"),
                        "network": bool(info.get("network")),
                        "provider": info.get("provider"),
                        "ref_audio": info.get("ref_audio"),
                        "ref_text_source": ref_source,
                        "params_applied": {"voice_clone_supported": True,
                                           "emotion_supported": False},
                        "vocal_expressivity": {"voice_clone_supported": True,
                                               "emotion_supported": False},
                        "elapsed_sec": info.get("elapsed_sec"),
                        "duration": dur, "real": True, "degraded": False,
                        "subtitle_source": srt_source or "none",
                    })
            except Exception as e:
                clone_note = (f"；声音克隆未成功（{str(e)[:200]}），"
                              "已回落本地兜底")

    # ⓫ MiniMax 云直连：所选大模型归一化为 MiniMax 且已配 Key，走原生协议
    #    复刻 + T2A；失败统一回落既有本地兜底，绝不卡死、绝不伪造。
    if _is_minimax(params) and _minimax_key():
        try:
            art = minimax_tts.run({**ctx, "params": params})
            if art.error is None:
                return art
            clone_note = (f"；MiniMax 云配音未成功（{art.error.message[:160]}），"
                          "已回落本地兜底")
        except Exception as e:
            clone_note = (f"；MiniMax 云配音未成功（{str(e)[:160]}），"
                          "已回落本地兜底")

    # ① 兼容引擎增强（ADR-0009 首选）：IndexTTS2 声音克隆（参考音色复刻）；
    #    参考实现后端不在 → 自动拉起（能照搬就不自己开发）
    from . import m40
    if m40.ensure_running() and m40.tts_ready():
        # ADR-0115：内置音色走既有 /media/<folder>/<file>；用户上传音色
        # （voice-u-*）反查 state.voices 的 /media-uploads/ url 并校验本机
        # 文件存在后，转成引擎可回拉绝对 URL，真作为 IndexTTS2 参考音频。
        # 此前上传音色一律解析失败 → prompt_audio 空 → 静默降级，听到的
        # 不是所选音色。
        prompt_url, voice_folder, voice_name, has_asset = _resolve_prompt(ctx)
        # ADR-0015 补充：4.0 音频侧有情感(feelOptions 6 种 / miniMaxEmotion
        # 10 种)、句中/句间停顿、整段/逐句生成。此前 emotion 形参恒空、pause
        # 恒 0、tts_type 写死 direct —— 声音表现力被静默关掉。现从 params
        # 透传并把生效配置写入 payload；未配置时保持原默认，行为不变。
        emo = str(params.get("tts_emotion") or "")
        p1 = float(params.get("pause_in_sentence") or 0)
        p2 = float(params.get("pause_between_sentences") or 0)
        tts_type = str(params.get("tts_generate_type") or "direct")
        speed = float(params.get("tts_speed") or 1.0)
        vocal = {"emotion": emo, "pause1": p1, "pause2": p2,
                 "tts_type": tts_type, "speed": speed}
        t0 = time.time()
        url = m40.tts(text=text, prompt_audio_url=prompt_url,
                      emotion=emo, pause1=p1, pause2=p2,
                      tts_type=tts_type, speed=speed)
        if url and m40.download(url, str(wav)):
            dur = _wav_duration(str(wav))
            from .editor import write_tts_srt
            srt_path, srt_source = write_tts_srt(text, dur, out)
            return Artifacts(
                job_id=job_id, profile_source="local", provider=None,
                files=Files(wav=str(wav), srt=srt_path or None),
                metadata=Metadata(stage=stage,
                                  voice_id=(voice_name if has_asset else "克隆"),
                                  duration=dur, created_at=_now()),
                payload={
                    "voice_id": voice_name if has_asset else None,
                    "voice_folder": voice_folder if has_asset else None,
                    "prompt_audio_url": prompt_url or None,
                    "voice_from_upload": bool(has_asset and voice_folder == "uploads"),
                    "engine": "compat/IndexTTS2 声音克隆（兼容引擎增强）",
                    "engine_source": "compat",
                    "vocal_expressivity": vocal,
                    "elapsed_sec": round(time.time() - t0, 1),
                    "duration": dur, "real": True,
                    "subtitle_source": srt_source or "none",
                })

    # ② 兜底：本机 SAPI 中文语音（ADR-0015 默认，零网络 / 零下载 / 零授权风险）
    #    仅当显式 AIV_TTS_ENGINE=online|auto 时才可能走 edge-tts，且明确标注 network。
    fallback_reason = ("4.0 IndexTTS2 未就绪（后端未在线/引擎未开/克隆或下载失败）；"
                       f"4.0 最近错误：{m40.last_error() or '无'}") + clone_note
    # ADR-0061：4.0 generateAudio() 把 prompt_audio / speed / vol / pitch /
    #    emo / tts_type / pause 全量提交给合成服务。此前这条兜底链路把用户
    #    选的音色与「声音参数」弹层的全部控件丢掉了（只传 text/out_wav/
    #    voice），表现为「选了音色、调了语速音量都不生效」。现按 4.0 参数链
    #    全量透传：本机 SAPI 能等效生效的（语速/音量/停顿/逐句）真实作用于
    #    wav；不能等效的（声音克隆/情感/大模型/语言）如实标注，绝不伪造。
    speed = float(params.get("tts_speed") or 1.0)
    volume = float(params.get("tts_volume") or 1.0)
    p1 = float(params.get("pause_in_sentence") or 0)
    p2 = float(params.get("pause_between_sentences") or 0)
    tts_type = str(params.get("tts_generate_type") or "direct")
    emo = str(params.get("tts_emotion") or "")
    voice_selected = str(params.get("voice_id") or "")
    applied = {"speed": speed, "volume": volume,
               "pause_in_sentence": p1, "pause_between_sentences": p2,
               "tts_type": tts_type,
               "emotion": emo, "emotion_supported": False,
               "voice_clone_supported": False}
    try:
        r = engines.tts(text=text, out_wav=str(wav),
                        voice=_pick_voice(ctx) or _edge_voice_for(voice_selected),
                        rate=f"{(speed - 1.0) * 100:+.0f}%", volume=volume,
                        pause_in=p1, pause_between=p2, tts_type=tts_type,
                        voice_hint=_voice_label(voice_selected))
    except engines.EngineError as e:
        return _failed(job_id, stage, "ENGINE_UNAVAILABLE",
                       f"{fallback_reason}；兜底引擎亦失败：{e}")

    is_online = bool(r.get("network"))
    applied.update(r.get("applied") or {})      # worker 回报的真实生效值
    # 时长一律以写出的音频文件为准：worker 回报的 duration 偶尔是错的量级
    # （实测 payload.duration=44739，实际 wav 只有 23.5 秒），下游字幕与
    # 画中画都按它排版，必须当场纠正。
    dur = _wav_duration(str(wav)) or float(r.get("duration") or 0)
    from .editor import write_tts_srt
    srt_path, srt_source = write_tts_srt(text, dur, out)
    return Artifacts(
        job_id=job_id, profile_source="local", provider=None,
        files=Files(wav=str(wav), srt=srt_path or None),
        metadata=Metadata(stage=stage,
                          voice_id=voice_selected or r.get("voice", "default"),
                          duration=dur,
                          sample_rate=r.get("sample_rate", 24000),
                          created_at=_now()),
        payload={
            # 4.0 prompt_audio 语义：用户实际选的音色，真实进入产物参数
            "voice_id": voice_selected,
            "voice_selected": voice_selected,
            "voice_applied": r.get("voice"),   # 本机实际发音人（如实）
            "voice_clone_supported": False,    # 本机离线 SAPI 无声音克隆引擎
            "params_applied": applied,
            "vocal_expressivity": applied,     # 与兼容引擎分支同名字段
            # ADR-0036：4.0 audio「大模型 / 语言」控件如实标注。本机
            # SAPI 不按 MiniMax 维度分派，这里只记录选择、不伪装已生效。
            "tts_model": str(params.get("tts_model") or ""),
            "tts_lang": str(params.get("tts_lang") or "普通话"),
            "engine": r.get("engine") or "sapi-local + ffmpeg pcm_s16le",
            "engine_source": "online" if is_online else "local",
            "network": is_online,
            "degraded": True, "degraded_reason": fallback_reason,
            "fallback_note": ("使用在线中文多音色（按所选音色映射，非声音克隆，需联网）" if is_online
                              else "使用本机 SAPI 预置语音，零网络零下载；"
                                   "本机仅 1 个中文语音，所选音色无法复刻，已如实回报实际发音人"),
            "elapsed_sec": r.get("elapsed_sec"),
            "text_chars": r.get("text_chars"),
            "duration": dur,
            "subtitle_source": srt_source or "none",
        },
    )
