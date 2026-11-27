# -*- coding: utf-8 -*-
"""MuseTalk 口型同步（本地版）

用法：
  python run.py --video 底片.mp4 --audio 音频.mp3 --out 输出.mp4 [--fps 25]
                [--batch 4] [--shift 0] [--max-sec 0]

设计要点：
- 底片通常只有几秒，音频可能几分钟：底片帧序列按音频总帧数**循环播放**，
  逐帧推理并贴回，内存只驻留一轮底片帧。
- 进度以 JSON 行打印到 stdout（{"p":45,"stage":"推理 270/5400"}），后端解析。
- 结果自动对齐音频时长，音轨直接复用音频文件。
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
VENDOR = os.path.join(HERE, "vendor")
sys.path.insert(0, VENDOR)
os.environ.setdefault("YUNET_MODEL", os.path.join(HERE, "yunet.onnx"))

DEFAULT_ROOT = r"D:/Comfy-Desktop/ComfyUI-Installs/ChengGe-ComfyUI/models/diffusers/TMElyralab/MuseTalk"
os.environ.setdefault("MUSETALK_ROOT", DEFAULT_ROOT)

import cv2
import numpy as np
import torch
from PIL import Image

from musetalk.utils.utils import load_all_model, get_video_fps, get_file_type
from musetalk.utils.preprocessing import bbox_from_frames, coord_placeholder, read_imgs
from musetalk.utils.blending import get_crop_box, face_seg

FFMPEG = os.environ.get("FFMPEG", "ffmpeg")

_MASK_CACHE = {}


def compose(ori, face, bbox, key, expand=1.2, upper_ratio=0.5):
    """贴回合成：遮罩按底片帧缓存（底片循环时同一帧复用），比逐帧重算快一个量级"""
    x, y, x1, y1 = bbox
    crop_box, _ = get_crop_box(bbox, expand)
    m = _MASK_CACHE.get(key)
    if m is None:
        body = Image.fromarray(ori[:, :, ::-1])
        face_large = body.crop(crop_box)
        ori_shape = face_large.size
        seg = face_seg(face_large)
        if seg is None:
            return ori
        seg = seg.resize(ori_shape)
        small = seg.crop((x - crop_box[0], y - crop_box[1],
                          x1 - crop_box[0], y1 - crop_box[1]))
        full = Image.new("L", ori_shape, 0)
        full.paste(small, (x - crop_box[0], y - crop_box[1],
                           x1 - crop_box[0], y1 - crop_box[1]))
        w, h = full.size
        tb = int(h * upper_ratio)
        cut = Image.new("L", ori_shape, 0)
        cut.paste(full.crop((0, tb, w, h)), (0, tb))
        k = int(0.1 * ori_shape[0] // 2 * 2) + 1
        m = Image.fromarray(cv2.GaussianBlur(np.array(cut), (k, k), 0))
        _MASK_CACHE[key] = m
    body = Image.fromarray(ori[:, :, ::-1])
    face_large = body.crop(crop_box)
    face_large.paste(Image.fromarray(face[:, :, ::-1]),
                     (x - crop_box[0], y - crop_box[1], x1 - crop_box[0], y1 - crop_box[1]))
    body.paste(face_large, crop_box[:2], m)
    return np.array(body)[:, :, ::-1]


def emit(p, stage):
    print(json.dumps({"p": int(p), "stage": stage}, ensure_ascii=False), flush=True)


def probe_duration(path):
    try:
        out = subprocess.run([FFMPEG.replace("ffmpeg", "ffprobe"), "-v", "error",
                              "-show_entries", "format=duration", "-of",
                              "default=nw=1:nk=1", path],
                             capture_output=True, text=True, timeout=30)
        return float((out.stdout or "0").strip() or 0)
    except Exception:
        return 0.0


def extract_frames(video, out_dir, fps):
    os.makedirs(out_dir, exist_ok=True)
    subprocess.run([FFMPEG, "-y", "-v", "error", "-i", video,
                    "-vf", f"fps={fps}", "-start_number", "0",
                    os.path.join(out_dir, "%08d.png")], check=True, timeout=1800)
    return sorted(os.path.join(out_dir, f) for f in os.listdir(out_dir) if f.endswith(".png"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--video", required=True)
    ap.add_argument("--audio", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--fps", type=float, default=25)
    ap.add_argument("--batch", type=int, default=4)
    ap.add_argument("--shift", type=int, default=0, help="bbox 上边界微调像素")
    ap.add_argument("--version", default="v15")
    ap.add_argument("--size", default="", help="输出尺寸 720x1280；空则保持底片原尺寸")
    ap.add_argument("--max-sec", type=float, default=0, help="只处理前 N 秒（调试用）")
    args = ap.parse_args()

    t0 = time.time()
    # 中间帧体积大（720x1280 PNG 约 0.7MB/帧），默认放 D 盘，避免撑爆系统盘
    tmp_root = os.environ.get("LIPSYNC_TMP", r"D:/tmp/musetalk")
    os.makedirs(tmp_root, exist_ok=True)
    work = tempfile.mkdtemp(prefix="mt_", dir=tmp_root)
    try:
        emit(2, "读取底片")
        fps = args.fps or get_video_fps(args.video) or 25
        adur = probe_duration(args.audio)
        if args.max_sec:
            adur = min(adur, args.max_sec)
        total = max(1, int(round(adur * fps)))

        emit(6, f"抽帧 {fps:.0f}fps")
        frame_files = extract_frames(args.video, os.path.join(work, "src"), fps)
        if not frame_files:
            raise RuntimeError("底片抽帧失败")
        frames = read_imgs(frame_files)
        emit(12, f"底片 {len(frames)} 帧")

        emit(15, "人脸检测")
        coords = bbox_from_frames(frames, args.shift)
        valid = [(c, f) for c, f in zip(coords, frames) if c != coord_placeholder]
        if not valid:
            raise RuntimeError("未能定位人脸")
        coords = [c for c, _ in valid]
        frames = [f for _, f in valid]
        n_cycle = len(frames)

        emit(20, "加载模型")
        audio_processor, vae, unet, pe = load_all_model(version=args.version)
        half = args.version == "v15"
        dtype = torch.float16 if half else torch.float32
        timesteps = torch.tensor([0], device=unet.device).to(dtype)

        emit(26, "音频特征")
        feat = audio_processor.audio2feat(args.audio)
        chunks = audio_processor.feature2chunks(feature_array=feat, fps=fps)
        total = min(total, len(chunks))

        emit(32, f"编码底片 latent（{n_cycle} 帧）")
        latents = []
        for i, (bbox, frame) in enumerate(zip(coords, frames)):
            x1, y1, x2, y2 = bbox
            crop = cv2.resize(frame[y1:y2, x1:x2], (256, 256),
                              interpolation=cv2.INTER_LANCZOS4)
            latents.append(vae.get_latents_for_unet(crop))
            if i % 20 == 0:
                emit(32 + int(8 * i / n_cycle), f"编码底片 latent {i}/{n_cycle}")

        out_dir = os.path.join(work, "out")
        os.makedirs(out_dir, exist_ok=True)
        emit(40, f"推理 {total} 帧")

        B = max(1, args.batch)
        for s in range(0, total, B):
            e = min(total, s + B)
            idxs = [i % n_cycle for i in range(s, e)]
            latent_batch = torch.cat([latents[i] for i in idxs], dim=0).to(unet.device, dtype)
            audio_feature = torch.stack([torch.FloatTensor(chunks[i]) for i in range(s, e)]).to(unet.device, dtype)
            audio_feature = pe(audio_feature).to(dtype)
            with torch.no_grad():
                pred = unet.model(latent_batch, timesteps,
                                  encoder_hidden_states=audio_feature).sample
                recon = vae.decode_latents(pred)
            for k, res in enumerate(recon):
                i = s + k
                bbox = coords[idxs[k]]
                ori = frames[idxs[k]]
                x1, y1, x2, y2 = bbox
                try:
                    res = cv2.resize(res.astype(np.uint8), (x2 - x1, y2 - y1))
                except Exception:
                    res = cv2.resize(res.astype(np.uint8), (1, 1))
                combine = compose(ori, res, bbox, idxs[k])
                cv2.imwrite(os.path.join(out_dir, f"{i:08d}.png"), combine,
                            [cv2.IMWRITE_PNG_COMPRESSION, 1])
            done = e / total
            emit(40 + int(55 * done), f"推理 {e}/{total}")

        emit(96, "编码成片")
        tmp_video = os.path.join(work, "video.mp4")
        vf = []
        if args.size and "x" in args.size:
            w, h = [int(x) for x in args.size.lower().split("x")[:2]]
            vf = ["-vf", f"scale={w}:{h}:flags=lanczos"]
        subprocess.run([FFMPEG, "-y", "-v", "error", "-framerate", str(fps),
                        "-i", os.path.join(out_dir, "%08d.png"),
                        *vf,
                        "-c:v", "libx264", "-preset", "veryfast", "-crf", "19",
                        "-pix_fmt", "yuv420p", tmp_video], check=True, timeout=3600)
        os.makedirs(os.path.dirname(os.path.abspath(args.out)) or ".", exist_ok=True)
        subprocess.run([FFMPEG, "-y", "-v", "error", "-i", tmp_video, "-i", args.audio,
                        "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy",
                        "-c:a", "aac", "-b:a", "192k", "-shortest", args.out],
                       check=True, timeout=1800)
        emit(100, f"完成 {time.time() - t0:.1f}s")
        print(json.dumps({"ok": True, "out": args.out, "frames": total,
                          "elapsed": round(time.time() - t0, 1)}, ensure_ascii=False), flush=True)
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        import traceback
        traceback.print_exc()
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False), flush=True)
        sys.exit(1)
