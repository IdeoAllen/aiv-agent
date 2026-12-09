"""发布 · local 真实实现（ADR-0008 Playwright 等效层 + 4.0 publish(C) 契约）。

4.0 真值（release-CfZ-uod4.js）：发布页对「用户勾选的每个平台」各调一次
    publish({platform:g, video_file, auto_publish, title, topics, cover})
本模块把勾选项如实转成平台 id 列表传入 engines.publish → publish_worker，
由 worker 逐平台执行（抖音 / 视频号），并把逐平台结果回写 payload 供闭环落库。

两级行为（客户操作无压力）：
- 默认（auto_publish 未开）：逐平台生成「发布单」，成片 + 标题 + 话题就绪；
- auto_publish=true：Playwright 持久化浏览器逐平台自动上传（登录一次免扫码），
  失败保留浏览器 90 秒供人工兜底，成片绝不吞掉；只有观察到成功信号才算已发。

统一签名 run(ctx) -> Artifacts。provider None；usage_units 0。
"""
from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from . import engines
from ..contracts.model import Artifacts, Error, Files, Metadata


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _out_dir(ctx: dict) -> Path:
    d = ctx.get("artifacts_dir")
    if d:
        p = Path(d)
        p.mkdir(parents=True, exist_ok=True)
        return p
    return Path(tempfile.mkdtemp(prefix="aiv-pub-"))


def _failed(job_id: str, stage: str, code: str, message: str) -> Artifacts:
    return Artifacts(
        job_id=job_id, profile_source="local", provider=None,
        metadata=Metadata(stage=stage, created_at=_now()),
        error=Error(code=code, retryable=False, message=message[:800]))


def _pick_mp4(ctx: dict) -> str:
    params = ctx.get("params") or {}
    v = params.get("video_path")
    if v and Path(v).is_file():
        return str(v)
    inputs = ctx.get("inputs") or {}
    for stage in ("editor", "avatar"):
        files = inputs.get(stage) or {}
        v = files.get("mp4")
        if v and Path(v).is_file():
            return str(v)
    return ""


def _topics(params: dict) -> list:
    t = params.get("topics")
    if t is None:                       # 兼容旧调用方的 *_json 命名
        t = params.get("topics_json")
    if isinstance(t, str):
        try:
            t = json.loads(t)
        except Exception:
            t = []
    return [str(x).lstrip("#") for x in (t or []) if x]


def _titles(params: dict) -> list:
    t = params.get("titles")
    if t is None:
        t = params.get("titles_json")
    if isinstance(t, str):
        try:
            t = json.loads(t)
        except Exception:
            t = []
    return [str(x) for x in (t or []) if x]


def _platforms(params: dict):
    """把 flow.ts 提交的 [{id,name}] 拆成 (ids, names)，对齐 4.0 e 数组。"""
    selected = params.get("platforms") or []
    if isinstance(selected, str):
        try:
            selected = json.loads(selected)
        except Exception:
            selected = []
    ids, names = [], []
    for x in selected:
        if isinstance(x, dict):
            pid = str(x.get("id") or x.get("platform") or "").strip().lower()
            pname = str(x.get("name") or pid)
        else:
            pid, pname = str(x).strip().lower(), str(x)
        if pid and pid not in ids:
            ids.append(pid)
            names.append(pname)
    if not ids:                          # 4.0 默认抖音 1 行
        return ["douyin"], ["抖音"]
    return ids, names


def run(ctx: dict) -> Artifacts:
    job_id = ctx.get("job_id", "")
    stage = ctx.get("stage") or "publisher"
    params = ctx.get("params") or {}
    out = _out_dir(ctx)

    video = _pick_mp4(ctx)
    if not video:
        return _failed(job_id, stage, "INPUT_MISSING",
                       "发布需要成片：请先完成第④步视频剪辑")

    titles, topics = _titles(params), _topics(params)
    title = titles[0] if titles else ""
    platform_ids, platform_names = _platforms(params)
    # ADR-0117：多用户态按 uid 分片浏览器登录态，避免发布态串号。
    try:
        from app import identity
        profile_dir = str(identity.chrome_profile_dir())
    except Exception:
        data_dir = Path(os.environ.get("AIV_DATA_DIR") or
                        Path(__file__).resolve().parents[2] / "data")
        profile_dir = str(data_dir / "chrome_profile")

    # 默认发布单（不弹浏览器）；第⑤步显式点「发布」才 auto_publish
    if not params.get("auto_publish"):
        pkg_path = str(out / "package.json")
        try:
            r = engines.publish(video=video, title=title, topics=topics,
                                dry_run=True, package_path=pkg_path,
                                platforms=platform_ids)
        except engines.EngineError as e:
            return _failed(job_id, stage, "ENGINE_UNAVAILABLE", str(e))
        if not r.get("ok"):
            return _failed(job_id, stage, "ENGINE_UNAVAILABLE",
                           str(r.get("error", "发布单生成失败")))
        return Artifacts(
            job_id=job_id, profile_source="local", provider=None,
            files=Files(),            # 发布单不是四文件终态之一
            metadata=Metadata(stage=stage, created_at=_now()),
            payload={"engine": "package", "real": True,
                     "published": False, "dry_run": True,
                     "title": title, "topics": topics,
                     "package": pkg_path,
                     "platforms": platform_names,
                     "platform_ids": platform_ids,
                     "by_platform": r.get("by_platform", []),
                     "package_data": r.get("package"),
                     "platform_note": ("逐平台发布单已生成（4.0 publish(C)×%d）；"
                                       "当前抖音与视频号已接通，其余如实标注未接通"
                                       % len(platform_ids)),
                     "hint": "到第⑤步点「发布」打开浏览器逐平台自动上传",
                     "auto_publish_requirements": {
                         "login": "首次需人工扫码登录抖音创作者中心 / 视频号助手，"
                                  "登录态按域名隔离保存在 data/chrome_profile",
                         "browser": "真发需 Playwright + Chromium；"
                                    "零配置包默认只出发布单，不承诺免登录自动发布",
                         "network": "真发必须联网；平台风控/资质/编码由用户自行承担",
                         "not_promised": "默认只出发布单，不承诺「一键自动发布成功」",
                     }})

    # 真实发布：Playwright 持久化浏览器逐平台执行（4.0 for(e){ publish(C) }）
    try:
        r = engines.publish(video=video, title=title, topics=topics,
                            profile_dir=profile_dir, dry_run=False,
                            platforms=platform_ids,
                            login_wait_s=int(params.get("login_wait_s", 300)))
    except engines.EngineError as e:
        return _failed(job_id, stage, "ENGINE_UNAVAILABLE", str(e))
    if not r.get("ok"):
        return _failed(job_id, stage, "PUBLISH_FAILED",
                       str(r.get("error", "发布失败")))
    return Artifacts(
        job_id=job_id, profile_source="local", provider=None,
        files=Files(),
        metadata=Metadata(stage=stage, created_at=_now()),
        payload={"engine": "playwright+multi", "real": True,
                 "published": bool(r.get("published")),
                 "title": title, "topics": topics,
                 "platforms": platform_names,
                 "platform_ids": platform_ids,
                 "by_platform": r.get("by_platform", []),
                 "step": r.get("step"), "profile": profile_dir})
