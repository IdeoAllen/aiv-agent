# coding=utf-8
"""本地克隆 TTS 最小推理入口（Qwen3-TTS 0.6B-Base，Apache-2.0）。

产品适配器经子进程隔离调用，与本地唇形链路各自独立 venv。
用法:
  python run_local_tts.py --ref <wav> --text <文案> --out <wav> [--language Chinese] [--ref-text <转写稿>]
未给 --ref-text 时走 x_vector_only_mode（仅说话人嵌入，免转写稿）。
模型目录可由 --model_dir / 环境变量覆盖，缺省相对包根解析，不写死本机绝对路径。
"""
import argparse
import os
import time
from pathlib import Path

# —— 资源阈值：CPU 线程封顶，避免推理吃满多核（须在 import torch 前生效）——
for _v in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS",
           "NUMEXPR_NUM_THREADS"):
    os.environ.setdefault(_v, os.environ.get("AIV_CPU_THREADS", "4"))

import torch
import soundfile as sf

try:
    torch.set_num_threads(int(os.environ.get("AIV_CPU_THREADS", "4")))
except Exception:
    pass

from qwen_tts import Qwen3TTSModel

_HERE = Path(__file__).resolve().parent
_PKG_ROOT = _HERE.parent


def _default_model_dir() -> str:
    return (os.environ.get("AIV_TTS_MODEL_DIR", "").strip()
            or str(_PKG_ROOT / "models-local" / "qwen3tts-0.6b-base"))


def _resolve_snapshot(model_dir: str) -> str:
    """在 model_dir 下定位真实模型快照目录（含 config.json）。

    兼容 HF 缓存层级 ``models/Qwen--<repo>/snapshots/<rev>``；若 model_dir 本身
    已含模型文件则原样返回。
    """
    p = Path(model_dir)
    if (p / "config.json").is_file():
        return str(p)
    snapshots = sorted(p.glob("models/*/snapshots/*"))
    for snap in snapshots:
        if (snap / "config.json").is_file():
            return str(snap)
    if snapshots:
        return str(snapshots[0])
    return str(p)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ref", required=True, help="参考音频 wav")
    ap.add_argument("--text", required=True, help="待合成文案")
    ap.add_argument("--out", required=True, help="输出 wav")
    ap.add_argument("--model_dir", default=_default_model_dir())
    ap.add_argument("--language", default="Chinese")
    ap.add_argument("--ref-text", default="", help="参考音频转写稿；为空走 xvec 模式")
    ap.add_argument("--dtype", default="bf16", choices=["bf16", "fp16", "fp32"])
    args = ap.parse_args()

    model_dir = _resolve_snapshot(args.model_dir)
    dtype = {"bf16": torch.bfloat16, "fp16": torch.float16, "fp32": torch.float32}[args.dtype]

    t0 = time.time()
    model = Qwen3TTSModel.from_pretrained(
        model_dir,
        device_map="cuda:0",
        dtype=dtype,
        attn_implementation="sdpa",
    )
    load_sec = time.time() - t0
    print(f"[load] {load_sec:.1f}s model_dir={model_dir}", flush=True)

    t1 = time.time()
    kwargs = dict(
        text=args.text,
        language=args.language,
        ref_audio=args.ref,
    )
    if args.ref_text.strip():
        kwargs["ref_text"] = args.ref_text.strip()
        kwargs["x_vector_only_mode"] = False
    else:
        kwargs["x_vector_only_mode"] = True

    wavs, sr = model.generate_voice_clone(**kwargs)
    gen_sec = time.time() - t1

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    sf.write(args.out, wavs[0], sr)
    dur = len(wavs[0]) / sr
    mem = torch.cuda.max_memory_allocated() / 1024**3
    print(f"[gen] {gen_sec:.1f}s  sr={sr} dur={dur:.2f}s  peak_mem={mem:.2f}GB  out={args.out}", flush=True)


if __name__ == "__main__":
    main()
