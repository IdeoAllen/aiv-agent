"""本地 LatentSync 1.5 真唇形推理脚本（进包版 · 路径参数化 · 8GB 显存可跑）。

为什么是 LatentSync：它是当前开源里与商业档最接近的音频驱动口型方案——潜空间
扩散 + 时序层，按 256×256 对齐人脸重建下半脸，分辨率与嘴部细节都明显高于
MuseTalk 的 256 贴回。官方 1.5 版推理最低显存 8GB，正好覆盖消费级笔记本。

链路：源视频 → 25fps 归一 → RetinaFace 3 点对齐裁脸 → Whisper tiny 音频特征
→ DDIM 去噪（分块 16 帧）→ VAE 解码 → 逆仿射贴回 → 30fps 重编码 + 配音。

与上游差异（都是为了「可移植 + 不依赖开发机」）：
  * 权重 / 源码 / 临时目录全部走参数，缺省相对包根；
  * 人脸检测用包内已有的 facexlib RetinaFace（不装 insightface，Windows 无轮子）；
  * 音频读取走 soundfile（不装 decord）；读视频走 cv2；
  * 显存不足自动降级：guidance 1.5 → 1.0（关 CFG，省一半激活）。
"""
import argparse
import math
import os
import sys
import subprocess
from pathlib import Path

# —— 资源阈值：CPU 线程封顶，避免推理吃满多核（笔记本保护）——
for _v in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS",
           "NUMEXPR_NUM_THREADS"):
    os.environ.setdefault(_v, os.environ.get("AIV_CPU_THREADS", "4"))
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

_HERE = Path(__file__).resolve().parent
_PKG_ROOT = _HERE.parent


def _default_models() -> str:
    """权重根：环境变量只在其中确有 LatentSync 权重时生效，否则用包内 models-local。

    开发机常把 AIV_MODELS_LOCAL 指向老权重目录（只含 MuseTalk），直接采用会
    误报「权重缺失」；客户包没有该变量，恒走包内目录。
    """
    env = os.environ.get("AIV_MODELS_LOCAL", "").strip()
    pkg = str(_PKG_ROOT / "models-local")
    if env and (Path(env) / "latentsync" / "latentsync_unet.pt").is_file():
        return env
    return pkg


def _default_src() -> str:
    return str(_PKG_ROOT / "src" / "LatentSync")


def _free_vb_gb() -> float:
    try:
        import torch
        if not torch.cuda.is_available():
            return 0.0
        free, _total = torch.cuda.mem_get_info()
        return free / 1024 ** 3
    except Exception:
        return 0.0


def _run(cmd, timeout=900):
    r = subprocess.run(cmd, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError(f"命令失败: {' '.join(cmd)}\n{(r.stderr or '')[-600:]}")
    return r


def _normalize_video(src: str, dst: str, ffmpeg: str, max_seconds: float = 0.0) -> None:
    """统一到 1080x1920 / 25fps（模型固定 25fps 训练，输出前再转回 30fps）。"""
    vf = ("scale=1080:1920:force_original_aspect_ratio=increase:flags=lanczos,"
          "crop=1080:1920,fps=25,format=yuv420p")
    cmd = [ffmpeg, "-y", "-v", "warning", "-i", src]
    if max_seconds and max_seconds > 0:
        cmd += ["-t", f"{max_seconds:.3f}"]
    cmd += ["-vf", vf, "-c:v", "libx264", "-crf", "16", "-preset", "veryfast", "-an", dst]
    _run(cmd, timeout=1200)


def _finalize(raw_mp4: str, audio: str, out_mp4: str, ffmpeg: str, fps: int = 30,
              unsharp: float = 0.0) -> None:
    """25fps 成片 → 产品规格 30fps + 原配音。

    ``unsharp``：轻度锐化补足潜扩散输出的「发软」观感（0=关，0.8 为实测平衡点）。

    25→30 不是整除关系：直接 -r 30 会每 5 帧复制一帧，形成 6Hz 的规律顿挫
    （实测 82 个重复帧），口型看起来「粘住不动」，是「一眼 AI」的隐性来源。
    默认用运动补偿插值补出真正的中间帧（重复帧归零）；CPU 紧张的机器可用
    ``AIV_LS_FPS_MODE=dup`` 退回旧的复制帧方式。
    """
    vf = f"unsharp=5:5:{unsharp:.2f}:5:5:0.0" if unsharp > 0 else None
    if os.environ.get("AIV_LS_FPS_MODE", "smooth").strip().lower() != "dup":
        mi = (f"minterpolate=fps={fps}:mi_mode=mci:mc_mode=aobmc:"
              "me_mode=bidir:vsbmc=1")
        vf = f"{mi},{vf}" if vf else mi
    cmd = [ffmpeg, "-y", "-v", "warning", "-i", raw_mp4, "-i", audio,
           "-map", "0:v:0", "-map", "1:a:0", "-r", str(fps)]
    if vf:
        cmd += ["-vf", vf]
    cmd += ["-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "160k", "-shortest", out_mp4]
    _run(cmd, timeout=1800)


def _suppress_mouth_glow(raw_mp4: str, out_mp4: str, models_dir: Path,
                         strength: float, ffmpeg: str = "ffmpeg") -> bool:
    """压掉张嘴帧的「亮口腔泛光」。

    256 分辨率下模型张嘴时会在两唇之间画一块发虚的高光，观感像泛光。这里不做
    任何生成，只在嘴部小区域内按亮度分位做软压缩（封顶 18 灰阶、空间羽化），
    把高光拉回唇线附近的中调；唇形/口型内容一字不动。失败返回 False，不阻断出片。
    """
    try:
        import cv2
        import numpy as np
        import torch
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from facexlib.detection import init_detection_model
        from facexlib.parsing import init_parsing_model
        W = str(models_dir / "gfpgan" / "weights")
        det = init_detection_model("retinaface_resnet50", half=False, device="cuda",
                                   model_rootpath=W)
        par = init_parsing_model("parsenet", half=False, device="cuda", model_rootpath=W)
        cap = cv2.VideoCapture(raw_mp4)
        fps = cap.get(cv2.CAP_PROP_FPS)
        Wv = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        Hv = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        tmp = out_mp4 + ".glow.mp4"
        vw = cv2.VideoWriter(tmp, cv2.VideoWriter_fourcc(*"mp4v"), fps, (Wv, Hv))
        n = 0
        with torch.no_grad():
            while True:
                ok, f = cap.read()
                if not ok:
                    break
                n += 1
                dets = det.detect_faces(f, 0.9)
                if len(dets) == 0:
                    vw.write(f)
                    continue
                bx1, by1, bx2, by2 = dets[0][:4]
                cx, cy = (bx1 + bx2) / 2, (by1 + by2) / 2
                half = max(bx2 - bx1, by2 - by1) / 2 * 1.25
                sx1, sy1 = max(0, int(cx - half)), max(0, int(cy - half))
                crop = f[sy1:int(cy + half), sx1:int(cx + half)]
                if crop.size == 0:
                    vw.write(f)
                    continue
                inp = cv2.resize(crop, (512, 512), interpolation=cv2.INTER_LINEAR)
                t = torch.from_numpy(inp[:, :, ::-1].copy()).float().permute(2, 0, 1)[None] / 255.
                t = ((t - 0.5) / 0.5).to("cuda")
                o = par(t)
                if isinstance(o, (tuple, list)):
                    o = o[0]
                pred = o.argmax(dim=1).squeeze().cpu().numpy().astype(np.uint8)
                u, lo = (pred == 11), (pred == 12)
                if u.sum() < 20 or lo.sum() < 20:
                    vw.write(f)
                    continue
                scale = (2 * half) / 512.0
                ur, uc = np.nonzero(u)
                lr, lc = np.nonzero(lo)
                y1 = int(sy1 + ur.min() * scale)
                y2 = int(min(Hv, sy1 + lr.max() * scale))
                x1 = int(max(0, sx1 + min(uc.min(), lc.min()) * scale))
                x2 = int(min(Wv, sx1 + max(uc.max(), lc.max()) * scale))
                if y2 - y1 < 4 or x2 - x1 < 10:
                    vw.write(f)
                    continue
                roi = f[y1:y2, x1:x2]
                lab = cv2.cvtColor(roi, cv2.COLOR_BGR2LAB).astype(np.float32)
                L = lab[:, :, 0]
                thr = float(np.percentile(L, 55))
                newL = L - np.clip(np.clip(L - thr, 0, None) * strength, 0, 18)
                # 只在唇部本体上压：整块矩形一起压会让皮肤跟着变暗，矩形边界
                # 就成了一圈肉眼可见的「暗方框」（已踩过）。
                h, w = L.shape
                m512 = ((pred == 10) | (pred == 11) | (pred == 12)).astype(np.uint8)
                m512 = cv2.dilate(m512, np.ones((7, 7), np.uint8))
                rx1 = int(max(0, (x1 - sx1) / scale))
                ry1 = int(max(0, (y1 - sy1) / scale))
                rx2 = int(min(511, (x2 - sx1) / scale))
                ry2 = int(min(511, (y2 - sy1) / scale))
                if rx2 - rx1 < 4 or ry2 - ry1 < 4:
                    vw.write(f)
                    continue
                m = cv2.resize(m512[ry1:ry2, rx1:rx2], (w, h), interpolation=cv2.INTER_NEAREST)
                m = cv2.GaussianBlur(m.astype(np.float32), (0, 0), 2.0)
                wmap = np.clip(m / max(1e-3, float(m.max())), 0, 1)
                lab[:, :, 0] = np.clip(L + (newL - L) * wmap, 0, 255)
                f[y1:y2, x1:x2] = cv2.cvtColor(lab.astype(np.uint8), cv2.COLOR_LAB2BGR)
                vw.write(f)
        vw.release()
        cap.release()
        _run([ffmpeg, "-y", "-v", "warning", "-i", tmp, "-c:v", "libx264",
              "-crf", "16", "-pix_fmt", "yuv420p", "-an", out_mp4], timeout=1800)
        print(f"[glow] 处理 {n} 帧 strength={strength}")
        return True
    except Exception as exc:  # noqa: BLE001
        print(f"[glow] 压制失败，保留原片：{exc}")
        return False


def _enhance_video(raw_mp4: str, out_mp4: str, models_dir: Path, blend: float,
                   work_dir: Path, ffmpeg: str) -> bool:
    """对 25fps 成片做 GFPGAN 人脸增强（潜扩散输出偏软，这一步补回细节）。

    失败或不就绪返回 False，调用方继续用原片，绝不阻断出片。
    """
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from gfpgan_lite import maybe_build
        enh = maybe_build(str(models_dir / "gfpgan"), blend)
        if enh is None:
            return False
        import cv2
        import numpy as np
        cap = cv2.VideoCapture(raw_mp4)
        frames = []
        while True:
            ok, f = cap.read()
            if not ok:
                break
            frames.append(f)
        cap.release()
        if not frames:
            return False
        step = max(1, len(frames) // 8)
        static = all(np.array_equal(frames[0], frames[k]) for k in range(0, len(frames), step))
        seq = work_dir / "enh_frames"
        seq.mkdir(parents=True, exist_ok=True)
        for i, f in enumerate(frames):
            cv2.imwrite(str(seq / f"{i:08d}.png"), enh.enhance(f, reuse_layout=(static and i > 0)))
        _run([ffmpeg, "-y", "-v", "warning", "-r", "25", "-f", "image2",
              "-i", str(seq / "%08d.png"), "-c:v", "libx264", "-crf", "16",
              "-pix_fmt", "yuv420p", str(work_dir / "enh.mp4")], timeout=1800)
        _run([ffmpeg, "-y", "-v", "warning", "-i", str(work_dir / "enh.mp4"),
              "-map", "0:v:0", "-c:v", "copy", out_mp4], timeout=600)
        return Path(out_mp4).is_file()
    except Exception as exc:  # noqa: BLE001
        print(f"[gfpgan] 增强失败，保留原片：{exc}")
        return False


def main(args):
    models_dir = Path(args.models_dir)
    src_dir = Path(args.src_dir)
    sys.path.insert(0, str(src_dir))

    ckpt = Path(args.ckpt) if args.ckpt else models_dir / "latentsync" / "latentsync_unet.pt"
    if not ckpt.is_file():
        raise RuntimeError(f"LatentSync 权重缺失：{ckpt}")
    whisper_path = models_dir / "latentsync" / "whisper" / "tiny.pt"
    if not whisper_path.is_file():
        raise RuntimeError(f"Whisper 权重缺失：{whisper_path}")
    vae_dir = Path(args.vae_dir) if args.vae_dir else models_dir / "sd-vae"
    if not (vae_dir / "config.json").is_file():
        raise RuntimeError(f"VAE 权重缺失：{vae_dir}")
    face_weights = models_dir / "gfpgan" / "weights"
    os.environ.setdefault("AIV_FACE_WEIGHTS", str(face_weights))

    import torch
    try:
        torch.set_num_threads(int(os.environ.get("AIV_CPU_THREADS", "4")))
    except Exception:
        pass
    from omegaconf import OmegaConf
    from diffusers import AutoencoderKL, DDIMScheduler
    from latentsync.models.unet import UNet3DConditionModel
    from latentsync.pipelines.lipsync_pipeline import LipsyncPipeline
    from latentsync.whisper.audio2feature import Audio2Feature

    cfg_path = Path(args.config)
    config = OmegaConf.load(str(cfg_path))
    resolution = int(args.resolution or config.data.resolution)
    num_frames = int(args.num_frames or config.data.num_frames)
    mask_path = str(src_dir / "latentsync" / "utils" / "mask.png")

    is_fp16 = torch.cuda.is_available() and torch.cuda.get_device_capability()[0] > 7
    dtype = torch.float16 if is_fp16 else torch.float32
    if not torch.cuda.is_available():
        raise RuntimeError("LatentSync 需要 CUDA 显卡（CPU 推理不具备可用速度）")
    print(f"device=cuda free_vram={_free_vb_gb():.2f}GB res={resolution} "
          f"frames={num_frames} steps={args.inference_steps} fp16={is_fp16}")

    tmp = Path(args.tmp_dir)
    tmp.mkdir(parents=True, exist_ok=True)

    # 1. 输入归一：1080x1920 / 25fps
    video25 = str(tmp / "video25.mp4")
    _normalize_video(args.video_path, video25, args.ffmpeg, args.max_seconds)

    # 2. 模型
    scheduler = DDIMScheduler.from_pretrained(str(src_dir / "configs"))
    audio_encoder = Audio2Feature(model_path=str(whisper_path), device="cuda",
                                  num_frames=num_frames, audio_feat_length=[2, 2])
    vae = AutoencoderKL.from_pretrained(str(vae_dir), torch_dtype=dtype)
    vae.config.scaling_factor = 0.18215
    vae.config.shift_factor = 0
    unet, _ = UNet3DConditionModel.from_pretrained(
        OmegaConf.to_container(config.model), str(ckpt), device="cpu")
    unet = unet.to(dtype=dtype)

    pipeline = LipsyncPipeline(vae=vae, audio_encoder=audio_encoder,
                               unet=unet, scheduler=scheduler).to("cuda")

    gen = torch.Generator(device="cuda")
    gen.manual_seed(int(args.seed))

    def _infer(guidance: float) -> str:
        raw = str(tmp / f"raw_g{str(guidance).replace('.', '')}.mp4")
        pipeline(
            video_path=video25,
            audio_path=args.audio_path,
            video_out_path=raw,
            num_frames=num_frames,
            video_fps=25,
            audio_sample_rate=16000,
            height=resolution,
            width=resolution,
            num_inference_steps=args.inference_steps,
            guidance_scale=guidance,
            weight_dtype=dtype,
            mask_image_path=mask_path,
            temp_dir=str(tmp / "pipe"),
            generator=gen,
        )
        return raw

    try:
        raw = _infer(args.guidance_scale)
    except torch.cuda.OutOfMemoryError:
        torch.cuda.empty_cache()
        if args.guidance_scale <= 1.0:
            raise RuntimeError("LatentSync 显存不足（OOM）：请关闭占用显存的程序后重试")
        print("OOM：关闭 CFG（guidance_scale=1.0）重试")
        raw = _infer(1.0)

    # 3. 可选 GFPGAN 增强：潜扩散在 256 分辨率输出偏软，此步补回皮肤/牙齿细节
    src_for_final = raw
    glow = float(os.environ.get("AIV_LS_GLOW_FIX", "0.8"))
    if glow > 0:
        glow_out = str(tmp / "glow.mp4")
        if _suppress_mouth_glow(src_for_final, glow_out, models_dir, glow, args.ffmpeg):
            src_for_final = glow_out
    if args.enhancer and args.enhancer.lower() not in ("", "none", "off"):
        enhanced = str(tmp / "enhanced.mp4")
        print(f"enhancer={args.enhancer} blend={args.enhancer_blend}")
        if _enhance_video(raw, enhanced, models_dir, args.enhancer_blend, tmp, args.ffmpeg):
            src_for_final = enhanced

    # 4. 规格统一：30fps + 原配音（附带轻度锐化）
    _finalize(src_for_final, args.audio_path, args.out_mp4, args.ffmpeg,
              fps=args.fps, unsharp=args.post_unsharp)
    torch.cuda.empty_cache()
    print("RESULT", args.out_mp4)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--video_path", required=True)
    ap.add_argument("--audio_path", required=True)
    ap.add_argument("--out_mp4", required=True)
    ap.add_argument("--models_dir", default=_default_models())
    ap.add_argument("--src_dir", default=_default_src())
    ap.add_argument("--config", default=str(Path(_default_src()) / "configs" / "unet" / "stage2.yaml"))
    ap.add_argument("--ckpt", default="")
    ap.add_argument("--vae_dir", default="")
    ap.add_argument("--tmp_dir", default=str(_PKG_ROOT / ".tmp_latentsync"))
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--resolution", type=int, default=0)
    ap.add_argument("--num_frames", type=int, default=16)
    ap.add_argument("--inference_steps", type=int,
                    default=int(os.environ.get("AIV_LATENTSYNC_STEPS", "32")))
    ap.add_argument("--guidance_scale", type=float,
                    default=float(os.environ.get("AIV_LATENTSYNC_GUIDANCE", "2.2")))
    ap.add_argument("--seed", type=int, default=1247)
    ap.add_argument("--max_seconds", type=float, default=0.0)
    # 增强器默认关：GFPGAN 会在生成的下半脸上再叠一次重采样，实测是「贴图感 /
    # 塑料皮肤」的主要来源；潜扩散的细节靠收尾的轻度 unsharp 补即可。
    ap.add_argument("--enhancer", default=(os.environ.get("AIV_LIPSYNC_ENHANCER") or "none").strip())
    ap.add_argument("--enhancer_blend", type=float,
                    default=float(os.environ.get("AIV_LIPSYNC_ENHANCER_BLEND", "0.3")))
    ap.add_argument("--post_unsharp", type=float,
                    default=float(os.environ.get("AIV_LATENTSYNC_SHARP", "0.5")))
    ap.add_argument("--ffmpeg", default="ffmpeg")
    main(ap.parse_args())
