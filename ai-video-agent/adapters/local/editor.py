"""剪辑/字幕/封面 · local 真实实现（ADR-0008）。

- editor（默认）：数字人口播视频 + SRT 字幕烧录（libass）+ 可选 BGM 混音
  → 1080x1920 成片。没有口播视频时，用配音+字幕合成墨色底「图文成片」，
  同样真实可用（口播内容零丢失）。
- cover（mode=cover）：成片首帧 + 标题 → Pillow 渲染 1080x1920 封面 PNG。

统一签名 run(ctx) -> Artifacts。provider None；usage_units 0。
"""
from __future__ import annotations

import json
import re
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from . import engines
from . import video_fx  # ADR-0036 逐帧复刻 4.0 videoClip 真实出片效果层
from ..contracts.model import Artifacts, Error, Files, Metadata

STATIC_MEDIA = engines.STATIC_MEDIA_DIR


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _out_dir(ctx: dict) -> Path:
    d = ctx.get("artifacts_dir")
    if d:
        p = Path(d)
        p.mkdir(parents=True, exist_ok=True)
        return p
    return Path(tempfile.mkdtemp(prefix="aiv-edit-"))


def _failed(job_id: str, stage: str, code: str, message: str) -> Artifacts:
    return Artifacts(
        job_id=job_id, profile_source="local", provider=None,
        metadata=Metadata(stage=stage, created_at=_now()),
        error=Error(code=code, retryable=False, message=message[:800]))


# ---------- 输入收集 ----------

def _pick_mp4(ctx: dict) -> Optional[str]:
    inputs = ctx.get("inputs") or {}
    files = inputs.get("avatar") or {}
    v = files.get("mp4")
    if v and Path(v).is_file():
        return str(v)
    params = ctx.get("params") or {}
    v = params.get("video_path")
    if v and Path(v).is_file():
        return str(v)
    return None


def _pick_wav(ctx: dict) -> Optional[str]:
    inputs = ctx.get("inputs") or {}
    for stage in ("tts", "asr"):
        files = inputs.get(stage) or {}
        v = files.get("wav")
        if v and Path(v).is_file():
            return str(v)
    return None


def _pick_srt(ctx: dict) -> tuple:
    """外部显式给出的 SRT → (路径, 来源标签)。

    只有两处：params.srt_path（调用方直接指定）与上游 ASR 产物。ASR 产物
    是否是合格的字幕源还要再经 ``_srt_usable`` 判定 —— 云 ASR 不返回时间轴时
    它只有开头一两句，不能直接拿去烧成片。
    """
    params = ctx.get("params") or {}
    v = params.get("srt_path")
    if v and Path(v).is_file():
        return str(v), "srt-path"
    inputs = ctx.get("inputs") or {}
    files = inputs.get("asr") or {}
    v = files.get("srt")
    if v and Path(v).is_file():
        return str(v), "asr"
    return "", ""


def _pick_tts_srt(ctx: dict) -> tuple:
    """TTS 阶段产出的字幕 → (路径, 来源标签)。

    这是最该优先用的字幕源：文字就是用户真正听到的那份配音文案，逐字一致。
    文件名区分时间轴精度（align=云端词级时间轴，estimate=按字数估算），
    在 ``subtitle_source`` 里如实标注，不把估算说成对齐。
    """
    files = (ctx.get("inputs") or {}).get("tts") or {}
    v = str(files.get("srt") or "")
    if not v or not Path(v).is_file():
        return "", ""
    name = Path(v).name.lower()
    if "align" in name:
        return v, "tts-align"
    if "estimate" in name:
        return v, "tts-estimate"
    return v, "tts"


def _bgm_path(params: dict) -> Optional[str]:
    if not params.get("bgm_on", True):
        return None
    u = params.get("bgm_url") or params.get("bgm")
    if not u:
        return None
    # URL → 本机路径（/media/xxx → static_media/xxx）
    p = Path(re.sub(r"^/media/", "", str(u)))
    for base in (STATIC_MEDIA, engines.STATIC_MEDIA_DIR):
        c = base / p
        if c.is_file():
            return str(c)
    if Path(str(u)).is_file():
        return str(u)
    return None


def _first_bgm() -> Optional[str]:
    """模板自带「背景音乐」而用户未另选时，取随包第一首 BGM。

    ADR-0090：零配置客户包随包 8 首 BGM，路径全部包内相对，无绝对路径依赖。
    """
    d = Path(STATIC_MEDIA) / "bgm"
    if not d.is_dir():
        return None
    for p in sorted(d.iterdir()):
        if p.is_file() and p.suffix.lower() in (".mp3", ".wav", ".m4a", ".aac", ".flac"):
            return str(p)
    return None


# ---------- 零配置字幕装配（ADR-0090）----------

def _wav_data_offset(head: bytes) -> Optional[int]:
    """RIFF 里 data 块起点的字节偏移（只看文件头一段即可，找不到返回 None）。"""
    if len(head) < 12 or head[8:12] != b"WAVE":
        return None
    off = 12
    while off + 8 <= len(head):
        cid = head[off:off + 4]
        size = int.from_bytes(head[off + 4:off + 8], "little")
        if cid == b"data":
            return off + 8
        off += 8 + size + (size & 1)
    return None


def audio_duration(wav: Optional[str]) -> float:
    """真实音频时长（秒）。优先标准库 wave，回落 ffmpeg 探测；读不到返回 0。

    4.0 getSrt 依赖云端/本机 ASR 引擎，零配置客户包两者都不随包；
    字幕必须回落到「TTS 同一份配音文本 + 这份音频的真实时长」按规则对齐，
    才不会出现示意字幕 48s 时间轴套在 5s 成片上、一条都看不见。

    头里的 ``nframes`` 不可全信：百炼写出的 wav 把 data 长度写成占位大值
    （实测 1073741773 → 算出的时长 44739 秒，实际 23 秒）。以文件真实字节
    数为准取较小值，字幕与画中画的时间轴才不会整体放大。
    """
    if not wav or not Path(wav).is_file():
        return 0.0
    try:
        import wave
        with wave.open(str(wav), "rb") as wf:
            fr, nf = wf.getframerate(), wf.getnframes()
            ch, sw = wf.getnchannels(), wf.getsampwidth()
        if fr > 0 and ch > 0 and sw > 0:
            try:
                with open(str(wav), "rb") as f:
                    head = f.read(4096)
                off = _wav_data_offset(head)
                if off is not None:
                    have = max(0, Path(wav).stat().st_size - off)
                    nf = min(nf, have // (ch * sw))
            except OSError:
                pass
            if nf > 0:
                return round(nf / float(fr), 3)
    except Exception:
        pass
    try:
        r = subprocess.run([engines.DEFAULT_FFMPEG, "-i", str(wav),
                            "-f", "null", "-"],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=60)
        hits = re.findall(r"time=(\d+):(\d+):(\d+\.?\d*)", r.stderr or "")
        if hits:
            h, mi, s = hits[-1]
            return round(int(h) * 3600 + int(mi) * 60 + float(s), 3)
    except Exception:
        pass
    return 0.0


def _srt_ts(t: float) -> str:
    ms = max(0, int(round(t * 1000)))
    h, rem = divmod(ms, 3600000)
    mi, rem = divmod(rem, 60000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{mi:02d}:{s:02d},{ms:03d}"


def align_srt(text: Any, duration: float, out_path: str,
              max_chars: int = 18) -> bool:
    """把配音文本按 4.0 max_word_count_per_line 口径分句，按字数为比例
    铺到 [0, duration] 上，产出与音频对齐的 SRT。

    不伪造识别结果：文字只来自 TTS 用的同一份文案，时间轴只来自真实
    音频时长。供 Step4「生成字幕」(asr stage) 与 editor 自动装配共用。
    """
    clean = re.sub(r"\s+", "", str(text or ""))
    if not clean or duration <= 0:
        return False
    chunks: list = []
    # 按句末标点切条，但标点跟着上一句走 —— 各条拼回来必须与配音文案逐字
    # 一致，否则观众看到的字和听到的话对不上（字幕「错字/漏字」的观感）。
    for token in re.split(r"([。！？!?；;]+)", clean):
        if not token:
            continue
        if re.fullmatch(r"[。！？!?；;]+", token):
            if chunks:
                chunks[-1] += token
            else:
                chunks.append(token)
            continue
        seg = token
        while len(seg) > max_chars:
            cut = -1
            for i in range(min(max_chars, len(seg) - 1),
                           max(6, max_chars // 2), -1):
                if seg[i] in "，,、 ":
                    cut = i + 1
                    break
            if cut < 0:
                cut = max_chars
            chunks.append(seg[:cut])
            seg = seg[cut:]
        if seg:
            chunks.append(seg)
    if not chunks:
        return False
    total = sum(len(c) for c in chunks) or 1
    gap = min(0.12, duration / (len(chunks) * 8 + 1))
    blocks, t = [], 0.0
    for i, c in enumerate(chunks, 1):
        start = t
        if start >= duration:
            # 音频比字还短（几乎不可能）：剩余文字没有可用时间段，宁可少一条
            # 也不产出 start>end 的倒挂条目（libass 会直接丢弃/乱序）。
            break
        if i == len(chunks):
            # 末条吃掉剩余时长：字幕必须落到音频结尾，否则尾句提前消失，
            # 观感就是「最后一句没字幕」。
            end = duration
        else:
            end = min(duration, start + max(0.2, duration * len(c) / total - gap))
        end = max(end, start + 0.2)
        blocks.append(f"{i}\n{_srt_ts(start)} --> {_srt_ts(end)}\n{c}\n")
        t = end + gap
    if not blocks:
        return False
    # 写 bytes 固定 LF，避免 Windows write_text 的换行二次转换。
    Path(out_path).write_bytes("\n".join(blocks).encode("utf-8"))
    return True


def _word_span(w: dict) -> tuple:
    """词级时间轴条目 → (开始秒, 结束秒)；取不到返回 (None, None)。

    百炼 ``begin_time`` / ``end_time`` 是毫秒，其它实现（4.0 兼容引擎）的
    ``start`` / ``end`` 是秒 —— 单位不同不能混算，按字段名分别处理。
    """
    if not isinstance(w, dict):
        return None, None

    def _f(*keys) -> Optional[float]:
        for k in keys:
            v = w.get(k)
            if v in (None, ""):
                continue
            try:
                return float(v)
            except (TypeError, ValueError):
                continue
        return None

    b, e = _f("begin_time"), _f("end_time")
    if b is not None and e is not None:
        return b / 1000.0, e / 1000.0
    return _f("start", "begin"), _f("end", "stop")


def srt_from_word_times(words: list, out_path: str, duration: float = 0.0,
                        max_chars: int = 18) -> str:
    """云端返回词级时间轴 → 带真实时间的 SRT；拿不到时间戳返回空串。

    时间轴是音频本身带回来的，比按字数估算准得多，所以有就优先用。
    没有可用时间戳（某些模型/版本不返回）时返回空串，由调用方回落到
    ``align_srt`` 的估算，绝不伪造时间。
    """
    if not words:
        return ""
    rows, cur, cur_b, cur_e, n = [], [], None, None, 0
    for w in words:
        b, e = _word_span(w)
        txt = (str(w.get("text") or "") + str(w.get("punctuation") or "")) \
            if isinstance(w, dict) else ""
        if b is None or e is None or e <= b or not txt.strip():
            continue
        if cur_b is None:
            cur_b = b
        cur.append(txt)
        cur_e, n = e, n + len(txt.strip())
        if n >= max_chars:
            rows.append((cur_b, cur_e, "".join(cur)))
            cur, cur_b, cur_e, n = [], None, None, 0
    if cur:
        rows.append((cur_b, cur_e, "".join(cur)))
    out, last_end = [], 0.0
    for b, e, txt in rows:
        b = max(b, last_end)          # 单调不重叠
        if duration > 0:
            b, e = min(b, duration), min(e, duration)
        if e <= b:
            continue
        out.append(f"{len(out) + 1}\n{_srt_ts(b)} --> {_srt_ts(e)}\n{txt.strip()}\n")
        last_end = e
    if not out:
        return ""
    text = "\n".join(out)
    Path(out_path).write_bytes(text.encode("utf-8"))
    return text


def write_tts_srt(text: str, duration: float, out_dir,
                  words: Optional[list] = None) -> tuple:
    """TTS 阶段顺手产出字幕 → (srt 路径, 来源标签)。

    字幕必须来自「用户真正听到的那份配音文案」，所以由合成环节自己产出，
    而不是让剪辑去猜（此前剪辑拿原始素材的 ASR 文本顶替，文字与语音不是
    同一份，成片 23 秒只有开头 2 条字幕）。

    - 云端给了词级时间轴 → ``tts_align.srt`` / ``tts-align``（时间来自音频）
    - 只有文本 → ``tts_estimate.srt`` / ``tts-estimate``（按字数占比估算）
    返回 ("", "") 表示文本或时长不可用，交给下游兜底。
    """
    t = str(text or "").strip()
    d = float(duration or 0)
    if not t or d <= 0:
        return "", ""
    out = Path(out_dir)
    try:
        out.mkdir(parents=True, exist_ok=True)
    except OSError:
        return "", ""
    if words:
        aligned = out / "tts_align.srt"
        # 时间戳只覆盖了音频开头（云侧可能没把整段都标出来）时不算可用，
        # 否则后半段依然是没字幕，不如按字数铺满整段。
        if srt_from_word_times(list(words), str(aligned), duration=d) \
                and _srt_usable(str(aligned), d):
            return str(aligned), "tts-align"
    est = out / "tts_estimate.srt"
    if not align_srt(t, d, str(est)):
        return "", ""
    return str(est), "tts-estimate"


# ---------- 字幕：SRT → ASS ----------

def _read_srt_events(srt_path: str) -> list:
    """SRT → [(开始秒, 结束秒, 文本)]，坏块跳过。

    ADR-0090：SRT 可能来自前端提交（CRLF）或本地生成（LF），统一成 LF 再分块。
    Windows write_text 会把 \n 再转 \r\n，已含 CRLF 的文本会变成 \r\r\n，
    导致块解析失败、字幕 0 条；故按字节读取后自行归一化。
    """
    text = (Path(srt_path).read_bytes().decode("utf-8", errors="replace")
            .replace("\r\r\n", "\n").replace("\r\n", "\n").replace("\r", "\n"))
    events = []
    for b in re.split(r"\n\s*\n", text.strip()):
        lines = [l.strip() for l in b.splitlines() if l.strip()]
        if len(lines) < 2 or "-->" not in lines[1]:
            continue
        m = re.match(r"(\d+):(\d+):(\d+)[,.]?(\d+)?\s*-->\s*(\d+):(\d+):(\d+)[,.]?(\d+)?",
                     lines[1])
        if not m:
            continue
        g = [int(x or 0) for x in m.groups()]
        start = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 10 ** (len(m.group(4) or "0"))
        end = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 10 ** (len(m.group(8) or "0"))
        events.append((start, end, "\\N".join(lines[2:])))
    return events


def _srt_usable(srt_path: str, audio_sec: float = 0.0) -> bool:
    """这份 SRT 能不能当字幕源：要有正时长的条目，且覆盖到音频结尾附近。

    ASR 没返回时间轴时（百炼同步接口只回逐词文本、没有 begin/end），产物要么
    0 时长要么只有开头几条 —— 实测成片 23.5 秒、字幕最大结束 7.4 秒，后半段
    整片没字。这类 SRT 只能提供文本，不能当时间轴用。
    """
    events = _read_srt_events(srt_path)
    if not events:
        return False
    if not any(e - s > 0.05 for s, e, _c in events):
        return False
    end = max(e for _s, e, _c in events)
    # 覆盖度不到音频时长的 60% 视为「只覆盖了开头」，换更可靠的字幕源。
    if audio_sec > 0 and end < audio_sec * 0.6:
        return False
    return True


def _choose_srt(ctx: dict, wav: Optional[str], out) -> tuple:
    """挑字幕源 → (SRT 路径, 来源标签)。

    优先级（越靠前越「听到的就是看到的」）：
    ① ``params.subtitle_text``：第④步界面上手改过的全文，所见即所得；
    ② TTS 阶段产出的 SRT：文字与配音同一份，时间轴来自真实音频；
    ③ ASR 产物：必须真带时间轴且覆盖到结尾附近，且只在没有任何配音文案时用；
    ④ 配音文案 + 音频真实时长按字数估算（首条 0 开始、末条落在结尾）。
    此前只认 ③，而云 ASR 常常不返回时间轴 —— 成片 23.5 秒只有开头 2 条字幕，
    文字还是原始素材的文本、与重写后的配音对不上，这就是「字幕错了」的根因。
    """
    params = ctx.get("params") or {}
    if not bool(params.get("subtitle_on", True)):
        return "", "none"
    dur = audio_duration(wav)
    spoken = str(params.get("spoken_text") or "").strip()
    out = Path(out)
    edited = str(params.get("subtitle_text") or "").strip()
    if edited:
        p = out / "subs_edited.srt"
        p.parent.mkdir(parents=True, exist_ok=True)
        # 固定 LF 写 bytes：前端提交的 CRLF 文本经 write_text 会变 \r\r\n，
        # 曾导致 subtitle_events 恒为 0（ADR-0090 实测）。
        p.write_bytes(edited.replace("\r\n", "\n").replace("\r", "\n").encode("utf-8"))
        return str(p), "step4-generated"
    cand, src = _pick_tts_srt(ctx)
    if cand and _srt_usable(cand, dur):
        return cand, src
    # 有配音文案时不拿 ASR 文本顶替：两份文字不是同一份，宁可按文案自己估算。
    if not spoken:
        cand, src = _pick_srt(ctx)
        if cand and _srt_usable(cand, dur):
            return cand, src
    if spoken and dur > 0:
        p = out / "subs_auto.srt"
        if align_srt(spoken, dur, str(p)):
            return str(p), "tts-estimate"
    return "", "none"


def _srt_to_ass(srt_path: str, ass_path: str,
                style: Optional[dict] = None,
                anim: Optional[str] = None) -> int:
    """SRT 转 ASS（微软雅黑加粗 + 黑描边，居中下方，1080x1920）。

    style 非空时套用 4.0 明文样式模板（ADR-0014 可选启用，默认不变）。
    """
    events = _read_srt_events(srt_path)

    def ts(t: float) -> str:
        h, rem = divmod(int(t), 3600)
        mnt, sec = divmod(rem, 60)
        return f"{h}:{mnt:02d}:{sec:02d}.{int((t % 1) * 100):02d}"

    from ..contracts.rules import m40_style
    style_line = (m40_style.style_line(style) if style
                  else m40_style.DEFAULT_STYLE_LINE)
    # ADR-0036：4.0 字幕动效逐帧对齐（左/中/右覆盖 alignment；
    # 渐入弹出/强烈弹跳作为每条 Dialogue 的覆盖标签）。默认 anim 为空时
    # 下列两行等价于 no-op，ASS 内容与历史逐字一致。
    anim_ov = video_fx.ass_anim_override(anim)
    if anim_ov and anim_ov.get("align"):
        _sp = style_line.split(",")
        if len(_sp) > 18:
            _sp[18] = str(anim_ov["align"])
            style_line = ",".join(_sp)
    anim_prefix = video_fx.ass_event_prefix(anim_ov)
    ass = ["[Script Info]", "ScriptType: v4.00+",
           "PlayResX: 1080", "PlayResY: 1920", "WrapStyle: 2",
           "", "[V4+ Styles]",
           "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
           "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, "
           "ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, "
           "MarginL, MarginR, MarginV, Encoding",
           style_line,
           "", "[Events]",
           "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]
    for i, (s, e, c) in enumerate(events, 1):
        ass.append(f"Dialogue: 0,{ts(s)},{ts(e)},Default,,0,0,0,,{anim_prefix}{c}")
    Path(ass_path).write_text("\n".join(ass), encoding="utf-8")
    return len(events)


# ---------- 成片合成 ----------

def _run_ffmpeg(cmd: list, timeout: int = 900, cwd: Optional[str] = None) -> None:
    r = subprocess.run(cmd, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout,
                       cwd=cwd)
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg 失败: {(r.stderr or '')[-500:]}")


# ---------- ADR-0036：顶部标题 + 画中画后处理（默认零触发）----------

def _probe_size(path: str) -> tuple:
    """ffprobe 读素材原始宽高（4.0 前端提交 pipSourceMeta，我方后端等价探测）。"""
    try:
        r = subprocess.run(
            [engines.DEFAULT_FFPROBE, "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=width,height", "-of", "csv=p=0:s=x", path],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=60)
        m = re.search(r"(\d+)x(\d+)", (r.stdout or "").strip())
        if m:
            return int(m.group(1)), int(m.group(2))
    except Exception:
        pass
    return 0, 0


def _duration(path: str) -> float:
    """主成片时长，供「播完」(end=None) 的画中画素材限长。"""
    try:
        r = subprocess.run(
            [engines.DEFAULT_FFPROBE, "-v", "error", "-show_entries",
             "format=duration", "-of", "default=nw=1:nk=1", path],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=60)
        return max(0.0, float((r.stdout or "").strip()))
    except Exception:
        return 0.0


def _post_fx(in_mp4: str, params: dict) -> dict:
    """4.0 videoClip：顶部标题(drawtext) + 逐句画中画(overlay) 一次性合成。

    ADR-0103：画中画回归 4.0 口径 —— 逐句字幕各配一份用户素材，
    按该句 start/end 叠加（图片 -loop 成持续流、视频按句裁剪），
    布局按素材原始宽高比铺满宽度垂直居中 / 竖屏铺满全屏。
    模板不再自带 pip 预设，也不再用「成片自身画面右下角小窗」兜底
    （移除 ADR-0100 的 pipSelf 自创分支）；无逐句素材时如实不出画中画。
    单素材 pipUrl（自定义剪辑高级参数）保留为兼容入口，行为逐字不变。

    仅当 showTitle / pipRows / pipUrl 任一启用时执行；否则返回
    {"applied": False}，editor 主命令与历史逐字一致。

    ADR-0111 图层：4.0 的字幕/标题是压在画中画之上的。此前主链先把 ASS
    字幕烧进 final.mp4、_post_fx 再叠画中画，全屏素材会把字幕和顶部标题
    整个盖掉。现在 run() 在有画中画时让主链不烧字幕、把 ass 文件名通过
    _reassemble_ass 传进来，本函数在 overlay 链**末尾**统一叠加
    「顶部标题 drawtext + ASS 字幕」，图层顺序变成
    主视频 → 画中画 → 标题 → 字幕；无画中画时主链照旧烧字幕，逐字不变。
    """
    p = params or {}
    title_vfs = video_fx.title_drawtext(p, Path(in_mp4).parent)
    # 后端用 ffprobe 补素材宽高（4.0 由前端 pipSourceMeta 提交），
    # video_fx.pip_segments 保持纯函数不跑子进程。
    rows = p.get("pipRows")
    if isinstance(rows, list):
        enriched = []
        for r in rows:
            if not isinstance(r, dict):
                continue
            rr = dict(r)
            if not (rr.get("metaW") and rr.get("metaH")):
                src = video_fx.resolve_media(rr.get("file") or rr.get("url"))
                if src:
                    w, h = _probe_size(src)
                    if w and h:
                        rr["metaW"], rr["metaH"] = w, h
            enriched.append(rr)
        p = {**p, "pipRows": enriched}
    segs = video_fx.pip_segments(p)
    legacy = video_fx.pip_overlay(p) if not segs else None
    # 字幕重组（仅 run() 判定「有画中画」时下发，纯文件名 + cwd 与
    # _ass_vf 同口径，避开 Windows 盘符冒号在滤镜参数里的转义坑）。
    ass_name = str(p.get("_reassemble_ass") or "").strip()
    _font_name = str(p.get("_ass_font_name") or "")
    ass_vf = _ass_expr(ass_name, _font_name) if ass_name else None
    if not title_vfs and not segs and not legacy and not ass_vf:
        return {"applied": False}
    ffmpeg = engines.DEFAULT_FFMPEG
    out_dir = Path(in_mp4).parent
    out_mp4 = str(out_dir / "final_fx.mp4")
    cmd = [ffmpeg, "-y", "-i", in_mp4]
    # 顶部标题：fontfile 已是纯文件名，复制到产物目录（cwd 运行时查找）。
    safe_titles = list(title_vfs)
    src_font = video_fx.font_path_for(p)
    if src_font and title_vfs:
        try:
            import shutil
            dst = out_dir / Path(src_font).name
            if not dst.is_file():
                shutil.copyfile(src_font, str(dst))
        except Exception:
            safe_titles = [d.replace("fontfile='" + Path(src_font).name + "':", "")
                           for d in safe_titles]
    # ADR-0111：标题与字幕统一作为「顶层链」，在所有 overlay 之后叠加。
    vchain = ",".join(x for x in (",".join(safe_titles), ass_vf) if x)

    if segs:
        # 逐句：每句一路输入，按 start/end 裁剪并平移到主视频绝对时间轴，
        # overlay 用 enable='between(t,s,e)' 只在该句显示（4.0 逐句口径）。
        total = _duration(in_mp4) if any(s["end"] is None for s in segs) else 0.0
        # ADR-0111：[0:v] 只做基底，标题/字幕不再压在最底层，改到 overlay
        # 链末尾统一叠加，保证画中画不会盖住字幕与顶部标题。
        parts = ["[0:v]null[v0]"]
        for i, s in enumerate(segs, 1):
            st = s["start"]
            en = s["end"]
            dur = (en - st) if en is not None else max(0.5, total - st)
            dur = max(0.1, min(dur, 3600.0))
            if not s["is_video"]:
                # 图片源只有一帧，-loop 成持续视频流（4.0 docstring 实锤）
                cmd += ["-loop", "1", "-framerate", "30", "-t", f"{dur:.3f}",
                        "-i", s["path"]]
            else:
                # 素材从自身 0 秒起播、按该句时长读取；平移到主视频 st 秒
                # 由 setpts 完成。不能用 -ss st（那是素材内部 seek：短素材
                # 会被直接 seek 空，且语义上素材本应从 0 秒开始播）。
                if en is not None:
                    cmd += ["-t", f"{dur:.3f}"]
                cmd += ["-i", s["path"]]
            parts.append(
                f"[{i}:v]scale={s['w']}:{s['h']},setsar=1,"
                f"setpts=PTS-STARTPTS+{st:.3f}/TB[p{i}]")
            expr = (f"between(t,{st:.3f},{en:.3f})" if en is not None
                    else f"gte(t,{st:.3f})")
            # eof_action=pass:repeatlast=0：素材播完后该叠加层不再显示
            # （4.0「播完」= 显示到素材结束，而不是定格最后一帧到片尾）。
            parts.append(
                f"[v{i-1}][p{i}]overlay={s['x']}:{s['y']}:"
                f"eof_action=pass:repeatlast=0:enable='{expr}'[v{i}]")
        # ADR-0111：overlay 链末尾再叠顶层（标题 + 字幕），图层顺序
        # 主视频 → 画中画 → 标题 → 字幕，画中画再也盖不住字。
        if vchain:
            parts.append(f"[v{len(segs)}]{vchain}[vout]")
            vmap = "[vout]"
        else:
            vmap = f"[v{len(segs)}]"
        cmd += ["-filter_complex", ";".join(parts),
                "-map", vmap, "-map", "0:a?"]
        pip_applied = {"mode": "4.0-segments", "count": len(segs),
                       "layers": ["base", "pip", "title", "subtitle"],
                       "layouts": [{"index": s["index"], "x": s["x"], "y": s["y"],
                                    "w": s["w"], "h": s["h"],
                                    "start": s["start"], "end": s["end"]}
                                   for s in segs]}
    elif legacy:
        # 兼容：自定义剪辑高级参数里的单素材画中画，命令与历史逐字一致。
        if not legacy["is_video"]:
            cmd += ["-loop", "1", "-framerate", "30"]
        cmd += ["-i", legacy["path"]]
        scale = f"[1:v]scale={legacy['w']}:{legacy['h']}[pip]"
        pre = "[0:v]null[v0]"
        ov = (f"[v0][pip]overlay={legacy['x']}:{legacy['y']}:"
              f"shortest=1[vv]")
        tail = f"[vv]{vchain}[vout]" if vchain else None
        vmap = "[vout]" if vchain else "[vv]"
        cmd += ["-filter_complex", ";".join(x for x in (scale, pre, ov, tail) if x),
                "-map", vmap, "-map", "0:a?"]
        pip_applied = {"mode": "legacy-single", "count": 1,
                       "layers": ["base", "pip", "title", "subtitle"]}
    else:
        cmd += ["-vf", vchain]
        pip_applied = {"mode": "none", "count": 0,
                       "layers": ["base", "title", "subtitle"]}

    opts = engines.ffmpeg_video_opts(21)
    if video_fx.clip_preset(p.get("mode")) == "ultrafast":
        opts = ["ultrafast" if x == "veryfast" else x for x in opts]
    cmd += opts + ["-c:a", "aac", "-b:a", "160k",
                   "-movflags", "+faststart", out_mp4]
    _run_ffmpeg(cmd, cwd=str(out_dir))
    return {"applied": True, "out": out_mp4,
            "title": bool(safe_titles), "pip": bool(segs or legacy),
            "pip_mode": pip_applied["mode"], "pip_count": pip_applied["count"],
            "pip_layouts": pip_applied.get("layouts", []),
            "preset": video_fx.clip_preset(p.get("mode"))}


def _ass_expr(ass_name: str, font_name: str = "") -> str:
    """ADR-0115：ass 滤镜表达式（统一主链 / _post_fx 顶层重烧 / _reburn_ass）。

    ADR-0036 既有口径：绝对路径含盘符冒号转义坑多，一律相对文件名 + cwd。
    ADR-0115：选中上传字体时，run() 已把该字体复制进产物目录（即 cwd），
    此处补相对 ``fontsdir=.`` 让 libass 扫描到它（相对路径不含冒号，安全）。
    font_name 为空（内置/系统字体或未复制）时表达式与历史逐字一致。
    """
    expr = "ass=" + ass_name
    if font_name:
        expr += ":fontsdir=."
    return expr


def _ass_vf(ass: Optional[str], font_name: str = "") -> Optional[str]:
    """ass 滤镜表达式（主链）。见 _ass_expr。"""
    if not ass:
        return None
    return _ass_expr(Path(ass).name, font_name)


def _reburn_ass(mp4: str, ass_name: str, out_dir: Path,
                font_name: str = "") -> bool:
    """ADR-0111 字幕兜底：主链为让字幕置顶而跳过烧录后，若 _post_fx
    未成功应用，必须把 ASS 重烧回主链产物，绝不允许成片丢字幕。
    ADR-0115：选中上传字体时同样补相对 fontsdir（见 _ass_expr）。"""
    ffmpeg = engines.DEFAULT_FFMPEG
    tmp = str(out_dir / "final_ass.mp4")
    try:
        cmd = [ffmpeg, "-y", "-i", mp4, "-vf", _ass_expr(ass_name, font_name),
               "-map", "0:v:0", "-map", "0:a:0?",
               *engines.ffmpeg_video_opts(21),
               "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", tmp]
        _run_ffmpeg(cmd, cwd=str(out_dir))
        if Path(tmp).is_file() and Path(tmp).stat().st_size > 0:
            Path(tmp).replace(mp4)
            return True
    except Exception:
        pass
    return False


def _volume(v: Any, default: float) -> float:
    """前端 0~100 音量 → ffmpeg volume 系数，限幅防注入。"""
    try:
        return round(max(0.0, min(float(v) / 100.0, 2.0)), 3)
    except (TypeError, ValueError):
        return default


def _crf(quality: Any, default: int) -> int:
    """「低/中/高档」→ crf。中档 = 历史默认值，行为不变。"""
    return {"低档": 28, "高档": 18}.get(str(quality or ""), default)


def _clip_with_video(mp4: str, wav: Optional[str], ass: Optional[str],
                     bgm: Optional[str], out_mp4: str,
                     params: Optional[dict] = None) -> str:
    """口播视频 + 字幕 + BGM 混音 → 成片。

    ADR-0089：兼容引擎产出的 avatar.mp4 自带 16000Hz 音轨（引擎内部把配音
    二次降采样），此前成片直接 -map 0:a 沿用，听感发闷/有杂音。上游 TTS
    原始 wav（22050Hz）与画面同源同长，优先用它做音轨，保留原始采样率；
    wav 缺失时保持原行为（沿用视频音轨）。
    """
    p = params or {}
    ffmpeg = engines.DEFAULT_FFMPEG
    vvol = _volume(p.get("voice_volume"), 1.0)
    bvol = _volume(p.get("bgm_volume"), 0.25)
    crf = _crf(p.get("quality"), 21)
    cmd = [ffmpeg, "-y", "-i", mp4]
    wav_used = bool(wav and Path(wav).is_file())
    voice_idx = 0
    if wav_used:
        cmd += ["-i", wav]
        voice_idx = 1
    bgm_idx = None
    if bgm:
        cmd += ["-stream_loop", "-1", "-i", bgm]
        bgm_idx = voice_idx + 1
    vf = _ass_vf(ass, str(p.get("_ass_font_name") or ""))
    if vf:
        cmd += ["-vf", vf]
    # 音轨：bgm 时与主音轨混音（默认 bgm 25%，由 Step4 音量控件驱动）
    if bgm_idx is not None:
        src = f"[{voice_idx}:a:0]" if wav_used else "[0:a?]"
        cmd += ["-map", "0:v:0",
                "-filter_complex",
                f"{src}volume={vvol}[a0];[{bgm_idx}:a]volume={bvol}[a1];"
                "[a0][a1]amix=inputs=2:duration=first:dropout_transition=0[aout]",
                "-map", "[aout]"]
    else:
        cmd += ["-map", "0:v:0",
                "-map", (f"{voice_idx}:a:0" if wav_used else "0:a:0?")]
    # ADR-0063：字幕合成链路此前没读「剪辑方式」，用户选「快速剪辑」不生效。
    # 与后处理链路同口径：快速 → ultrafast，普通 → 保持历史 veryfast。
    opts = engines.ffmpeg_video_opts(crf)
    if video_fx.clip_preset(p.get("clip_mode") or p.get("mode")) == "ultrafast":
        opts = ["ultrafast" if x == "veryfast" else x for x in opts]
    cmd += opts + ["-c:a", "aac", "-b:a", "160k",
                   "-shortest", out_mp4]
    _run_ffmpeg(cmd, cwd=str(Path(ass).parent) if ass else None)
    return "avatar+ass"


def _clip_audio_only(wav: str, ass: Optional[str], bgm: Optional[str],
                     out_mp4: str, params: Optional[dict] = None) -> str:
    """配音 + 字幕 → 墨色底图文成片（设计语言「留白叙事」配色，无口播视频时的真实兜底）。"""
    p = params or {}
    ffmpeg = engines.DEFAULT_FFMPEG
    bvol = _volume(p.get("bgm_volume"), 0.25)
    crf = _crf(p.get("quality"), 23)
    dur_m = subprocess.run([ffmpeg, "-i", wav, "-f", "null", "-"],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=60)
    m = re.search(r"time=(\d+):(\d+):(\d+\.?\d*)", dur_m.stderr or "")
    dur = (int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
           if m else 10.0)
    vf_parts = []
    if ass:
        vf_parts.append(_ass_vf(ass, str(p.get("_ass_font_name") or "")))
    vf = ",".join(p for p in vf_parts if p) or None
    cmd = [ffmpeg, "-y", "-f", "lavfi", "-i", "color=c=0x211F1C:s=1080x1920:r=30",
           "-i", wav, "-t", f"{dur:.3f}"]
    if vf:
        cmd += ["-vf", vf]
    if bgm:
        cmd += ["-stream_loop", "-1", "-i", bgm,
                "-map", "0:v:0", "-map", "1:a:0", "-map", "2:a:0",
                "-filter_complex",
                f"[2:a]volume={bvol}[a1];[1:a][a1]amix=inputs=2:duration=first[aout]",
                "-map", "[aout]"]
    else:
        cmd += ["-map", "0:v:0", "-map", "1:a:0"]
    cmd += engines.ffmpeg_video_opts(crf) + ["-c:a", "aac", "-b:a", "160k",
                                           "-shortest", out_mp4]
    _run_ffmpeg(cmd, cwd=str(Path(ass).parent) if ass else None)
    return "audio+ass"


def _titles(params: dict) -> tuple:
    # 封面两行标题控件（ADR-0018）：用户显式填了就用填的，否则回落
    # titles[0]/titles[1]，保证默认行为不变。
    u1 = str(params.get("title1") or "").strip()
    u2 = str(params.get("title2") or "").strip()
    if u1 or u2:
        return u1, u2
    t = params.get("titles") or []
    if isinstance(t, str):
        try:
            t = json.loads(t)
        except Exception:
            t = []
    t1 = str(t[0]) if len(t) > 0 else (params.get("title") or "")
    t2 = str(t[1]) if len(t) > 1 else ""
    return t1, t2


def run(ctx: dict) -> Artifacts:
    job_id = ctx.get("job_id", "")
    stage = ctx.get("stage") or "editor"
    params = ctx.get("params") or {}
    out = _out_dir(ctx)

    # ---- mode=cover：Pillow 封面 ----
    if stage == "cover" or params.get("mode") == "cover":
        t1, t2 = _titles(params)
        if not t1:
            return _failed(job_id, stage, "INPUT_MISSING",
                           "封面需要标题：请先在第②步生成标题")
        video = _pick_mp4(ctx)
        # ADR-0076 / 4.0 coverMake: generateCoverByTemplate 的 source_image_path
        # 是形象 / 成片视频的封面帧，template_info 只决定 drawTextSettings 排版。
        # 模板样张自带示例标题字，拿它当底图会与真实标题叠成一团（用户实测）。
        # ADR-0096（成哥拍板「背景换成视频人物的第一帧、不带任何文字」）：
        # 优先口播原片（avatar）首帧——editor 成片已烧字幕/标题，取其首帧
        # 会把字带进封面；无 avatar 产物时才回落成片首帧。
        inputs = ctx.get("inputs") or {}
        editor_files = inputs.get("editor") or {}
        cover_video = video or editor_files.get("mp4") or ""
        out_png = str(out / "cover.png")
        bg_override = ""
        cover_meta = params.get("cover_meta") or {}
        if str(cover_meta.get("bgSource") or "") == "自定义":
            cand = video_fx.resolve_media(cover_meta.get("customBg"))
            if cand and re.search(r"\.(jpg|jpeg|png|gif|webp|bmp)$", cand, re.I):
                bg_override = cand
        try:
            # ADR-0093：版式与纯设计底图改由插件契约下发；缺省时 worker
            # 回落 4.0 内置 4 档 / 视频首帧，历史产物逐字不变。
            r = engines.cover(out_png=out_png, title1=t1, title2=t2,
                             video=cover_video, bg_image=bg_override,
                             style=params.get("cover_style") or None,
                             title_kind=str(params.get("title_kind") or ""),
                             layout=params.get("cover_layout") or None,
                             design_bg=params.get("cover_design_bg") or None)
        except engines.EngineError as e:
            return _failed(job_id, stage, "ENGINE_UNAVAILABLE", str(e))
        return Artifacts(
            job_id=job_id, profile_source="local", provider=None,
            files=Files(png=out_png),
            metadata=Metadata(stage=stage, created_at=_now()),
            payload={"engine": "pillow+ffmpeg", "real": True,
                     "title1": t1, "title2": t2,
                     "title_kind": str(params.get("title_kind") or ""),
                     "used_frame": r.get("used_frame"),
                     "elapsed_sec": r.get("elapsed_sec")})

    # ---- mode=editor：成片合成 ----
    wav = _pick_wav(ctx)
    mp4 = _pick_mp4(ctx)
    # ADR-0036：4.0「点击上传视频」——自定义剪辑 tab 下用户上传的视频
    # 真实作为主视频输入（此前 clip.videoUrl 仅本地预览、从不参与出片）。
    v_override = video_fx.editor_video_override(params)
    if v_override:
        mp4 = v_override
    # 装配效果参数：style 共用 + 顶部标题/画中画字段。
    tpl_ov = video_fx.template_style(params) or {}
    # ADR-0096：去掉模板预设对 anim/showTitle 的覆盖——此前模板 tab 下
    # 用户界面设定被 tpl_ov 顶掉（成品特效与所选设定不一致）。现在前端
    # 选模板卡时已把插件 params 同步进界面设定并提交，后端直接用提交值；
    # use_template 仅保留给 BGM/画中画自动装配（用户没另选时才补）。
    use_template = str(params.get("tab") or "") == "模板剪辑" and bool(tpl_ov)
    fx_params = {
        **params,
        "showTitle": bool(params.get("showTitle", False)),
        "title1": params.get("title1") or "",
        "title2": params.get("title2") or "",
        "titleStart": params.get("titleStart", 0),
        "titleDuration": params.get("titleDuration", 0),
        "titleCenter": params.get("titleCenter", True),
        "style": params.get("fx_style") or params.get("subtitle_style") or {},
        "mode": params.get("clip_mode") or "普通剪辑",
        "anim": str(params.get("anim") or ""),
    }
    # ADR-0103：按 4.0 口径回改 —— 模板不带 pip 预设，画中画完全由用户在
    # 「编辑字幕及画中画」里逐句自备素材（图片/视频），按该句 start/end
    # 叠加。移除 ADR-0100 的 pipSelf（成片自身右下角小窗）自创兜底：
    # 无逐句素材时如实不出画中画，绝不拿主画面冒充当素材。
    if not wav and not mp4:
        return _failed(job_id, stage, "INPUT_MISSING",
                       "剪辑需要配音或口播视频：请先完成第③步配音")

    # ---- 字幕来源（优先级与理由见 _choose_srt）----
    srt, srt_source = _choose_srt(ctx, wav, out)
    ass = None
    n_events = 0
    # ADR-0115 字体真生效：所选字体若来自用户上传目录，先复制进产物目录
    # （即所有 ffmpeg 的 cwd），供 drawtext 的 fontfile 与 ass 的 fontsdir=.
    # 同时取用；未上传字体时 font_name 为空，主链表达式逐字不变。
    font_name = ""
    up_font = video_fx.upload_font_for(fx_params)
    if up_font:
        try:
            import shutil
            dst_font = out / Path(up_font).name
            if not dst_font.is_file():
                shutil.copyfile(up_font, str(dst_font))
            if dst_font.is_file():
                font_name = dst_font.name
        except Exception:
            font_name = ""
    # 字幕样式：优先 4.0 显式模板（ADR-0014），其次 Step4 UI 样式
    # （ADR-0018），都没有则回落 DEFAULT_STYLE_LINE，行为逐字不变。
    style = None
    style_source = "default"
    tpl = params.get("subtitle_template")
    if tpl:
        try:
            from ..contracts.rules import m40_style
            style = m40_style.ass_style(str(tpl))
            style_source = "compat/" + str(tpl)
        except Exception:
            style = None
    elif params.get("subtitle_style"):
        try:
            from ..contracts.rules import m40_style
            style = m40_style.ass_style_from_ui(params.get("subtitle_style"))
            style_source = "ui/style"
        except Exception:
            style = None
    if srt and params.get("subtitle_on", True):
        ass = str(out / "subs.ass")
        n_events = _srt_to_ass(srt, ass, style=style,
                              anim=fx_params.get("anim"))
        if n_events == 0:
            ass = None
    bgm = _bgm_path(params)
    bgm_source = "user" if bgm else "none"
    # ADR-0090：模板 2/4 的 template_info 声明 bgm=True（模板说明文字
    # 「字幕 + 顶部标题 + 背景音乐」），此前 template_style 只消费 anim /
    # showTitle，选模板带 BGM 是空话。用户没另选时取随包第一首，如实标注。
    if not bgm and use_template and tpl_ov.get("bgm"):
        auto_bgm = _first_bgm()
        if auto_bgm:
            bgm = auto_bgm
            bgm_source = "template-auto"
    out_mp4 = str(out / "final.mp4")

    # ADR-0111 图层：有画中画时，字幕不再由主链烧进 final.mp4（否则
    # _post_fx 的 overlay 会把它整个盖掉），改由 _post_fx 在画中画之上
    # 顶层重烧。纯按提交参数判定，不依赖路径解析，避免 env 差异误判。
    pip_rows = params.get("pipRows")
    has_pip = (isinstance(pip_rows, list) and any(
        isinstance(r, dict) and str(r.get("file") or r.get("url") or "").strip()
        for r in pip_rows)) or bool(str(params.get("pipUrl") or "").strip())
    reassemble = bool(ass) and has_pip
    main_ass = None if reassemble else ass
    fx_params["_reassemble_ass"] = Path(ass).name if reassemble else None
    # ADR-0115：把「上传字体已在产物目录」的事实随参数下发给三条 ass 链
    # （主链 / _post_fx 顶层重烧 / _reburn_ass 兜底），空值时逐字不变。
    params["_ass_font_name"] = font_name
    fx_params["_ass_font_name"] = font_name

    try:
        if mp4:
            engine = _clip_with_video(mp4, wav, main_ass, bgm, out_mp4, params)
        else:
            engine = _clip_audio_only(wav, main_ass, bgm, out_mp4, params)
    except Exception as e:
        return _failed(job_id, stage, "ENGINE_UNAVAILABLE", str(e))

    # ADR-0036：顶部标题 + 画中画后处理（仅用户启用时触发，默认零开销）。
    # 失败不掩盖主成片：后处理异常只如实标注在 payload，成片仍是主链产物。
    fx_info = {"applied": False}
    try:
        fx_info = _post_fx(out_mp4, fx_params)
        if fx_info.get("applied") and fx_info.get("out"):
            cand = fx_info["out"]
            if Path(cand).is_file() and Path(cand).stat().st_size > 0:
                out_mp4 = cand   # 用带效果的成片作为最终产物
            else:
                fx_info["applied"] = False
    except Exception as e:
        fx_info = {"applied": False, "error": str(e)[:200]}

    # ADR-0111 字幕零丢失：主链为置顶而跳过烧字幕后，若后处理没成功
    # 应用（未启用 / 异常 / 产物无效），把 ASS 补烧回主链成片。
    if reassemble and not fx_info.get("applied"):
        _reburn_ass(out_mp4, Path(ass).name, out, font_name)
        fx_info["subtitle_reburn"] = True

    size = Path(out_mp4).stat().st_size if Path(out_mp4).is_file() else 0
    if size == 0:
        return _failed(job_id, stage, "ENGINE_UNAVAILABLE", "ffmpeg 未产出成片")

    return Artifacts(
        job_id=job_id, profile_source="local", provider=None,
        files=Files(mp4=out_mp4),
        metadata=Metadata(stage=stage, created_at=_now()),
        payload={"engine": engine, "real": True,
                 "subtitle_events": n_events, "bgm": bool(bgm),
                 "subtitle_source": srt_source, "bgm_source": bgm_source,
                 "template": {"id": str(params.get("templateId") or ""),
                              "tab": str(params.get("tab") or ""),
                              "bgm": bool(tpl_ov.get("bgm")),
                              "pip": bool(tpl_ov.get("pip")),
                              "anim": str(fx_params.get("anim") or "")},
                 "subtitle_template": (style or {}).get("source"),
                 "style_source": style_source,
                 "subtitle_on": bool(params.get("subtitle_on", True)),
                 "quality": str(params.get("quality") or "中档"),
                 "fx": fx_info,
                 "crf": _crf(params.get("quality"), 21 if mp4 else 23),
                 "volume": {"voice": _volume(params.get("voice_volume"), 1.0),
                            "bgm": _volume(params.get("bgm_volume"), 0.25)},
                 "size_bytes": size, "out": out_mp4})
