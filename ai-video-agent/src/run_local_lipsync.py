"""本地 MuseTalk v15 真唇形推理脚本（进包版 · 路径参数化）。

链路：形象视频帧 + 配音 → SFD 人脸框 → VAE 编码 → UNet 音频驱动 → VAE 解码
→ BiSeNet 面部解析 blending → 拼帧 + 合音频 mp4。

模型/源码/临时目录均可由命令行或环境变量覆盖；缺省相对包根解析，不写死任何
本机绝对路径。与上游 scripts/inference.py 的差异：不复用 preprocessing.py
（其顶层强绑 mmpose DWPose 初始化），改用自带 SFD 检测器直出人脸框。
"""
import os
import sys
import copy
import argparse
import subprocess
from pathlib import Path

# —— 资源阈值：CPU 线程封顶，避免推理吃满多核（8GB 笔记本卡/便携机保护）——
# 必须在 import numpy / cv2 / torch 之前生效。
for _v in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS",
           "NUMEXPR_NUM_THREADS"):
    os.environ.setdefault(_v, os.environ.get("AIV_CPU_THREADS", "4"))

import numpy as np
import cv2
import torch

# CPU 推理线程同样封顶
try:
    torch.set_num_threads(int(os.environ.get("AIV_CPU_THREADS", "4")))
except Exception:
    pass

_HERE = Path(__file__).resolve().parent
_PKG_ROOT = _HERE.parent


def _free_vb_gb() -> float:
    """当前 CUDA 空闲显存（GB）；CPU 推理返回 0。"""
    if not torch.cuda.is_available():
        return 0.0
    try:
        free, _total = torch.cuda.mem_get_info()
        return free / 1024 ** 3
    except Exception:
        return 0.0


def _pick_batch(preferred: int, free_gb: float) -> int:
    """按空闲显存降档选 batch：优先 preferred，不足逐级降到 1，避免爆显存 OOM。

    8GB 卡给系统/桌面保留余量；batch=1 为最低档，显存再不足则交由上层 OOM 兜底回落。
    """
    for bs in (preferred, 2, 1):
        if bs > preferred:
            continue
        if bs == 1 or free_gb <= 0 or free_gb >= 2.4:
            return bs
    return 1


def _default_models() -> str:
    return os.environ.get("AIV_MODELS_LOCAL", "").strip() or str(_PKG_ROOT / "models-local")


def _default_src() -> str:
    return str(_PKG_ROOT / "src" / "MuseTalk-main")


MODELS = _default_models()
SRC = _default_src()
UTILS = os.path.join(SRC, "musetalk", "utils")
sys.path.insert(0, SRC)
sys.path.insert(0, UTILS)

# torch 2.6+ 默认 weights_only=True，resnet18/79999 为 legacy tar/pickle，需放开
_orig_load = torch.load
def _load(*a, **k):
    k.setdefault("weights_only", False)
    return _orig_load(*a, **k)
torch.load = _load

from musetalk.models.vae import VAE
from musetalk.models.unet import UNet, PositionalEncoding
from musetalk.utils.audio_processor import AudioProcessor
from musetalk.utils.face_parsing import FaceParsing
from musetalk.utils.blending import get_image
from musetalk.utils.utils import datagen, get_video_fps
from face_detection.api import FaceAlignment, LandmarksType
from transformers import WhisperModel


def detect_faces(frames, fa, device):
    """逐帧 SFD 检测人脸框；漏检帧复用上一帧；首帧漏检返回 None。"""
    boxes = []
    prev = None
    for f in frames:
        det = fa.get_detections_for_batch(np.expand_dims(f, 0))
        box = det[0]
        if box is None:
            box = prev
        else:
            prev = box
        boxes.append(box)
    return boxes


def unsharp_mask(img, amount=0.3, sigma=1.0):
    """轻度边缘锐化：只恢复边缘对比，不重绘身份 / 不生成新皮肤纹理。

    amount=0 关闭。低清素材放大后边缘发软，这里做 unsharp 差分叠加缓解；
    过度锐化会出白边、塑料感，故默认强度压在 0.3。
    """
    if amount <= 0:
        return img
    blur = cv2.GaussianBlur(img, (0, 0), sigma)
    return cv2.addWeighted(img, 1 + amount, blur, -amount, 0)


def main(args):
    models_dir = args.models_dir
    device = torch.device("cuda:0" if torch.cuda.is_available() else "cpu")
    use_fp16 = args.use_float16

    # —— 显存预算：按加载前空闲显存把 batch 降到安全档，避免爆显存 OOM ——
    free_gb = _free_vb_gb()
    args.batch_size = _pick_batch(args.batch_size, free_gb)
    print(f"device={device} free_vram={free_gb:.2f}GB batch_size={args.batch_size} "
          f"fp16={use_fp16} cpu_threads={os.environ.get('AIV_CPU_THREADS', '4')}")

    # 1. 加载模型
    vae = VAE(model_path=os.path.join(models_dir, "sd-vae"), use_float16=use_fp16)
    unet = UNet(unet_config=os.path.join(models_dir, "musetalkV15", "musetalk.json"),
                model_path=os.path.join(models_dir, "musetalkV15", "unet.pth"),
                use_float16=use_fp16, device=device)
    pe = PositionalEncoding(d_model=384)
    pe = pe.to(device)

    audio_processor = AudioProcessor(feature_extractor_path=os.path.join(models_dir, "whisper"))
    weight_dtype = unet.model.dtype
    whisper = WhisperModel.from_pretrained(os.path.join(models_dir, "whisper"))
    whisper = whisper.to(device=device, dtype=weight_dtype).eval()
    whisper.requires_grad_(False)

    _fp_dir = os.path.join(models_dir, "face-parse-bisent")
    fp = FaceParsing(left_cheek_width=90, right_cheek_width=90,
                     resnet_path=os.path.join(_fp_dir, "resnet18-5c106cde.pth"),
                     model_pth=os.path.join(_fp_dir, "79999_iter.pth"))
    dev_str = "cuda:0" if torch.cuda.is_available() else "cpu"
    fa = FaceAlignment(LandmarksType._2D, flip_input=False, device=dev_str)

    # 2. 读取视频帧
    cap = cv2.VideoCapture(args.video_path)
    frames = []
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        frames.append(frame)
    cap.release()
    if not frames:
        raise RuntimeError("视频无可读帧：" + args.video_path)
    fps = get_video_fps(args.video_path) or args.fps
    print(f"frames={len(frames)} fps={fps:.2f}")

    boxes = detect_faces(frames, fa, device)
    if boxes[0] is None:
        raise RuntimeError("首帧未检出人脸，无法定位唇形区域")

    # 3. 音频特征
    whisper_input_features, librosa_length = audio_processor.get_audio_feature(
        args.audio_path, weight_dtype=weight_dtype)
    whisper_chunks = audio_processor.get_whisper_chunk(
        whisper_input_features, device, weight_dtype, whisper, librosa_length,
        fps=fps, audio_padding_length_left=2, audio_padding_length_right=2)

    # 4. 逐帧编码 VAE latent
    input_latent_list = []
    for bbox, frame in zip(boxes, frames):
        x1, y1, x2, y2 = bbox
        y2 = min(y2 + args.extra_margin, frame.shape[0])
        crop = frame[y1:y2, x1:x2]
        crop = cv2.resize(crop, (256, 256), interpolation=cv2.INTER_LANCZOS4)
        input_latent_list.append(vae.get_latents_for_unet(crop))

    # 首尾翻转补帧（与官方一致）
    frame_list_cycle = frames + frames[::-1]
    coord_list_cycle = boxes + boxes[::-1]
    latent_cycle = input_latent_list + input_latent_list[::-1]

    # 5. 批推理
    timesteps = torch.tensor([0], device=device)
    gen = datagen(whisper_chunks=whisper_chunks, vae_encode_latents=latent_cycle,
                  batch_size=args.batch_size, delay_frame=0, device=device)
    res_frame_list = []
    for whisper_batch, latent_batch in gen:
        audio_feature_batch = pe(whisper_batch).to(dtype=unet.model.dtype)
        latent_batch = latent_batch.to(dtype=unet.model.dtype)
        try:
            pred = unet.model(latent_batch, timesteps,
                               encoder_hidden_states=audio_feature_batch).sample
            recon = vae.decode_latents(pred)
        except torch.cuda.OutOfMemoryError:
            torch.cuda.empty_cache()
            raise RuntimeError(
                "本地唇形推理显存不足（OOM）：请关闭占用显存的程序后重试，"
                "或改用云端唇形通道。")
        for rf in recon:
            res_frame_list.append(rf)
        # 批后释放中间张量，回收显存，避免长视频累计占满
        del pred, recon, latent_batch, whisper_batch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()

    # 6. 贴回原图 + blending
    out_dir = args.result_dir
    os.makedirs(out_dir, exist_ok=True)
    # 增强器：GFPGAN 只增强人脸区域（对齐 512 空间修复 → 解析掩膜羽化贴回），
    # 纯生成式细节恢复，补的是 256 贴回区丢掉的皮肤/睫毛/牙齿高频。
    enhancer = None
    if args.enhancer and str(args.enhancer).lower() not in ("", "none", "off"):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from gfpgan_lite import maybe_build
        enhancer = maybe_build(os.path.join(models_dir, "gfpgan"), args.enhancer_blend)
        if enhancer is not None:
            print(f"enhancer={args.enhancer} blend={args.enhancer_blend}")
    # 静态形象（口播默认）：源帧逐帧一致 → 复用首帧人脸布局，掩膜恒定不抖动
    is_static = True
    step = max(1, len(frames) // 8)
    for k in range(0, len(frames), step):
        if not np.array_equal(frames[0], frames[k]):
            is_static = False
            break

    for i, res_frame in enumerate(res_frame_list):
        bbox = coord_list_cycle[i % len(coord_list_cycle)]
        ori = copy.deepcopy(frame_list_cycle[i % len(frame_list_cycle)])
        x1, y1, x2, y2 = bbox
        y2 = min(y2 + args.extra_margin, ori.shape[0])
        try:
            res_frame = cv2.resize(res_frame.astype(np.uint8), (x2 - x1, y2 - y1))
        except Exception:
            continue
        combine = get_image(ori, res_frame, [x1, y1, x2, y2],
                            upper_boundary_ratio=args.upper_boundary_ratio,
                            mode=args.parsing_mode, fp=fp)
        # detail_gain：把原帧高频细节按权重叠回嘴部（0=关，过大出重影）
        gain = max(0.0, args.detail_gain)
        combine = unsharp_mask(combine, amount=args.sharp_amount + gain,
                               sigma=args.sharp_sigma)
        if enhancer is not None:
            combine = enhancer.enhance(combine, reuse_layout=(is_static and i > 0))
        cv2.imwrite(os.path.join(out_dir, f"{i:08d}.png"), combine)

    # 7. 拼帧 + 合音频
    os.makedirs(args.tmp_dir, exist_ok=True)
    temp_vid = os.path.join(args.tmp_dir, "temp.mp4")
    subprocess.run([args.ffmpeg, "-y", "-v", "warning", "-r", f"{fps}",
                    "-f", "image2", "-i", os.path.join(out_dir, "%08d.png"),
                    "-vcodec", "libx264", "-vf", "format=yuv420p", "-crf", "18",
                    temp_vid], check=True)
    subprocess.run([args.ffmpeg, "-y", "-v", "warning", "-i", args.audio_path, "-i", temp_vid,
                    "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-shortest",
                    args.out_mp4], check=True)
    print("RESULT", args.out_mp4)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--video_path", required=True)
    ap.add_argument("--audio_path", required=True)
    ap.add_argument("--out_mp4", required=True)
    ap.add_argument("--models_dir", default=_default_models())
    ap.add_argument("--src_dir", default=_default_src())
    ap.add_argument("--result_dir", default=None)
    ap.add_argument("--tmp_dir", default=None)
    ap.add_argument("--fps", type=int, default=24)
    ap.add_argument("--batch_size", type=int, default=4)
    ap.add_argument("--extra_margin", type=int, default=10)
    ap.add_argument("--parsing_mode", default="jaw")
    ap.add_argument("--upper_boundary_ratio", type=float, default=0.6)
    ap.add_argument("--sharp_amount", type=float,
                    default=float(os.environ.get("AIV_LIPSYNC_SHARP", "0.3")))
    ap.add_argument("--sharp_sigma", type=float, default=1.0)
    ap.add_argument("--detail_gain", type=float, default=0.0)
    # 增强器：当前内置链路只支持 none（GFPGAN 需额外权重，未随包分发）
    ap.add_argument("--enhancer", default="none")
    ap.add_argument("--enhancer_blend", type=float, default=0.35)
    ap.add_argument("--ffmpeg", default="ffmpeg")
    ap.add_argument("--use_float16", action="store_true")
    args = ap.parse_args()

    if not args.result_dir:
        args.result_dir = os.path.join(args.tmp_dir or os.environ.get("AIV_TMP_DIR", ""), "frames")
    if not args.tmp_dir:
        args.tmp_dir = os.environ.get("AIV_TMP_DIR", os.path.join(args.models_dir, "..", "tmp"))
    main(args)
