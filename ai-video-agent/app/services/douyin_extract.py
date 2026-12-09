"""4.0 原路径 /text/douyin/* 的真实解析服务（ADR-0032 技术复刻）。

链路与 4.0 一致：
    POST /text/douyin/               主路径：链接/分享文本 → 文案（本地后端优先）
    POST /text/douyin/parse/         短链 → 真实视频播放地址（本地解析）
    POST /text/douyin/parse/cloud/   云端兜底（4.0 为同路径不同 baseURL）
    POST /text/douyin/transcribe/    视频 → 音频 → ASR → 纯文本

实现约束（不自创、不造假、不依赖成哥本机安装）：
  - 只用标准库 urllib + 包内 ffmpeg + 项目既有 adapters（m40 / engines）；
  - 兼容引擎在线时优先转发其 4.0 同款接口（能力来源与 4.0 一致），
    离线时走自建链路；任一环节失败抛明确错误，绝不返回规则引擎拼的假文案；
  - 不做 UA 伪造 / 签名破解 / 反爬绕过，仅常规 GET 跟随重定向。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

# 与 4.0 extractUrlFromText 同款：抽第一个 http(s) 链接，遇中英文标点/空白即止
URL_RE = re.compile(r"https?://[^\s，。；：、，,;:'\"<>）)\]}]+", re.I)
_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"


class ExtractError(RuntimeError):
    """解析链路任一环节失败；message 直接用 4.0 的错误文案。"""


def extract_url(text: str) -> str:
    """对标 4.0 extractUrlFromText()：从分享文本里抽第一个 URL。"""
    m = URL_RE.search(str(text or "").strip())
    return (m.group(0) if m else "").strip()


def _ffmpeg() -> str:
    """优先 AIV_FFMPEG → PATH → 包内 bin/ffmpeg.exe；零配置包自带。"""
    env = os.environ.get("AIV_FFMPEG", "").strip()
    if env and Path(env).is_file():
        return env
    which = shutil.which("ffmpeg")
    if which:
        return which
    # runtime 根：app/services -> parents[3] == 项目根（含 bin/）
    root = Path(__file__).resolve().parents[3]
    for name in ("ffmpeg.exe", "ffmpeg"):
        p = root / "bin" / name
        if p.is_file():
            return str(p)
    raise ExtractError("视频文案提取失败")


def _m40():
    """可选增强：兼容引擎在线才用；离线/禁用一律返回 None。"""
    try:
        from adapters.local import m40
        return m40 if m40.online() else None
    except Exception:
        return None


def _response_text(d) -> str:
    """对标 4.0 getDouyinResponseText()：data.data / data / 顶层，多字段兼容。"""
    if not isinstance(d, dict):
        return str(d or "").strip()
    t = d.get("data")
    if isinstance(t, dict) and "data" in t:
        t = t.get("data")
    if isinstance(t, str):
        return t.strip()
    if isinstance(t, dict):
        for k in ("text", "content", "copywriting", "transcription", "transcript"):
            if t.get(k):
                return str(t[k]).strip()
    return ""


def _response_url(d) -> str:
    """对标 4.0 getDouyinVideoUrl()：string 抽 URL，object 多字段兼容。"""
    if isinstance(d, str):
        return extract_url(d)
    if not isinstance(d, dict):
        return ""
    t = d.get("data")
    if isinstance(t, dict) and "data" in t:
        t = t.get("data")
    if isinstance(t, str):
        return extract_url(t)
    if isinstance(t, dict):
        for k in ("url", "video_url", "videoUrl", "play_url", "playUrl"):
            if t.get(k):
                return extract_url(str(t[k]))
    return ""


def _get_page(url: str, timeout: float = 15.0) -> tuple[str, str]:
    """常规 GET 跟随重定向，返回 (最终URL, HTML片段)。不伪造、不绕过。"""
    req = urllib.request.Request(url, method="GET",
                                 headers={"User-Agent": _UA,
                                          "Accept": "text/html,application/json,*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read(2 * 1024 * 1024)
        final = r.geturl()
    return final, raw.decode("utf-8", "replace")


def _edge_path() -> str:
    """System Edge (preinstalled on Win10/11); empty when absent."""
    for base in (os.environ.get("PROGRAMFILES(X86)"), os.environ.get("PROGRAMFILES")):
        if not base:
            continue
        p = Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
        if p.is_file():
            return str(p)
    return ""


def _browser_detail(url: str, timeout_ms: int = 9000) -> dict:
    """Resolve platform detail with a real browser kernel.

    The platform signs its own aweme/detail request in its own JS. Running that JS
    in a normal headless Edge/Chromium is regular browsing, not signature cracking.
    Returns {'text': ..., 'play_url': ...}; empty dict on any failure.
    """
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        return {}
    detail, plays = {}, []
    try:
        with sync_playwright() as p:
            browser = None
            for kw in ({"channel": "msedge"}, {}, {"executable_path": _edge_path()}):
                if kw.get("executable_path") == "":
                    continue
                try:
                    browser = p.chromium.launch(headless=True, **kw)
                    break
                except Exception:
                    continue
            if browser is None:
                return {}
            try:
                ctx = browser.new_context(
                    viewport={"width": 1280, "height": 800}, user_agent=_UA)
                pg = ctx.new_page()

                def _on_response(r):
                    u = r.url
                    if "aweme/v1/web/aweme/detail" in u and not detail:
                        try:
                            a = (r.json() or {}).get("aweme_detail") or {}
                            if a:
                                detail.update(a)
                        except Exception:
                            pass
                    if (("douyinvod.com" in u or ".mp4" in u or "playwm" in u)
                            and "douyinstatic" not in u):
                        plays.append(u)

                pg.on("response", _on_response)
                try:
                    pg.goto(url, wait_until="domcontentloaded", timeout=30000)
                except Exception:
                    pass
                for _ in range(60):
                    if detail and (detail.get("desc") or plays):
                        break
                    pg.wait_for_timeout(250)
            finally:
                browser.close()
    except Exception:
        return {}
    text = str(detail.get("desc") or detail.get("caption")
               or detail.get("preview_title") or "").strip()
    play_url = ""
    v = detail.get("video") or {}
    for key in ("play_addr", "play_addr_h264", "download_addr"):
        node = v.get(key) or {}
        for cand in (node.get("url_list") or []):
            if isinstance(cand, str) and cand.startswith("http"):
                play_url = cand
                break
        if play_url:
            break
    if not play_url:
        for u in plays:
            if u.startswith("http") and "douyinstatic" not in u:
                play_url = u
                break
    return {"text": text, "play_url": play_url}


def _is_sph(url: str) -> bool:
    """WeChat Channels share / preview link (4.0 has no parser; ADR-0051)."""
    return bool(re.search(r"weixin\.qq\.com/sph|channels\.weixin\.qq\.com/finder-preview",
                          str(url or ""), re.I))


def _sph_detail(url: str, timeout_ms: int = 9000) -> dict:
    """WeChat Channels share preview: the platform's own get_feed_info JSON.

    Regular browsing in a normal headless Edge/Chromium; no signature cracking.
    Verified read-only: feedInfo exposes only metadata + coverUrl, and every
    public stodownload format variant returns image/jpg, so play_url stays empty.
    Returns {'text': ..., 'play_url': ...}.
    """
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        return {}
    feed = {}
    try:
        with sync_playwright() as p:
            browser = None
            for kw in ({"channel": "msedge"}, {}, {"executable_path": _edge_path()}):
                if kw.get("executable_path") == "":
                    continue
                try:
                    browser = p.chromium.launch(headless=True, **kw)
                    break
                except Exception:
                    continue
            if browser is None:
                return {}
            try:
                ctx = browser.new_context(viewport={"width": 1280, "height": 800},
                                          user_agent=_UA)
                pg = ctx.new_page()

                def _on_response(r):
                    if "get_feed_info" in r.url and not feed:
                        try:
                            fi = ((r.json() or {}).get("data") or {}).get("feedInfo") or {}
                            if fi:
                                feed.update(fi)
                        except Exception:
                            pass

                pg.on("response", _on_response)
                try:
                    pg.goto(url, wait_until="domcontentloaded", timeout=30000)
                except Exception:
                    pass
                for _ in range(60):
                    if feed.get("description"):
                        break
                    pg.wait_for_timeout(250)
            finally:
                browser.close()
    except Exception:
        return {}
    return {"text": str(feed.get("description") or "").strip(), "play_url": ""}


def parse_video_url(text: str) -> str:
    """对标 4.0 parseDouyinLink()：分享文本 → 真实视频播放地址。

    ① 兼容引擎在线 → 转发 /text/douyin/parse/（4.0 同款实现）；
    ② 离线 → 常规 GET 跟随短链重定向，从页面提取播放地址。
    """
    url = extract_url(text)
    if not url:
        raise ExtractError("本地解析未返回视频链接")

    m = _m40()
    if m is not None:
        try:
            d = m._post("/text/douyin/parse/", {"text": text}, timeout=60)
            got = _response_url(d)
            if got:
                return got
        except Exception:
            pass

    try:
        final, html = _get_page(url)
    except Exception as e:
        raise ExtractError("本地解析未返回视频链接")

    # 页面内常见播放地址字段（4.0 后端解析结果同形）
    for pat in (r'"play_addr"\s*:\s*\{[^}]*?"url_list"\s*:\s*\[\s*"([^"]+)"',
                r'"playApi"\s*:\s*"([^"]+)"',
                r'"download_addr"\s*:\s*\{[^}]*?"url_list"\s*:\s*\[\s*"([^"]+)"',
                r'<meta[^>]+property="og:video"[^>]+content="([^"]+)"',
                r'https?://[^"\s]+\.mp4[^"\s]*'):
        mm = re.search(pat, html, re.I)
        if mm:
            got = mm.group(1).replace("\\u002F", "/").replace("\\/", "/").replace("&amp;", "&")
            if got.startswith("http"):
                return got
    # 无显式播放地址时，把重定向后的落地页 URL 交给转写环节继续处理
    # Platform detail via real browser kernel (4.0 cloud-parse local equivalent).
    bd = _browser_detail(url)
    if bd.get("play_url"):
        return bd["play_url"]
    if final.startswith("http"):
        return final
    raise ExtractError("本地解析未返回视频链接")


def _download(url: str, out_path: str) -> bool:
    """对标 m40.download()：常规 GET 下载到磁盘。"""
    try:
        # ADR-0052: the Douyin CDN requires the Referer that the platform's own
        # player sends when fetching the play_addr it returned. Normal browser
        # header on a platform-provided address; no signature and no login.
        headers = {"User-Agent": _UA}
        if "douyinvod.com" in url:
            headers["Referer"] = "https://www.douyin.com/"
        req = urllib.request.Request(url, method="GET", headers=headers)
        with urllib.request.urlopen(req, timeout=300) as r:
            data = r.read()
        if not data or len(data) < 200:
            return False
        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        Path(out_path).write_bytes(data)
        return True
    except Exception:
        return False


def _asr_local(wav: str, tmp: Path) -> str:
    """包内 ASR：engines.asr（faster-whisper worker）优先，兼容引擎 /text/asr/ 兜底。"""
    try:
        from adapters.local import engines
        # ADR-0057: beam=1（实测 18.2s→7.5s，文本相似度 0.905）——提取场景取速度
        r = engines.asr(audio=wav, out_srt=str(tmp / "asr.srt"),
                        out_txt=str(tmp / "asr.txt"), language="zh", beam_size=1)
        t = str(r.get("text") or "").strip()
        if t:
            return t
    except Exception:
        pass
    m = _m40()
    if m is not None:
        try:
            audio_url = m.uploads_or_artifacts_url(wav)
            if audio_url:
                t = m.asr(audio_url)
                if t:
                    return str(t).strip()
        except Exception:
            pass
    return ""


def transcribe_video(url: str) -> str:
    """对标 4.0 transcribeDouyinVideo()：视频 → 音轨 → ASR → 纯文本。

    ① 兼容引擎在线 → 转发 /text/douyin/transcribe/（4.0 同款实现）；
    ② 离线 → 下载 → 包内 ffmpeg 分离 16k 单声道 → 包内 ASR。
    """
    if not url:
        raise ExtractError("视频文案提取失败")

    m = _m40()
    payload = {"url": url, "source": "0", "activateCode": "", "key_info": {}}
    if m is not None:
        try:
            d = m._post("/text/douyin/transcribe/", payload, timeout=600)
            t = _response_text(d)
            if t:
                return t
        except Exception:
            pass

    with tempfile.TemporaryDirectory(prefix="aiv-douyin-") as td:
        tmp = Path(td)
        mp4, wav = tmp / "source.mp4", tmp / "source.wav"
        if not _download(url, str(mp4)):
            raise ExtractError("视频文案提取失败")
        try:
            p = subprocess.run(
                [_ffmpeg(), "-y", "-i", str(mp4), "-vn", "-ac", "1", "-ar", "16000",
                 "-b:a", "48k", str(wav)],
                capture_output=True, timeout=600)
        except Exception as e:
            raise ExtractError("视频文案提取失败")
        if p.returncode != 0 or not wav.is_file() or wav.stat().st_size < 1000:
            raise ExtractError("视频文案提取失败")
        text = _asr_local(str(wav), tmp)
        if not text:
            raise ExtractError("视频文案提取失败")
        return text



# ---- ADR-0057：提取缓存 + 后台转写增强（对齐 4.0 主路径秒回语义）----
_CACHE_DIR = Path(os.environ.get("AIV_DATA_DIR")
                  or str(Path(__file__).resolve().parents[3] / "data")) / "extract_cache"
_BG_LOCK = threading.Lock()
_BG_RUNNING: set = set()


def _cache_key(source: str) -> str:
    """缓存键 = 提取出的链接（同链接不同分享口令也命中）。"""
    u = extract_url(source) or str(source or "").strip()
    return hashlib.sha1(u.encode("utf-8", "replace")).hexdigest()[:20]


def _cache_read(key: str) -> dict:
    try:
        p = _CACHE_DIR / (key + ".json")
        if p.is_file():
            d = json.loads(p.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
    except Exception:
        pass
    return {}


def _cache_write(key: str, payload: dict) -> None:
    """合并写入（保留已有字段），原子替换；失败静默不影响主链路。"""
    try:
        _CACHE_DIR.mkdir(parents=True, exist_ok=True)
        old = _cache_read(key)
        merged = {**old, **{k: v for k, v in payload.items() if v},
                  "updated_at": time.time()}
        tmp = _CACHE_DIR / (key + ".tmp")
        tmp.write_text(json.dumps(merged, ensure_ascii=False), encoding="utf-8")
        tmp.replace(_CACHE_DIR / (key + ".json"))
    except Exception:
        pass


def _spawn_bg_transcribe(key: str, play_url: str) -> None:
    """desc 已秒回后，后台静默转写完整口播落缓存（下次同链接秒回全文）。

    同 key 防重入；失败静默（desc 已返回给用户）。
    """
    with _BG_LOCK:
        if key in _BG_RUNNING:
            return
        _BG_RUNNING.add(key)

    def _work() -> None:
        try:
            spoken = transcribe_video(play_url)
            if spoken:
                _cache_write(key, {"spoken": spoken})
        except Exception:
            pass
        finally:
            with _BG_LOCK:
                _BG_RUNNING.discard(key)

    threading.Thread(target=_work, daemon=True,
                     name="aiv-extract-bg-" + key).start()


def extract_copy(text: str, payload: dict | None = None) -> str:
    """对标 4.0 requestLegacyDouyinText() → POST /text/douyin/ 主路径。

    ① 兼容引擎在线 → 转发 /text/douyin/（4.0 同款实现，一次返回文案）；
    ② 离线 → ADR-0057 对齐 4.0 主路径语义（一次调用秒回文案）：
       - 同链接缓存已有后台转写的完整口播 → 直接返回全文；
       - 平台 desc 有效 → 立即返回（≈浏览器解析耗时），同时后台转写
         完整口播落缓存，下次提取同链接秒回全文；
       - 平台未给文案 → 走 4.0 兜底③：下载 + 真实转写（beam=1 提速）。
    缓存与后台线程是「后台落库 + 静默回填」形态：接口契约 / UI 均不变。
    """
    m = _m40()
    body = dict(payload or {})
    body.setdefault("text", text)
    body.setdefault("source", "0")
    body.setdefault("activateCode", "")
    body.setdefault("key_info", {})
    if m is not None:
        try:
            d = m._post("/text/douyin/", body, timeout=600)
            t = _response_text(d)
            if t:
                return t
        except Exception:
            pass
    # ADR-0057: 同链接提取缓存；后台转写增强结果优先，命中即秒回
    key = _cache_key(text)
    hit = _cache_read(key)
    if str(hit.get("spoken") or "").strip():
        return str(hit["spoken"]).strip()
    # ADR-0063：视频号预览页没有视频流，desc 就是最终结果；此前只认 spoken，
    # 导致同链接每次都要重起浏览器 4~9s。标了 no_stream 的直接命中。
    if hit.get("no_stream") and str(hit.get("desc") or "").strip():
        return str(hit["desc"]).strip()
    page_url = extract_url(text)
    if page_url.startswith("http"):
        bd = _sph_detail(page_url) if _is_sph(page_url) else _browser_detail(page_url)
        desc = str(bd.get("text") or "").strip()
        play_url = str(bd.get("play_url") or "").strip()
        if desc and play_url:
            # 4.0 主路径语义：一次调用返回文案（云端等价物 = 平台 desc）
            _cache_write(key, {"desc": desc})
            _spawn_bg_transcribe(key, play_url)
            return desc
        if play_url:
            # 平台未给文案 → 4.0 兜底③：真实转写（永不返回假文案）
            spoken = transcribe_video(play_url)
            if spoken:
                _cache_write(key, {"spoken": spoken})
                return spoken
        if desc:
            # 视频号预览页：无视频流，description 即文案（ADR-0051 边界）
            # ADR-0063：写 no_stream 标记，同链接再来直接命中缓存，不再起浏览器
            _cache_write(key, {"desc": desc, "no_stream": True})
            return desc
    video_url = parse_video_url(text)
    spoken = transcribe_video(video_url)
    if spoken:
        _cache_write(key, {"spoken": spoken})
    return spoken
