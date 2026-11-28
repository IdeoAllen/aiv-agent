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


def _pick_srt(ctx: dict) -> Optional[str]:
    params = ctx.get("params") or {}
    v = params.get("srt_path")
    if v and Path(v).is_file():
        return str(v)
    inputs = ctx.get("inputs") or {}
    files = inputs.get("asr") or {}
    v = files.get("srt")
    if v and Path(v).is_file():
        return str(v)
    return None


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


# ---------- 字幕：SRT → ASS ----------

def _srt_to_ass(srt_path: str, ass_path: str,
                style: Optional[dict] = None,
                anim: Optional[str] = None) -> int:
    """SRT 转 ASS（微软雅黑加粗 + 黑描边，居中下方，1080x1920）。

    style 非空时套用 4.0 明文样式模板（ADR-0014 可选启用，默认不变）。
    """
    text = Path(srt_path).read_text(encoding="utf-8", errors="replace")
    blocks = re.split(r"\n\s*\n", text.strip())
    events = []
    for b in blocks:
        lines = [l.strip() for l in b.splitlines() if l.strip()]
        if len(lines) < 2 or "-->" not in lines[1]:
            continue
        m = re.match(r"(\d+):(\d+):(\d+)[,.]?(\d+)?\s*-->\s*(\d+):(\d+):(\d+)[,.]?(\d+)?",
                     lines[1].replace(",", ","))
        if not m:
            continue
        g = [int(x or 0) for x in m.groups()]
        start = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 10 ** (len(m.group(4) or "0"))
        end = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 10 ** (len(m.group(8) or "0"))
        content = "\\N".join(lines[2:])
        events.append((start, end, content))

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

def _post_fx(in_mp4: str, params: dict) -> dict:
    """4.0 videoClip：顶部标题(drawtext) + 画中画(overlay) 一次性合成。

    仅当 showTitle 或 pipUrl 启用时执行；否则返回 {"applied": False}，
    editor 主命令与历史逐字一致。字体复制到产物目录用相对名 + cwd，
    绕开 Windows 盘符冒号在 drawtext/滤镜里的转义坑（同 _ass_vf 口径）。
    """
    p = params or {}
    title_vfs = video_fx.title_drawtext(p, Path(in_mp4).parent)
    pip = video_fx.pip_overlay(p)
    if not title_vfs and not pip:
        return {"applied": False}
    ffmpeg = engines.DEFAULT_FFMPEG
    out_dir = Path(in_mp4).parent
    out_mp4 = str(out_dir / "final_fx.mp4")
    cmd = [ffmpeg, "-y", "-i", in_mp4]
    # 顶部标题：title_drawtext 的 fontfile 已是纯文件名，
    # 这里把源字体文件复制到产物目录（cwd 运行时按文件名查找）。
    safe_titles = list(title_vfs)
    src_font = video_fx.font_path_for(p)
    if src_font and title_vfs:
        try:
            import shutil
            dst = out_dir / Path(src_font).name
            if not dst.is_file():
                shutil.copyfile(src_font, str(dst))
        except Exception:
            # 复制失败 → 去掉 fontfile，回落 ffmpeg 默认字库（不阻断出片）
            safe_titles = [d.replace("fontfile='" + Path(src_font).name + "':", "")
                           for d in safe_titles]
    # 画中画：第二路输入（图片 loop / 视频直连）
    if pip:
        if not pip["is_video"]:
            cmd += ["-loop", "1", "-framerate", "30"]
        cmd += ["-i", pip["path"]]
    # 组 -vf：先 drawtext 标题链，再（有 pip 时）用 movie 无法跨输入，
    # 故 pip 走 filter_complex：主视频 [0:v] 先过标题滤镜，再 overlay [1:v]。
    vchain = ",".join(safe_titles)
    if pip:
        scale = f"[1:v]scale={pip['w']}:{pip['h']}[pip]"
        pre = f"[0:v]{vchain}[v0]" if vchain else "[0:v]null[v0]"
        ov = f"[v0][pip]overlay={pip['x']}:{pip['y']}:shortest=1[vv]"
        fc = ";".join(x for x in (scale, pre, ov) if x)
        cmd += ["-filter_complex", fc, "-map", "[vv]", "-map", "0:a?"]
    elif vchain:
        cmd += ["-vf", vchain]
    # 剪辑方式：快速剪辑 → ultrafast，普通 → 保持既有 veryfast
    opts = engines.ffmpeg_video_opts(21)
    if video_fx.clip_preset(p.get("mode")) == "ultrafast":
        opts = ["ultrafast" if x == "veryfast" else x for x in opts]
    cmd += opts + ["-c:a", "aac", "-b:a", "160k",
                   "-movflags", "+faststart", out_mp4]
    _run_ffmpeg(cmd, cwd=str(out_dir))
    return {"applied": True, "out": out_mp4,
            "title": bool(safe_titles), "pip": bool(pip),
            "preset": video_fx.clip_preset(p.get("mode"))}


def _ass_vf(ass: Optional[str]) -> Optional[str]:
    """ass 滤镜表达式。绝对路径含盘符冒号，转义坑多（实测反斜杠转义冒号
    仍会被滤镜解析吞掉），一律转成相对 + cwd 执行，从根上绕开转义。"""
    if not ass:
        return None
    return "ass=" + Path(ass).name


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
    """口播视频 + 字幕 + BGM 混音 → 成片。"""
    p = params or {}
    ffmpeg = engines.DEFAULT_FFMPEG
    vvol = _volume(p.get("voice_volume"), 1.0)
    bvol = _volume(p.get("bgm_volume"), 0.25)
    crf = _crf(p.get("quality"), 21)
    cmd = [ffmpeg, "-y", "-i", mp4]
    has_bgm = False
    if bgm:
        cmd += ["-stream_loop", "-1", "-i", bgm]
        has_bgm = True
    vf = _ass_vf(ass)
    if vf:
        cmd += ["-vf", vf]
    # 音轨：bgm 时与原音混音（默认 bgm 25%，由 Step4 音量控件驱动）
    if has_bgm:
        cmd += ["-map", "0:v:0", "-map", "0:a:0?", "-map", "1:a:0",
                "-filter_complex",
                f"[0:a?]volume={vvol}[a0];[1:a]volume={bvol}[a1];"
                "[a0][a1]amix=inputs=2:duration=first:dropout_transition=0[aout]",
                "-map", "[aout]"]
    else:
        cmd += ["-map", "0:v:0", "-map", "0:a:0?"]
    cmd += engines.ffmpeg_video_opts(crf) + ["-c:a", "aac", "-b:a", "160k",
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
        vf_parts.append(_ass_vf(ass))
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
        out_png = str(out / "cover.png")
        # ADR-0036：4.0 coverMake 页——模板底图 / 自定义背景 / 形象封面
        # 都是真实参与出片的。读取用户选择的底图 URL → 本机路径，
        # 读不到时回落成片首帧（既有行为），不伪造、不报错。
        bg_override = ""
        cover_meta = params.get("cover_meta") or {}
        src_key = ("customBg" if str(cover_meta.get("bgSource") or "") == "自定义"
                   else "template")
        cand = video_fx.resolve_media(cover_meta.get(src_key))
        if cand and re.search(r"\.(jpg|jpeg|png|gif|webp|bmp)$", cand, re.I):
            bg_override = cand
        try:
            r = engines.cover(out_png=out_png, title1=t1, title2=t2,
                             video=video, bg_image=bg_override,
                             style=params.get("cover_style") or None,
                             title_kind=str(params.get("title_kind") or ""))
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
    # 装配效果参数：模板预设覆盖 + style 共用 + 顶部标题/画中画字段。
    tpl_ov = video_fx.template_style(params) or {}
    fx_params = {
        **params,
        "showTitle": bool(params.get("showTitle", tpl_ov.get("showTitle", False))),
        "title1": params.get("title1") or "",
        "title2": params.get("title2") or "",
        "titleStart": params.get("titleStart", 0),
        "titleDuration": params.get("titleDuration", 0),
        "titleCenter": params.get("titleCenter", True),
        "style": params.get("fx_style") or params.get("subtitle_style") or {},
        "mode": params.get("clip_mode") or "普通剪辑",
        "anim": params.get("anim") or tpl_ov.get("anim") or "",
    }
    if not wav and not mp4:
        return _failed(job_id, stage, "INPUT_MISSING",
                       "剪辑需要配音或口播视频：请先完成第③步配音")

    srt = _pick_srt(ctx)
    # ADR-0018：Step3 可编辑 SRT，但此前编辑内容从不写回，出片仍用
    # ASR 原始字幕。仅当用户确实改过时才由前端提交全文，覆盖为
    # out/subs_edited.srt；未改动时 srt 原件不变，行为逐字不变。
    edited_srt = str(params.get("subtitle_text") or "").strip()
    if edited_srt:
        edited_path = out / "subs_edited.srt"
        edited_path.write_text(edited_srt, encoding="utf-8")
        srt = str(edited_path)
    ass = None
    n_events = 0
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
    out_mp4 = str(out / "final.mp4")

    try:
        if mp4:
            engine = _clip_with_video(mp4, wav, ass, bgm, out_mp4, params)
        else:
            engine = _clip_audio_only(wav, ass, bgm, out_mp4, params)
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

    size = Path(out_mp4).stat().st_size if Path(out_mp4).is_file() else 0
    if size == 0:
        return _failed(job_id, stage, "ENGINE_UNAVAILABLE", "ffmpeg 未产出成片")

    return Artifacts(
        job_id=job_id, profile_source="local", provider=None,
        files=Files(mp4=out_mp4),
        metadata=Metadata(stage=stage, created_at=_now()),
        payload={"engine": engine, "real": True,
                 "subtitle_events": n_events, "bgm": bool(bgm),
                 "subtitle_template": (style or {}).get("source"),
                 "style_source": style_source,
                 "subtitle_on": bool(params.get("subtitle_on", True)),
                 "quality": str(params.get("quality") or "中档"),
                 "fx": fx_info,
                 "crf": _crf(params.get("quality"), 21 if mp4 else 23),
                 "volume": {"voice": _volume(params.get("voice_volume"), 1.0),
                            "bgm": _volume(params.get("bgm_volume"), 0.25)},
                 "size_bytes": size, "out": out_mp4})
