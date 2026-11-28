"""4.0 原路径文案提取接口 · 技术复刻（ADR-0032）。

路径、请求体、响应结构与 4.0 `u.project` API 契约一致：

    POST /text/douyin/                 getDouyinText / textDouyin（主路径）
    POST /text/douyin/parse/           parseDouyinLink（本地解析）
    POST /text/douyin/parse/cloud/     parseDouyinLinkCloud（云端兜底）
    POST /text/douyin/transcribe/      transcribeDouyinVideo（视频转写）

响应：成功 {code:0, data:<纯文案或视频地址>}；失败 {code:1, message:<4.0 原文案>}。
一律 HTTP 200 + code 判定（对齐 4.0 isSuccessResponse / skipErrorMessage），
让前端 requestDouyinTextWithFallback 能按原顺序走兜底，而不是被 4xx 直接打断。

与 4.0 的唯一必要差异：4.0 的「云端解析」是同路径不同 baseURL；本底座只有一个
后端，故映射为 /text/douyin/parse/cloud/（语义等价）。已在 ADR-0032 如实登记。

写路由一律「零请求静态核对」（/openapi.json + 源码装饰器），禁止空 body 探测。
"""
from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Body

from ..services import douyin_extract as de

router = APIRouter(prefix="/text", tags=["douyin-text"])


def _ok(data: str) -> Dict[str, Any]:
    return {"code": 0, "data": data, "success": True, "status": "200"}


def _fail(message: str) -> Dict[str, Any]:
    """业务失败也返回 200，由前端 getDouyinResponseText 取不到文本后抛 4.0 原文。"""
    return {"code": 1, "data": None, "message": message, "success": False}


@router.post("/douyin/")
def get_douyin_text(body: Dict[str, Any] = Body(default={})):
    """对标 4.0 getDouyinText(e)：{text, source, activateCode, key_info} → 纯文案。"""
    text = str(body.get("text") or "").strip()
    if not text:
        return _fail("请输入抖音视频链接")
    try:
        return _ok(de.extract_copy(text, body))
    except de.ExtractError as e:
        return _fail(str(e) or "本地文案提取未返回内容")
    except Exception as e:
        return _fail(f"本地文案提取未返回内容（{type(e).__name__}）")


@router.post("/douyin/parse/")
def parse_douyin_link(body: Dict[str, Any] = Body(default={})):
    """对标 4.0 parseDouyinLink({text}) → 视频播放地址。"""
    text = str(body.get("text") or "").strip()
    if not text:
        return _fail("本地解析未返回视频链接")
    try:
        return _ok(de.parse_video_url(text))
    except de.ExtractError as e:
        return _fail(str(e) or "本地解析未返回视频链接")
    except Exception as e:
        return _fail(f"本地解析未返回视频链接（{type(e).__name__}）")


@router.post("/douyin/parse/cloud/")
def parse_douyin_link_cloud(body: Dict[str, Any] = Body(default={})):
    """对标 4.0 parseDouyinLinkCloud({text})：云端兜底，语义等价同链路。"""
    text = str(body.get("text") or "").strip()
    if not text:
        return _fail("解析抖音链接失败")
    try:
        return _ok(de.parse_video_url(text))
    except de.ExtractError as e:
        return _fail(str(e) or "解析抖音链接失败")
    except Exception as e:
        return _fail(f"解析抖音链接失败（{type(e).__name__}）")


@router.post("/douyin/transcribe/")
def transcribe_douyin_video(body: Dict[str, Any] = Body(default={})):
    """对标 4.0 transcribeDouyinVideo({url, source, activateCode, key_info}) → 文案。"""
    url = str(body.get("url") or "").strip()
    if not url:
        return _fail("视频文案提取失败")
    try:
        return _ok(de.transcribe_video(url))
    except de.ExtractError as e:
        return _fail(str(e) or "视频文案提取失败")
    except Exception as e:
        return _fail(f"视频文案提取失败（{type(e).__name__}）")


@router.post("/rewrite/")
def rewrite_text(body: Dict[str, Any] = Body(default={})):
    """对标 4.0 POST /text/rewrite/：真实调用 prompt1 智能改写链路。

    响应结构逐字对齐 4.0 运行态实测：
      成功 {success: true,  status: "200", text: <改写文案>, message: "success"}
      失败 {success: false, status: "500", text: "", message: <真实原因>}
    4.0 自身在缺云 LLM Key 时也是返回 500 配置缺失，本产品同样如实报错，
    绝不返回规则引擎拼接的假文案（业务效果红线）。
    """
    from adapters.local import rewrite as rw
    text = str(body.get("text") or body.get("content") or "").strip()
    if not text:
        return {"success": False, "status": "500", "text": "",
                "message": "请先提取或输入文案"}
    raw_mode = str(body.get("rewriteMode") or body.get("btnType") or "smart")
    mode = "custom" if raw_mode.lower() in ("custom", "customrewriting") else "smart"
    params = {
        "source_text": text,
        "persona_info": str(body.get("personaInfo") or body.get("persona_info") or ""),
        "custom_prompt": str(body.get("prompt") or body.get("custom_prompt") or ""),
        "rewrite_mode": mode,
    }
    try:
        art = rw.run({"job_id": "", "stage": "rewrite", "params": params})
    except Exception as e:
        return {"success": False, "status": "500", "text": "",
                "message": f"文案改写失败（{type(e).__name__}）"}
    if art.error:
        return {"success": False, "status": "500", "text": "",
                "message": art.error.message or "文案改写失败"}
    return {"success": True, "status": "200",
            "text": str((art.payload or {}).get("rewritten_text") or ""),
            "message": "success"}
