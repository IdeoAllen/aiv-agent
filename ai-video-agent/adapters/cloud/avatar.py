"""云数字人档位 · 形象底片 + 音频合成（ADR-0079 履约实现）。

按 ``capability.json::editions.cloud.models.avatar`` 已拍板定义：
「形象底片 + 音频合成（**不接按秒计费数字人**）」。4.0 前端无任何三方云
数字人 API（只读取证：``index-D6FiXhm3.js`` 仅 ``/chat/aliyun/`` 与
``/text/bailian_app/`` 两处云调用），且即梦/Seedance 按秒计费
¥17~61/条已由 ADR-0071 否掉。

因此本档位**如实委托 ``adapters/local/avatar.py``**（包内 ffmpeg 合成
1080x1920 口播视频），不假称用了云数字人、不新增 4.0 没有的引擎。
产物 profile_source 保持 local、provider=None，并在 payload 写明原因。
"""
from __future__ import annotations

from ..local import avatar as local_avatar


def run(ctx: dict):
    art = local_avatar.run(ctx)
    payload = dict(art.payload or {})
    # network 由 self_lipsync 精确标记：api/dashscope/mediakit 任一云真唇形跑通
    # 即为 True。不再用引擎字符串硬匹配（原实现只认 VideoRetalk/dashscope，导致
    # mediakit 成功被误报为本地静态底片、provider 错报成 dashscope）。
    used_cloud_human = bool(payload.get("network"))
    lipsync_provider = (str(payload.get("provider") or "")
                        if used_cloud_human else "")
    payload.update({
        "cloud_edition_note": (
            "editions.cloud.models.avatar = 形象底片 + 云真唇形（默认 MediaKit，"
            "百炼 VideoRetalk 自动降级备份，按量计费·费用自担）；云不可用时如实回落本地静态底片"
            if used_cloud_human else
            "editions.cloud.models.avatar = 形象底片 + 音频合成；"
            "未取得云真唇形成片或未配置 Key 时回落本地合成"),
        "cloud_digital_human_used": used_cloud_human,
        "lipsync_provider": lipsync_provider,
        "engine_source": "cloud" if used_cloud_human
                         else (payload.get("engine_source") or "local_ffmpeg"),
    })
    art.payload = payload
    if used_cloud_human:
        art.profile_source = "cloud"
        art.provider = lipsync_provider or "cloud"
    else:
        art.profile_source = "local"
        art.provider = None
    return art
