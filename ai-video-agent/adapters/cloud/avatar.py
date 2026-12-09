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
    art.payload = dict(art.payload or {})
    art.payload.update({
        "cloud_edition_note": (
            "editions.cloud.models.avatar = 形象底片 + 音频合成；"
            "不接按秒计费云数字人（4.0 无对应 API，ADR-0071 已否）"),
        "cloud_digital_human_used": False,
        "engine_source": art.payload.get("engine_source") or "local_ffmpeg",
    })
    # 如实：执行发生在客户机，不把档位伪装成云端推理。
    art.profile_source = "local"
    art.provider = None
    return art
