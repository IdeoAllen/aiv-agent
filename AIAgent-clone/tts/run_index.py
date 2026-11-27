"""
IndexTTS2 音色克隆推理入口（官方 v2 代码 + 本地权重）
=====================================================
输入：参考音（5-15 秒干净人声）+ 文案
输出：克隆该音色的配音 wav

用法
----
python run_index.py --model-dir <checkpoints 目录> --ref 参考音.wav \
                    --text "文案" --out out.wav [--device cuda:0] [--emo 情感参考音]

设计
----
* 权重目录自带 HF hub 快照（w2v-bert / bigvgan / maskgct / campplus），这里自动发现，不需要手工配。
* 环境由外部指定（不自建 venv），缺依赖时给出可执行提示并以非零码退出。
* 失败信息写 stderr，上层据此决定是否回退到免费音色引擎。
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
VENDOR = HERE / "vendor"
DEPS = VENDOR / "_deps"
sys.path.insert(0, str(VENDOR))
if DEPS.exists():  # 项目内私有依赖（tiktoken / whisper / pypinyin / WeTextProcessing）
    sys.path.insert(0, str(DEPS))


def emit(msg: str):
    print(f"[index2] {msg}", flush=True)


def find_aux(md: Path) -> dict:
    """从权重目录的 hub 快照里定位 v2 需要的 4 个辅助模型。"""
    hub = md / "hub"
    aux = {}

    def snap_dir(pat: str) -> str:
        hits = sorted(hub.glob(pat))
        return str(hits[-1].parent) if hits else ""

    def first_file(pat: str) -> str:
        hits = sorted(hub.glob(pat))
        return str(hits[-1]) if hits else ""

    aux["w2v_bert"] = snap_dir("models--facebook--w2v-bert-2.0/snapshots/*/config.json")
    aux["bigvgan"] = snap_dir("models--nvidia--bigvgan*/snapshots/*/config.json")
    aux["campplus"] = first_file("models--funasr--campplus/snapshots/*/*campplus*.bin")
    aux["semantic_codec"] = first_file("models--amphion--MaskGCT/snapshots/*/semantic_codec/*.safetensors")
    return aux


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model-dir", required=True)
    ap.add_argument("--ref", required=True)
    ap.add_argument("--text", default="")
    ap.add_argument("--text-file", default="")
    ap.add_argument("--out", required=True)
    ap.add_argument("--device", default="")
    ap.add_argument("--fp32", action="store_true")
    ap.add_argument("--emo", default="", help="情感参考音")
    ap.add_argument("--emo-alpha", type=float, default=1.0)
    args = ap.parse_args()

    md = Path(args.model_dir).resolve()
    if not (md / "config.yaml").exists() and (md / "checkpoints" / "config.yaml").exists():
        md = md / "checkpoints"
    if not (md / "config.yaml").exists():
        emit(f"找不到 config.yaml：{md}")
        return 2

    text = args.text
    if args.text_file:
        text = Path(args.text_file).read_text("utf-8").strip()
    if not text.strip():
        emit("文案为空")
        return 2

    os.environ.setdefault("HF_HOME", str(md))
    os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
    os.environ["HF_HUB_OFFLINE"] = "1"

    try:
        import torch

        from indextts.infer_v2 import IndexTTS2
    except Exception as e:  # noqa: BLE001
        emit(f"依赖缺失：{type(e).__name__}: {e}")
        emit("该引擎需要 torch / transformers 4.4x+ / omegaconf / librosa / safetensors 等")
        return 3

    aux = find_aux(md)
    missing = [k for k, v in aux.items() if not v]
    if missing:
        emit(f"辅助模型缺失：{', '.join(missing)}（应在 {md / 'hub'} 下）")
        return 4
    for k, v in aux.items():
        name = Path(v).name if Path(v).is_file() else Path(v).parent.name
        emit(f"  {k}: {name}")

    device = args.device or ("cuda:0" if torch.cuda.is_available() else "cpu")
    t0 = time.time()
    emit(f"加载模型 device={device}")
    try:
        tts = IndexTTS2(cfg_path=str(md / "config.yaml"), model_dir=str(md),
                        use_fp16=not args.fp32, device=device,
                        use_cuda_kernel=False, use_qwen_emo=False, aux_paths=aux)
    except Exception as e:  # noqa: BLE001
        emit(f"模型加载失败：{type(e).__name__}: {e}")
        return 5
    emit(f"模型就绪 {time.time()-t0:.1f}s")

    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    kw = {}
    if args.emo and Path(args.emo).exists():
        kw["emo_audio_prompt"] = str(Path(args.emo).resolve())
        kw["emo_alpha"] = max(0.0, min(1.0, args.emo_alpha))

    t1 = time.time()
    try:
        tts.infer(spk_audio_prompt=str(Path(args.ref).resolve()), text=text,
                  output_path=str(Path(args.out).resolve()), verbose=False, **kw)
    except Exception as e:  # noqa: BLE001
        emit(f"合成失败：{type(e).__name__}: {e}")
        return 6

    out = Path(args.out)
    if not out.exists() or out.stat().st_size < 2000:
        emit("输出文件异常（为空或过小）")
        return 7
    emit(f"完成 {time.time()-t1:.1f}s / {out.stat().st_size/1024:.0f}KB")
    print(str(out), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
