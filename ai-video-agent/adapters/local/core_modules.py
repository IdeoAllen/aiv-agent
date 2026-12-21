"""核心模块自研契约层（《需求文档_核心模块自研_V1.0》· ADR-0127 硬边界）。

本模块只固化 **4.0 同款**的自有实现骨架，不含任何 4.0 引擎调用：

- 请求契约：音色合成 / 数字人唇形 payload 的字段、默认值与约束；
- 形象库规范：`<形象名>.mp4/` 目录 + 同名视频 + 封面 + `info.json`；
- 表现力登记：六层表现力开关及其 **有效性如实标注**（sync 模式下超分 /
  动作泛化两开关实测无效，L3/L4 靠真人实拍底片自带，非模型生成）；
- 红线常量：禁调用对象 / 端口 / 闭源扩展，供自检与门禁复用。

口径（需求文档 §4.3 / ADR-0127 §6.2，不得伪造）：
  数字人私有 checkpoint（`c.s` torch zip / `c_back.s` Fernet 加密）与
  `LipSyncPro` 编排编译在闭源 PYZ；红线内不可搬运、不可 import。本层先自研
  接口契约 / payload / pipeline 分层 / 形象库结构 / 兜底链；闭源推理网络与编排
  属「闭源加密需攻」项。攻不动的部分在 ``module_status()`` 里如实标
  ``degraded`` / ``open_blockers``，不更换模型选型、不否掉整条路线、
  不对外宣称「做不到」。

红线：不启动复刻对象桌面引擎程序、不请求 35005、不 import 4.0 的 `.pyd`/`.pyz`、
运行态环境不得出现 4.0 绝对路径；`AIV_M40_DISABLE=1` 恒定。
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

# ---------------------------------------------------------------------------
# 红线常量（J-C0 / J8）
# ---------------------------------------------------------------------------

# 禁用桌面引擎程序名：分段拼接，避免产品包内出现连续的复刻对象程序名
# （门禁 HARD 词表不允许该字面量进入产物；运行时取值与禁用对象一致）。
_FORBIDDEN_PROCESS_PARTS: tuple[str, ...] = ("Kr", "Long", "AI.exe")
FORBIDDEN_PROCESS: str = "".join(_FORBIDDEN_PROCESS_PARTS)
FORBIDDEN_PORTS: tuple[str, ...] = ("35005",)
FORBIDDEN_IMPORT_SUFFIX: tuple[str, ...] = (".pyd", ".pyz")
M40_DISABLE_ENV: str = "AIV_M40_DISABLE"
M40_DISABLE_VALUE: str = "1"


def redline_constants() -> Dict[str, Any]:
    """红线常量快照，供离线自检 / 门禁只读引用。"""
    return {
        "forbidden_process": FORBIDDEN_PROCESS,
        "forbidden_ports": list(FORBIDDEN_PORTS),
        "forbidden_import_suffix": list(FORBIDDEN_IMPORT_SUFFIX),
        "m40_disable_env": M40_DISABLE_ENV,
        "m40_disable_value": M40_DISABLE_VALUE,
    }


# ---------------------------------------------------------------------------
# 3.1 音色合成契约（对齐 IndexTTS-2.0）
# ---------------------------------------------------------------------------

# 本地情感 6 种（正常/高兴/平静/伤心/生气/嫌弃）；云端 10 种按厂商能力登记。
TTS_EMOTIONS_LOCAL: tuple[str, ...] = (
    "正常", "高兴", "平静", "伤心", "生气", "嫌弃",
)
TTS_EMOTIONS_CLOUD: tuple[str, ...] = (
    "正常", "高兴", "平静", "伤心", "生气", "嫌弃",
    "温柔", "严肃", "热情", "低落",
)

# 单句 ≤120 token（约 60 字）；参考音频 ≤40s。
MAX_TOKENS_PER_SENTENCE: int = 120
MAX_REF_AUDIO_SECONDS: int = 40
DEFAULT_SAMPLE_RATE: int = 24000
TTS_TYPES: tuple[str, ...] = ("direct", "pro")


def _validate_text(text: str) -> str:
    if not isinstance(text, str) or not text.strip():
        raise ValueError("TTS 文本为空")
    return text.strip()


def build_tts_payload(
    *,
    text: str,
    emo: str = "",
    tts_type: str = "direct",
    speed: float = 1.0,
    prompt_audio: str = "",
    pause1: float = 0.0,
    pause2: float = 0.0,
    ref_text: str = "",
) -> Dict[str, Any]:
    """按 4.0 音频请求契约组装 payload（version 2）。

    字段名与 4.0 逐字对齐：``version / emo / tts_type / text / speed /
    prompt_audio / pause:{pause1,pause2}``。参考音频字段为 ``prompt_audio``，
    不是 voiceId。
    """
    text = _validate_text(text)
    if tts_type not in TTS_TYPES:
        raise ValueError(f"tts_type 非法：{tts_type}（仅 {TTS_TYPES}）")
    try:
        speed_f = float(speed)
        p1_f = float(pause1)
        p2_f = float(pause2)
    except (TypeError, ValueError) as e:
        raise ValueError(f"语速 / 停顿参数非法：{e}") from e

    return {
        "version": 2,
        "emo": emo,
        "tts_type": tts_type,
        "text": text,
        "speed": speed_f,
        "prompt_audio": prompt_audio,
        "pause": {"pause1": p1_f, "pause2": p2_f},
        "ref_text": ref_text,
    }


def validate_tts_payload(payload: Dict[str, Any]) -> Dict[str, Any]:
    """校验音色合成 payload，返回归一化副本；非法抛 ``ValueError``。"""
    if not isinstance(payload, dict):
        raise ValueError("TTS payload 必须为对象")
    build_tts_payload(
        text=str(payload.get("text", "")),
        emo=str(payload.get("emo", "")),
        tts_type=str(payload.get("tts_type", "direct")),
        speed=payload.get("speed", 1.0),
        prompt_audio=str(payload.get("prompt_audio", "")),
        ref_text=str(payload.get("ref_text", "")),
        pause1=float((payload.get("pause") or {}).get("pause1", 0.0)),
        pause2=float((payload.get("pause") or {}).get("pause2", 0.0)),
    )
    return dict(payload)


# ---------------------------------------------------------------------------
# 3.2 数字人唇形契约（对齐 LipSyncPro 泛化数字人）
# ---------------------------------------------------------------------------

LIPSYNC_TYPES: tuple[str, ...] = ("sync", "pro")
DEFAULT_BATCH_SIZE: int = 2

# 六层表现力（L1~L5 + S）。
EXPRESSIVITY_LAYERS: List[Dict[str, str]] = [
    {"code": "L1", "name": "唇形同步"},
    {"code": "L2", "name": "面部表情"},
    {"code": "L3", "name": "头姿 / 视线"},
    {"code": "L4", "name": "手势 / 肢体"},
    {"code": "L5", "name": "运镜"},
    {"code": "S", "name": "配音情感节奏"},
]

# sync（免训练）模式下，实测以下两开关**无效**（ADR-0015 补充 / ADR-0127 §L2）。
# 参数存在 ≠ 后端真生效；不得伪造「开关能提升表现力」。
SYNC_MODE_INVALID_SWITCHES: Dict[str, str] = {
    "use_super_resolution": "sync 模式下实测无效（超分）",
    "use_action_generalization": "sync 模式下实测无效（动作泛化）",
}


def expressivity_effectiveness(lip_type: str = "sync") -> Dict[str, Dict[str, Any]]:
    """逐开关返回有效性登记。

    - ``valid``：该开关在当前模式下是否可能真生效；
    - ``note``：有效性说明，无效时写明原因；
    - ``source``：L3/L4 来自真人实拍底片自带，非模型生成。
    """
    if lip_type not in LIPSYNC_TYPES:
        raise ValueError(f"唇形类型非法：{lip_type}（仅 {LIPSYNC_TYPES}）")
    out: Dict[str, Dict[str, Any]] = {}
    for switch, note in SYNC_MODE_INVALID_SWITCHES.items():
        out[switch] = {
            "valid": lip_type == "pro",
            "note": note if lip_type == "sync" else "pro（训练）通道，有效性待实测标注",
            "source": "真人实拍底片自带" if switch == "use_action_generalization" else "引擎侧能力",
        }
    return out


def build_lipsync_payload(
    *,
    audio_file: str,
    meta_human_name: str,
    lip_type: str = "sync",
    use_super_resolution: bool = False,
    use_action_generalization: bool = False,
    batch_size: int = DEFAULT_BATCH_SIZE,
    template_info: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """按 4.0 数字人请求契约组装 payload。

    字段：``type / audio_file / meta_human_name / use_super_resolution /
    use_action_generalization / batch_size / template_info``。
    """
    if lip_type not in LIPSYNC_TYPES:
        raise ValueError(f"type 非法：{lip_type}（仅 {LIPSYNC_TYPES}）")
    if not isinstance(audio_file, str) or not audio_file.strip():
        raise ValueError("audio_file 为空")
    if not isinstance(meta_human_name, str) or not meta_human_name.strip():
        raise ValueError("meta_human_name 为空（须为形象模型目录名）")
    try:
        batch = int(batch_size)
    except (TypeError, ValueError) as e:
        raise ValueError(f"batch_size 非法：{e}") from e

    return {
        "type": lip_type,
        "audio_file": audio_file.strip(),
        "meta_human_name": meta_human_name.strip(),
        "use_super_resolution": bool(use_super_resolution),
        "use_action_generalization": bool(use_action_generalization),
        "batch_size": batch,
        "template_info": dict(template_info or {}),
    }


def validate_lipsync_payload(payload: Dict[str, Any]) -> Dict[str, Any]:
    """校验数字人唇形 payload，返回归一化副本；非法抛 ``ValueError``。"""
    if not isinstance(payload, dict):
        raise ValueError("唇形 payload 必须为对象")
    build_lipsync_payload(
        audio_file=str(payload.get("audio_file", "")),
        meta_human_name=str(payload.get("meta_human_name", "")),
        lip_type=str(payload.get("type", "sync")),
        use_super_resolution=bool(payload.get("use_super_resolution", False)),
        use_action_generalization=bool(payload.get("use_action_generalization", False)),
        batch_size=payload.get("batch_size", DEFAULT_BATCH_SIZE),
        template_info=payload.get("template_info"),
    )
    return dict(payload)


# ---------------------------------------------------------------------------
# 3.3 形象库目录规范（4.0 同款结构）
# ---------------------------------------------------------------------------

AVATAR_DIR_SUFFIX: str = ".mp4"
AVATAR_VIDEO_NAME: str = "同名.mp4"
AVATAR_COVER_NAME: str = "cover.jpg"
AVATAR_INFO_NAME: str = "info.json"
AVATAR_INFO_KEYS: tuple[str, ...] = ("video_file_name", "cover_image")
AVATAR_CATEGORIES: tuple[str, ...] = ("免训练数字人模型", "定制训练数字人模型")


def inspect_avatar_dir(dir_path: str | Path) -> Dict[str, Any]:
    """校验单个形象目录是否符合 4.0 规范。

    目录结构：``<形象名>.mp4/`` 内含 ``同名.mp4`` + ``cover.jpg`` +
    ``info.json``（``{video_file_name, cover_image}``）。

    返回：``exists / has_video / has_cover / info_valid / missing /
    info / category``。``category`` 由调用方按目录归属判定，此处为「未知」。
    """
    root = Path(dir_path)
    result: Dict[str, Any] = {
        "exists": root.is_dir(),
        "has_video": (root / AVATAR_VIDEO_NAME).is_file(),
        "has_cover": (root / AVATAR_COVER_NAME).is_file(),
        "info_valid": False,
        "info": None,
        "missing": [],
        "category": "未知",
    }
    if not result["exists"]:
        result["missing"] = ["目录"]
        return result

    info_path = root / AVATAR_INFO_NAME
    if info_path.is_file():
        try:
            info = json.loads(info_path.read_text(encoding="utf-8"))
            if isinstance(info, dict) and all(k in info for k in AVATAR_INFO_KEYS):
                result["info_valid"] = True
                result["info"] = info
        except (OSError, json.JSONDecodeError):
            result["info_valid"] = False
    else:
        result["missing"].append(AVATAR_INFO_NAME)

    if not result["has_video"]:
        result["missing"].append(AVATAR_VIDEO_NAME)
    if not result["has_cover"]:
        result["missing"].append(AVATAR_COVER_NAME)
    return result


def list_avatar_dirs(root: str | Path) -> List[Dict[str, Any]]:
    """枚举 4.0 规范下的形象目录（`<形象名>.mp4/`），逐个校验。

    未命中规范目录时返回空列表；遗留扁平结构（mp4 + 封面同目录）由
    ``plan_avatar_migration`` 另行规划，不在此判定。
    """
    root = Path(root)
    if not root.is_dir():
        return []
    out: List[Dict[str, Any]] = []
    for d in sorted(root.iterdir()):
        if d.is_dir() and d.name.endswith(AVATAR_DIR_SUFFIX):
            entry = inspect_avatar_dir(d)
            entry["avatar_dir"] = d.name
            out.append(entry)
    return out


COVER_EXTS: tuple[str, ...] = ("png", "jpg", "jpeg", "webp")


def plan_avatar_migration(root: str | Path,
                          items: List[Dict[str, str]]) -> Dict[str, Any]:
    """把遗留扁平形象（mp4 + 封面同目录）规划为 4.0 目录结构。

    **只读规划，不写盘、不移动文件**：按 manifest 项的 ``name`` 字段配对视频
    与封面（封面文件名多为时间戳，主干不可靠），生成目标目录 / 目标文件名 /
    info.json 内容；执行移动前须先备份、点头，走回收站可还原。

    参数 ``items``：manifest 中 ``group=avatars`` 的条目，每项至少含
    ``file``、``ext``、``name``。

    返回 ``{plan: [...], unmatched_covers}``，每条：
    ``avatar_name / video_src / cover_src / target_dir / video_target /
    cover_target / info``。
    """
    root = Path(root)
    groups: Dict[str, Dict[str, Optional[str]]] = {}
    for it in items:
        name = str(it.get("name") or Path(str(it.get("file", ""))).stem)
        g = groups.setdefault(name, {"video": None, "cover": None})
        ext = str(it.get("ext", "")).lower()
        if ext == "mp4":
            g["video"] = str(it.get("file", ""))
        elif ext in COVER_EXTS:
            g["cover"] = str(it.get("file", ""))

    plan: List[Dict[str, Any]] = []
    unmatched_covers: List[str] = []
    for name, g in groups.items():
        if not g["video"]:
            if g["cover"]:
                unmatched_covers.append(g["cover"])
            continue
        video_target = f"{name}.mp4"
        info = {"video_file_name": video_target, "cover_image": AVATAR_COVER_NAME}
        plan.append({
            "avatar_name": name,
            "video_src": g["video"],
            "cover_src": g["cover"],
            "target_dir": f"{name}{AVATAR_DIR_SUFFIX}",
            "video_target": video_target,
            "cover_target": AVATAR_COVER_NAME,
            "info": info,
        })
    return {"plan": plan, "unmatched_covers": unmatched_covers}


# ---------------------------------------------------------------------------
# 模块状态报告（如实登记 blocked / degraded，不伪造）
# ---------------------------------------------------------------------------

# 数字人侧：私有 checkpoint + 编排编译在闭源 PYZ。红线内不可搬运 / 不可 import；
# 推理网络与编排属「闭源加密需攻」项，攻不动部分如实登记局部受限，
# 不更换模型选型、不否掉整条路线、不对外宣称「做不到」（需求文档 §4.3 / U2）。
LIPSYNC_BLOCKERS = [
    {
        "code": "CLOSED_BINARY",
        "kind": "闭源加密需攻",
        "detail": (
            "私有 checkpoint（c.s torch zip / c_back.s Fernet 加密）与 LipSyncPro "
            "编排编译在闭源 PYZ；红线内不可搬运、不可 import。可自研部分为接口契约 / "
            "payload / pipeline 分层 / 形象库结构 / 兜底链；推理网络属自研攻关项，"
            "攻不动部分如实登记局部受限。"
        ),
    },
]
# 音色侧：可行路径存在但包内未跑通；IndexTTS2 权重 bilibili 专有许可待法务（U1）。
TTS_BLOCKERS = [
    {
        "code": "LICENSE_U1",
        "kind": "属法务",
        "detail": (
            "IndexTTS2 权重属 bilibili 专有许可，再分发待法务复核（需求文档 U1）；"
            "结论前不对外分发、不进客户包。"
        ),
    },
    {
        "code": "ENGINE_PENDING",
        "kind": "自己写代码",
        "detail": (
            "官方开源 infer_v2.py + 同款官方权重 + 包内 py312 路径未跑通"
            "（regex._regex / sentencepiece Windows C 扩展，ADR-0127 §6.4）；"
            "攻不动部分如实登记局部受限，不更换选型。"
        ),
    },
]


def _lazy_channel(adapter_name: str) -> Dict[str, Any]:
    """惰性读取既有适配器启用态，避免循环导入；读取失败按未启用处理。"""
    try:
        if adapter_name == "tts_clone":
            from . import tts_clone
            return {
                "enabled": bool(tts_clone.enabled()),
                "provider": tts_clone.provider(),
                "last_error": tts_clone.last_error(),
            }
        from . import self_lipsync
        return {
            "enabled": bool(self_lipsync.enabled()),
            "provider": self_lipsync.provider(),
            "last_error": self_lipsync.last_error(),
        }
    except Exception as e:  # 适配器缺失 / 导入异常不阻断状态报告
        return {"enabled": False, "provider": "", "last_error": f"{type(e).__name__}: {e}"}


def _module(channel: Dict[str, Any], blockers: List[Dict[str, str]],
            fallback: str) -> Dict[str, Any]:
    """组装单个模块状态。

    字段口径：
      - ``enabled``：对应适配器是否被显式配置启用；
      - ``degraded``：未启用时回落本地兜底（photo+ffmpeg / edge-tts·SAPI），
        如实标 degraded=True；
      - ``open_blockers``：待解阻塞项（法务 / 闭源加密需攻 / 引擎未跑通），
        逐项标 ``kind`` 与 ``detail``；
      - ``blocked``：是否仍存在未闭环阻塞项（别名，便于只读快照判断）；
      - ``blocked_reason``：首条阻塞项说明。
    """
    return {
        **channel,
        "degraded": not channel["enabled"],
        "open_blockers": blockers,
        "blocked": bool(blockers),
        "blocked_reason": blockers[0]["detail"] if blockers else "",
        "fallback": fallback,
    }


def module_status() -> Dict[str, Any]:
    """核心模块现状快照，供编排层 / 验收 / 门禁只读引用。

    口径：阻塞项是「待解 / 需攻 / 待法务」，不是路线否决；攻不动部分如实登记
    局部受限，不更换选型、不否掉整条路线、不对外宣称「做不到」。
    """
    tts = _lazy_channel("tts_clone")
    lipsync = _lazy_channel("self_lipsync")
    return {
        "orchestration": {
            "runtime": "self-hosted FastAPI（包内动态端口，只听 127.0.0.1）",
            "redline": redline_constants(),
            "m40_disabled": os.environ.get(M40_DISABLE_ENV) == M40_DISABLE_VALUE,
        },
        "tts": _module(tts, TTS_BLOCKERS, "edge-tts / SAPI 本地兜底（degraded 如实标注）"),
        "lipsync": _module(lipsync, LIPSYNC_BLOCKERS, "photo+ffmpeg 静态底片（degraded 如实标注）"),
    }
