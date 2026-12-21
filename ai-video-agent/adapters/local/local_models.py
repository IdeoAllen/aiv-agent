"""本地模型 / 独立运行时清单（ADR-0138 · 只读定义，不触发下载）。

形态决策（owner 2026-12-11 已决）：
- 安装包**轻量**：torch 运行时与模型权重不随包预载，用户在配置页按需下载；
- 运行时（torch cu128 + 隔离 venv）走**独立安装器**，与权重下载分两步；
- 本地通道在质量验收达标前**可见标灰**，不可选；门控状态如实上报，不冒充可用；
- GPU 基准 8GB，接受降级 + 长超时，本地通道超时与云通道 900s 解耦。

本模块只维护清单元数据（文件 / 来源 / 体积 / 许可 / 门控），下载执行、校验、
进度由下载端点（W3）实现；清单内 sha256 在安装器打包后回填，当前未验证。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

# 下载渠道优先级：ModelScope 优先，HF 镜像兜底；公司自有 CDN 二期。
CHANNELS: List[str] = ["modelscope", "hf_mirror"]

# 质量门控状态：
#   pending  —— 链路已通，相似度 / 稳定性待验收；
#   blocked  —— 观感硬缺口未补齐，暂不可选；
#   passed   —— 三方抽帧听片验收通过，可对客户开放。
GATE_PENDING = "pending"
GATE_BLOCKED = "blocked"
GATE_PASSED = "passed"


# 下载渠道 URL 模板：ModelScope 优先（大陆直连），HF 镜像兜底。
_CHANNEL_URL_TPL = {
    "modelscope": "https://www.modelscope.cn/models/{repo}/resolve/master/{remote}",
    "hf_mirror": "https://hf-mirror.com/{repo}/resolve/main/{remote}",
}


def _model(id_: str, name: str, rel_path: str, size_mb: float,
           source: str, license_name: str, repo: str, remote: str,
           sha256: str = "") -> Dict[str, Any]:
    return {
        "id": id_,
        "name": name,
        "rel_path": rel_path,          # 相对 models-local 根
        "size_mb": round(size_mb, 1),
        "source": source,              # modelscope / hf_mirror
        "repo": repo,                  # 仓库 id（ModelScope / HF）
        "remote": remote,             # 仓库内相对文件路径
        "license": license_name,
        "sha256": sha256,              # 安装器打包后回填；空 = 未校验
        "verified": bool(sha256),
    }


def download_urls(model: Dict[str, Any]) -> List[str]:
    """某模型按渠道优先级展开为候选直链（主渠道失败依次兜底）。"""
    if not model.get("repo") or not model.get("remote"):
        return []
    return [_CHANNEL_URL_TPL[ch].format(repo=model["repo"], remote=model["remote"])
            for ch in CHANNELS if ch in _CHANNEL_URL_TPL]


LIST: Dict[str, Dict[str, Any]] = {
    "lipsync": {
        "label": "本地真唇形引擎（MuseTalk 1.5）",
        "kind": "lipsync",
        "runtime": {
            "venv": "runtime-local",
            "installer": "standalone",   # 独立安装器，不随权重包捆绑
            "python": "3.12",
            "note": "torch 2.7.1+cu128 + 隔离 venv，独立一步安装；体积待安装器打包回填",
            "size_mb_est": 5540.0,
        },
        "models": [
            _model("musetalk-unet", "MuseTalk UNet V1.5",
                   "musetalkV15/unet.pth", 3242.6,
                   "modelscope", "MuseTalk 权重许可（法务复核中）",
                   "TMElyralab/MuseTalk", "musetalkV15/unet.pth"),
            _model("musetalk-json", "MuseTalk 配置 JSON",
                   "musetalkV15/musetalk.json", 0.01,
                   "modelscope", "MuseTalk 权重许可（法务复核中）",
                   "TMElyralab/MuseTalk", "musetalkV15/musetalk.json"),
            _model("sd-vae", "SD-VAE（4ch latent）",
                   "sd-vae", 160.0,
                   "modelscope", "OpenRAIL-M（法务复核中）",
                   "stabilityai/sd-vae-ft-mse", "diffusion_pytorch_model.safetensors"),
            _model("face-parse-resnet18", "FaceParsing ResNet18",
                   "face-parse-bisent/resnet18-5c106cde.pth", 46.8,
                   "modelscope", "facexlib 依赖（法务复核中）",
                   "ManyOtherFunctions/face-parse-bisent", "resnet18-5c106cde.pth"),
            _model("face-parse-parsenet", "FaceParsing 79999_iter",
                   "face-parse-bisent/79999_iter.pth", 53.3,
                   "modelscope", "facexlib 依赖（法务复核中）",
                   "ManyOtherFunctions/face-parse-bisent", "79999_iter.pth"),
            _model("whisper-tiny", "Whisper-tiny 音频特征",
                   "whisper", 148.3,
                   "modelscope", "Whisper 许可（法务复核中）",
                   "openai/whisper-tiny", "pytorch_model.bin"),
        ],
        "quality_gate": GATE_BLOCKED,
        "gate_note": "身份一致性 / 嘴周清晰度 / 单条耗时未达标；8GB 下需 ≥720p 正面近景素材并三方听片验收",
        "channels": CHANNELS,
        "gpu_minimum": "8GB（降级 + 长超时）",
    },
    "tts": {
        "label": "本地声音克隆引擎（Qwen3-TTS 0.6B-Base）",
        "kind": "tts",
        "runtime": {
            "venv": "runtime-tts",
            "installer": "standalone",
            "python": "3.12",
            "note": "transformers 4.57.3 / accelerate 1.12.0，独立 venv，与唇形链路隔离",
            "size_mb_est": 5540.0,
        },
        "models": [
            _model("qwen3tts-main", "Qwen3-TTS 0.6B 主模型",
                   "qwen3tts-0.6b-base", 1744.6,
                   "modelscope", "Apache-2.0",
                   "Qwen/Qwen3-TTS-12Hz-0.6B-Base", "model.safetensors"),
            _model("qwen3tts-speech-tokenizer", "Speech Tokenizer",
                   "qwen3tts-0.6b-base/speech_tokenizer", 650.7,
                   "modelscope", "Apache-2.0",
                   "Qwen/Qwen3-TTS-12Hz-0.6B-Base", "speech_tokenizer/model.safetensors"),
        ],
        "quality_gate": GATE_PENDING,
        "gate_note": "出片规格达标；相似度 ICL A/B、批量稳定性待验收",
        "channels": CHANNELS,
        "gpu_minimum": "8GB",
    },
}


def get(kind: str) -> Optional[Dict[str, Any]]:
    return LIST.get(kind)


def total_model_size_mb(kind: str) -> float:
    """该能力所有权重体积合计（不含独立运行时）。"""
    entry = LIST.get(kind)
    if not entry:
        return 0.0
    return round(sum(m["size_mb"] for m in entry["models"]), 1)


def summary(kind: str) -> Dict[str, Any]:
    """供前端 / 快照读取的精简视图。"""
    entry = LIST.get(kind)
    if not entry:
        return {}
    return {
        "kind": kind,
        "label": entry["label"],
        "quality_gate": entry["quality_gate"],
        "gate_note": entry["gate_note"],
        "channels": entry["channels"],
        "gpu_minimum": entry["gpu_minimum"],
        "runtime_venv": entry["runtime"]["venv"],
        "runtime_installer": entry["runtime"]["installer"],
        "runtime_size_mb_est": entry["runtime"]["size_mb_est"],
        "model_size_mb": total_model_size_mb(kind),
        "models": entry["models"],
    }
