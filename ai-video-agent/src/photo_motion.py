"""传图口播：把一张照片做成「有呼吸感」的准动态源片（零模型、零成本）。
为什么要它
    `_still_video()` 产出的源片逐帧完全一致，逐帧唇形引擎贴完嘴之后，
    成片表现为「只有嘴在动、头肩一动不动」，像一张会说话的证件照。
    本脚本给照片加上极小幅度的头部俯仰 / 左右轻摆，让画面先「活」起来，
    再由唇形引擎驱动嘴部。

为什么要抠人物
    4.0 的口播观感来自「真人视频驱动」：人动、背景不动。
    如果对整帧做仿射，背景园区会跟着一起平移，看起来像整张纸片在晃 ——
    这是 owner 明确否掉的观感。所以先用包内 BiSeNet 解析把人物抠出来，
    只有人物区域参与位移，背景逐像素保持原样。

为什么不用 ffmpeg zoompan
    zoompan 只能推拉摇移，没有旋转，也没有人物分区的权重；
    每一帧都要非刚性位移，必须自己算，所以用 cv2 逐帧 warp + 人物权重融合。

动幅刻意极小（旋转 ≤0.9°、位移 ≤6px）
    唇形引擎按帧检测人脸框，动幅过大框会跳，贴回区随之抖；
    这个量级肉眼是「呼吸/轻点头」，对检测是噪声以内。

用法（由 adapters/local/avatar.py 调用，不是一个对外接口）：
    python photo_motion.py --image a.jpg --audio a.mp3 --out src.mp4
"""
from __future__ import annotations

import argparse
import math
import os
import re
import subprocess
import sys

import cv2
import numpy as np


def _duration(path: str) -> float:
    r = subprocess.run(["ffmpeg", "-hide_banner", "-i", path],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.?\d*)", r.stderr or "")
    if not m:
        return 0.0
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


def _cover(img: np.ndarray, w: int, h: int, zoom: float) -> np.ndarray:
    """等比铺满 + 居中裁切（与 ffmpeg force_original_aspect_ratio=increase 同口径）。

    zoom>1 时多放大一点留出边距，避免旋转时四角露出黑边。
    """
    h0, w0 = img.shape[:2]
    s = max(w / float(w0), h / float(h0)) * zoom
    nw, nh = max(w, int(round(w0 * s))), max(h, int(round(h0 * s)))
    r = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_LANCZOS4)
    ox, oy = (nw - w) // 2, (nh - h) // 2
    return r[oy:oy + h, ox:ox + w]


def _audio_env(path: str, fps: int, n: int) -> np.ndarray:
    """把配音转成逐帧能量包络（0~1），用来驱动源片的嘴部张合预演。"""
    import wave

    tmp = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_env_tmp.wav")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", path,
                    "-vn", "-ac", "1", "-ar", "16000", tmp], check=False)
    try:
        with wave.open(tmp) as w:
            sr = w.getframerate()
            pcm = np.frombuffer(w.readframes(w.getnframes()),
                                dtype=np.int16).astype(np.float32) / 32768.0
    except Exception:
        return np.zeros(n, np.float32)
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    hop = max(1, int(round(sr / float(fps))))
    env = np.array([np.sqrt((pcm[i:i + hop] ** 2).mean() + 1e-12)
                    for i in range(0, max(1, len(pcm) - hop), hop)], dtype=np.float32)
    if len(env) < n:
        env = np.pad(env, (0, n - len(env)))
    env = env[:n]
    ref = float(np.percentile(env, 92)) or float(env.max()) or 1.0
    env = np.clip(env / ref, 0.0, 1.0)
    # 3 帧平滑：避免包络抖动让源片嘴部一帧一跳
    return np.convolve(env, np.ones(3, np.float32) / 3.0, mode="same").astype(np.float32)


def _open_mouth(base: np.ndarray, soft: np.ndarray, cy: float, amount: float) -> np.ndarray:
    """按开口量把嘴部沿纵向拉开（源片预演，不是最终唇形）。

    MuseTalk 拿「半张嘴的静止帧」当基准时，重建出来只会抿着小幅开合；
    先让源片跟着音频真的张嘴，模型才有运动先验可跟随。
    只在嘴部椭圆内做反向采样拉伸，椭圆外 soft=0，逐像素不变。
    """
    if amount <= 0.01:
        return base
    h, w = base.shape[:2]
    ys = np.arange(h, dtype=np.float32)[:, None]
    map_y = (cy + (ys - cy) / (1.0 + amount * soft)).astype(np.float32)
    map_x = np.broadcast_to(np.arange(w, dtype=np.float32)[None, :], (h, w))
    return cv2.remap(base, np.ascontiguousarray(map_x),
                     np.ascontiguousarray(np.broadcast_to(map_y, (h, w))),
                     interpolation=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)


def _blink(base: np.ndarray, eyes, amount: float) -> np.ndarray:
    """眨眼：用上眼皮皮肤把眼盖住，再补一道眼皮褶阴影。

    唇形引擎只重绘下半脸，眼睛由源片决定；源片不眨眼，成片就是「盯着镜头不动」
    的僵硬感。纵向拉伸那套会在眼周拉出竖条纹，这里改成「皮肤贴片 + 羽化蒙版」：
    贴片只取眼上方一条窄带（不带眉毛），下缘保留睫毛线，峰值帧加一道淡褶。
    """
    if amount <= 0.01 or not eyes:
        return base
    h, w = base.shape[:2]
    row = np.arange(h, dtype=np.float32)[:, None]
    col = np.arange(w, dtype=np.float32)[None, :].astype(np.float32)
    out = base.copy()   # 必须复制：就地改 base 会让每帧的闭眼累积下来，眼睛越眨越闭死
    for (cx, cy, ew, eh) in eyes:
        rx, ry = max(4.0, ew * 0.95), max(3.0, eh * 0.90)
        nx = (col - cx) / rx
        ny = (row - cy) / ry
        soft = np.clip(1.0 - nx * nx - ny * ny, 0.0, 1.0) ** 0.8
        # 贴片只取眼上方一条窄带（不带眉毛），下缘保留睫毛线；峰值帧补一道眼皮褶。
        sx0, sx1 = int(max(0, cx - rx)), int(min(w, cx + rx))
        sy0, sy1 = int(max(0, cy - ry * 1.9)), int(min(h, cy - ry * 0.35))
        px0, px1 = int(max(0, cx - rx)), int(min(w, cx + rx))
        py0, py1 = int(max(0, cy - ry)), int(min(h, cy + ry))
        if min(sx1 - sx0, sy1 - sy0, px1 - px0, py1 - py0) <= 8:
            continue
        patch = cv2.resize(base[sy0:sy1, sx0:sx1],
                           (px1 - px0, py1 - py0), interpolation=cv2.INTER_LINEAR)
        patch = cv2.GaussianBlur(patch, (0, 0), max(0.8, ew * 0.02))
        sub_soft = soft[py0:py1, px0:px1]
        keep = np.clip((row[py0:py1] - cy) / ry, 0.0, 1.0)  # 1=下缘，睫毛线保留
        m = (sub_soft * min(amount, 1.0) * 0.92 * (1.0 - 0.72 * keep ** 2.5))[..., None]
        region = out[py0:py1, px0:px1].astype(np.float32)
        out[py0:py1, px0:px1] = (region * (1.0 - m)
                                 + patch.astype(np.float32) * m).astype(np.uint8)
        if amount > 0.7:
            # 闭到峰值时补一道眼皮褶的淡阴影：整块皮肤糊平会像「涂掉眼睛」
            lid = np.clip(1.0 - np.abs(row[py0:py1] - (cy + ry * 0.08))
                          / (ry * 0.30), 0.0, 1.0)
            shade = (lid * sub_soft * ((amount - 0.7) / 0.3) * 0.18)[..., None]
            seg = out[py0:py1, px0:px1].astype(np.float32)
            out[py0:py1, px0:px1] = (seg * (1.0 - shade)).astype(np.uint8)
    return out


def _ramp(h: int, w: int) -> np.ndarray:
    """兜底权重：垂直渐变（上部为 1、肩部衰减到 0）。

    只在人物分割不可用时使用 —— 它会让背景跟着一起动，观感「像整张纸在晃」。
    """
    y = np.arange(h, dtype=np.float32)[:, None]
    a, b = 0.60 * h, 0.90 * h
    t = np.clip((b - y) / (b - a), 0.0, 1.0)
    t = t * t * (3.0 - 2.0 * t)
    return np.repeat(t, w, axis=1)[..., None]


def _person_weight(base: np.ndarray, models_dir: str, w: int, h: int):
    """人物软边权重：人物≈1、背景≈0，边缘按画面宽度羽化。

    背景必须逐像素钉死：4.0 的观感来自「真人视频驱动」，人动、背景不动。
    之前用垂直渐变当权重，等于把整帧（连背景）一起平移，看起来像纸片晃。
    这里用包内已有的 BiSeNet 人物解析（标签 1~18）抠出人物，只让人物动。
    解析不可用/面积过小时返回 None，由调用方回落垂直权重，绝不阻断出片。
    """
    try:
        import torch

        _src = os.path.join(os.path.dirname(os.path.abspath(__file__)), "MuseTalk-main")
        if _src not in sys.path:
            sys.path.insert(0, _src)
        from musetalk.utils.face_parsing.model import BiSeNet  # noqa: E402

        # torch 2.6+ 默认 weights_only=True，79999/resnet18 是 legacy 权重，需放开
        _orig_load = torch.load

        def _load(*a, **k):
            k.setdefault("weights_only", False)
            return _orig_load(*a, **k)

        torch.load = _load
        try:
            fp_dir = os.path.join(models_dir, "face-parse-bisent")
            dev = "cuda:0" if torch.cuda.is_available() else "cpu"
            net = BiSeNet(os.path.join(fp_dir, "resnet18-5c106cde.pth"))
            net.load_state_dict(torch.load(os.path.join(fp_dir, "79999_iter.pth")))
            net = net.to(dev).eval()

            small = cv2.resize(base, (512, 512), interpolation=cv2.INTER_LINEAR)
            rgb = cv2.cvtColor(small, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
            rgb = (rgb - np.array([0.485, 0.456, 0.406], np.float32)) / \
                  np.array([0.229, 0.224, 0.225], np.float32)
            x = torch.from_numpy(rgb.transpose(2, 0, 1)[None]).to(dev)
            with torch.no_grad():
                parsing = net(x)[0].squeeze(0).argmax(0).cpu().numpy()
        finally:
            torch.load = _orig_load

        # 0 = 背景；1~18 = 皮肤/眉/眼/鼻/嘴/颈/衣服/头发/帽子
        person = np.isin(parsing, list(range(1, 19))).astype(np.uint8)
        if person.mean() < 0.05:          # 人物占比过小 = 解析失败
            return None, None, None
        # 嘴部框：整图解析时嘴只占几个像素、经常漏掉，
        # 所以按人脸框裁出来再解析一次，才能拿到稳定的嘴中心与尺寸。
        box = None
        eyes = []
        try:
            hc = cv2.CascadeClassifier(
                cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
            faces = hc.detectMultiScale(cv2.cvtColor(base, cv2.COLOR_BGR2GRAY),
                                        1.1, 5, minSize=(120, 120))
            if len(faces):
                fx, fy, fw, fh = max(faces, key=lambda r: r[2] * r[3])
                s = int(max(fw, fh) * 1.5)
                x0 = max(0, fx + fw // 2 - s // 2)
                y0 = max(0, fy + fh // 2 - s // 2)
                crop = base[y0:y0 + s, x0:x0 + s]
                if crop.size and crop.shape[0] > 32 and crop.shape[1] > 32:
                    small = cv2.resize(crop, (512, 512), interpolation=cv2.INTER_LINEAR)
                    rgb = cv2.cvtColor(small, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
                    rgb = (rgb - np.array([0.485, 0.456, 0.406], np.float32)) / \
                          np.array([0.229, 0.224, 0.225], np.float32)
                    xt = torch.from_numpy(
                        np.ascontiguousarray(rgb.transpose(2, 0, 1)[None])).to(dev)
                    with torch.no_grad():
                        p2 = net(xt)[0].squeeze(0).argmax(0).cpu().numpy()
                    mv = np.isin(p2, [11, 12, 13])
                    ys_m, xs_m = np.nonzero(mv)
                    if len(xs_m) > 6:
                        kx = s / 512.0
                        box = (x0 + (float(xs_m.min()) + float(xs_m.max())) / 2.0 * kx,
                               y0 + (float(ys_m.min()) + float(ys_m.max())) / 2.0 * kx,
                               max(10.0, float(xs_m.max() - xs_m.min()) * kx),
                               max(8.0, float(ys_m.max() - ys_m.min()) * kx))
                    # 眼睛：解析标签 4/5 各取外接框，供眨眼时纵向压眼用
                    for lab in (4, 5):
                        mv_e = p2 == lab
                        ys_e, xs_e = np.nonzero(mv_e)
                        if len(xs_e) > 12:
                            eyes.append((x0 + (float(xs_e.min()) + float(xs_e.max())) / 2.0 * kx,
                                         y0 + (float(ys_e.min()) + float(ys_e.max())) / 2.0 * kx,
                                         max(12.0, float(xs_e.max() - xs_e.min()) * kx),
                                         max(8.0, float(ys_e.max() - ys_e.min()) * kx)))
        except Exception as e:
            print(f"嘴部定位失败（不影响出片）：{type(e).__name__}: {e}")
        m = cv2.resize(person, (w, h), interpolation=cv2.INTER_LINEAR)
        m = cv2.dilate(m, np.ones((9, 9), np.uint8), iterations=1)  # 略微外扩，防撕裂
        m = cv2.GaussianBlur(m.astype(np.float32), (0, 0), max(3.0, w * 0.006))
        return np.clip(m, 0.0, 1.0)[..., None], box, eyes
    except Exception as e:
        print(f"人物分割不可用，回落垂直权重：{type(e).__name__}: {e}")
        return None, None, None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", required=True)
    ap.add_argument("--audio", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--width", type=int, default=1080)
    ap.add_argument("--height", type=int, default=1920)
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--motion", type=float, default=1.0,
                    help="动作幅度倍数；0 表示静止（等价于旧行为）")
    ap.add_argument("--blink", type=float,
                    default=float(os.environ.get("AIV_PHOTO_BLINK", "0") or 0),
                    help="眨眼强度倍数；0 表示不眨眼（默认关闭：贴片眨眼一眼假，"
                         "真眨眼交给整脸生成引擎）")
    ap.add_argument("--models_dir", default=os.environ.get("AIV_MODELS_LOCAL", "")
                    or r"D:\aiv_models\models",
                    help="人脸解析权重目录（取 face-parse-bisent），缺省则回落垂直权重")
    args = ap.parse_args()

    W, H, FPS = args.width, args.height, args.fps
    dur = _duration(args.audio) or 10.0
    n = max(2, int(round(dur * FPS)))
    amp = max(0.0, float(args.motion))

    raw = cv2.imdecode(np.fromfile(args.image, dtype=np.uint8), cv2.IMREAD_COLOR)
    if raw is None:
        print("图片不可读：" + args.image)
        return 2
    # 与原 ffmpeg 口径一致：等比铺满 + 居中裁切，不做额外放大
    base = _cover(raw, W, H, 1.0)
    weight, mbox, eyes = _person_weight(base, args.models_dir, W, H)
    if weight is None:
        weight = _ramp(H, W)
    else:
        print("人物分割就绪：背景逐像素钉死，只有人物轻微晃动")
    # 躯干锚定：头部转动时颈根以下必须逐像素不动。
    # 只抠人物还不够 —— 权重在肩胸处仍是 1，整体平移就会「人悬空着晃」。
    # 这里再乘一层按脸位置自适应的纵向斜坡：下巴以上=1，颈根以下=0，
    # 于是同一张仿射矩阵在肩上被完全抑制，观感是「原地转头」而不是「人飘」。
    if weight is not None and mbox:
        _mcx, _mcy, _mw, _mh = mbox
        y0 = _mcy + 1.5 * _mh          # 下巴下方
        y1 = max(y0 + 0.06 * H, _mcy + 3.0 * _mh)   # 颈根/肩线
        _yy = np.arange(H, dtype=np.float32)[:, None]
        _t = np.clip((y1 - _yy) / max(1.0, y1 - y0), 0.0, 1.0)
        _t = _t * _t * (3.0 - 2.0 * _t)
        weight = weight * np.repeat(_t, W, axis=1)[..., None]
        print(f"躯干锚定：头动区 y<{y0:.0f}，肩线 {y1:.0f} 以下钉死")

    # 口型预演：按配音能量把源片的嘴沿纵向拉开，让模型有运动先验可跟
    env = np.zeros(n, np.float32)
    soft = None
    mouth_cy = 0.0
    if mbox and amp > 0:
        cx, cy, mw, mh = mbox
        mouth_cy = cy
        rx, ry = mw * 0.75, mh * 1.05
        yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
        nx = (xx - cx) / max(1.0, rx)
        ny = (yy - cy) / max(1.0, ry)
        soft = np.clip(1.0 - nx * nx - ny * ny, 0.0, 1.0) ** 0.5
        env = _audio_env(args.audio, FPS, n)
        print(f"口型预演就绪：嘴中心=({cx:.0f},{cy:.0f}) 尺寸={mw:.0f}x{mh:.0f} "
              f"能量 均值={env.mean():.2f} 峰值={env.max():.2f}")
    # 转轴放在颈根（有脸框就按脸框推，没有就按画面 74% 高度）。
    # 绕颈根转 = 真实的点头/侧倾；转轴若在画面中心，整颗头会画圈乱飘。
    if mbox:
        pivot = (float(_mcx), float(_mcy + 2.6 * _mh))
    else:
        pivot = (W * 0.5, H * 0.74)

    # 眨眼调度：首眨 1.4s，之后 1.9~3.2s 一次，每次 7 帧（慢下慢起，帧率 30）。
    # 节奏按专业档成片实测（闭眼持续 5~10 帧、间隔 1~3s）对齐，太快会「抽一下」。
    bl_amount = max(0.0, float(args.blink))
    blinks: dict[int, float] = {}
    if eyes and bl_amount > 0:
        seq = (0.37, 0.61, 0.23, 0.79, 0.48, 0.66, 0.31, 0.55)
        t_b, j = 1.4, 0
        while t_b < dur - 0.25:
            f0 = int(round(t_b * FPS))
            for k, a in enumerate((0.32, 0.66, 0.88, 1.0, 0.9, 0.58, 0.22)):
                blinks[f0 + k] = a * bl_amount
            t_b += 1.9 + 1.3 * seq[j % len(seq)]
            j += 1
        print(f"眨眼就绪：{len(blinks) // 7} 次，眼区={[(round(e[0]), round(e[1])) for e in eyes]}")

    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
           "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", str(FPS),
           "-i", "-", "-i", args.audio,
           "-map", "0:v:0", "-map", "1:a:0",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "17",
           "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
           "-t", f"{dur:.3f}", "-shortest", args.out]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE,
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        for i in range(n):
            t = i / float(FPS)
            if amp <= 0:
                frame = _blink(base, eyes, blinks.get(i, 0.0))
            else:
                # 三条不同频率的慢波叠加，避免循环感。周期取 3~7 秒：
                # 口播成片普遍只有 5~20 秒，周期再长就「看不出在动」。
                # 只做绕颈根的旋转 + 极小的横向呼吸，**不做纵向平移、不做缩放**：
                # 纵向 dy 和缩放 k 会让整个上半身相对背景上下滑动，
                # 观感就是 owner 说的「人悬空乱晃」。旋转时头部自己会产生
                # 几像素的上下位移，物理上是对的，不需要再额外叠加 dy。
                ang = amp * (0.42 * math.sin(2 * math.pi * 0.17 * t)
                             + 0.16 * math.sin(2 * math.pi * 0.33 * t + 1.1))
                dx = amp * (0.9 * math.sin(2 * math.pi * 0.14 * t + 1.9))
                m = cv2.getRotationMatrix2D(pivot, ang, 1.0)
                m[0, 2] += dx
                # 先按当前帧的配音能量把嘴张开（预演），再做头部微动
                src = base
                if soft is not None:
                    src = _open_mouth(base, soft, mouth_cy, 0.55 * float(env[i]))
                if blinks:
                    src = _blink(src, eyes, blinks.get(i, 0.0))
                head = cv2.warpAffine(src, m, (W, H),
                                      flags=cv2.INTER_CUBIC,
                                      borderMode=cv2.BORDER_REPLICATE)
                frame = (head.astype(np.float32) * weight
                         + base.astype(np.float32) * (1.0 - weight)).astype(np.uint8)
            proc.stdin.write(frame.tobytes())
        proc.stdin.close()
    except BrokenPipeError:
        pass
    err = proc.stderr.read().decode("utf-8", "replace") if proc.stderr else ""
    rc = proc.wait()
    if rc != 0:
        print("ffmpeg 失败：" + err[-400:])
        return rc
    print(f"ok frames={n} dur={dur:.2f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
