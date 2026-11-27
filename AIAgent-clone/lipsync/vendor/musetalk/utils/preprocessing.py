"""人脸检测 + bbox 生成（YuNet 版，替代原 mmpose/face_alignment 依赖）

原版 get_landmark_and_bbox 依赖 mmpose(dwpose) + face_alignment(s3fd)，
在 Python 3.13 上装不了 mmcv。这里用 OpenCV 自带的 FaceDetectorYN(YuNet)
拿人脸框与 5 点关键点，按原版公式换算 bbox：

    bbox = (脸左, 鼻尖y - (下巴y - 鼻尖y), 脸右, 下巴y)

即上边界取「鼻尖上方一个鼻尖-下巴距离」，覆盖额头到下巴，与官方训练分布一致。
"""
import os
import cv2
import numpy as np

coord_placeholder = (0.0, 0.0, 0.0, 0.0)

_YUNET = os.environ.get(
    "YUNET_MODEL",
    os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.dirname(os.path.abspath(__file__))))), "yunet.onnx"),
)

_det = None
_size = (0, 0)


def _detector(w, h):
    global _det, _size
    if _det is None:
        if not os.path.exists(_YUNET):
            raise RuntimeError("缺少人脸检测模型 yunet.onnx：" + _YUNET)
        _det = cv2.FaceDetectorYN.create(_YUNET, "", (w, h), 0.6, 0.3, 5000)
    if _size != (w, h):
        _det.setInputSize((int(w), int(h)))
        _size = (w, h)
    return _det


def read_imgs(img_list):
    return [cv2.imread(p) for p in img_list]


def _detect(frame):
    h, w = frame.shape[:2]
    det = _detector(w, h)
    _, faces = det.detect(frame)
    if faces is None or len(faces) == 0:
        return None
    faces = sorted(faces, key=lambda f: f[2] * f[3], reverse=True)
    return faces[0]


def face_to_bbox(face, w, h, head_shift=0, pad_lr=0.02):
    """YuNet 人脸 → MuseTalk bbox (x1,y1,x2,y2)"""
    x, y, fw, fh = [float(v) for v in face[:4]]
    nx, ny = float(face[8]), float(face[9])      # 鼻尖（第 3 个关键点）
    chin = y + fh * 0.98                          # 下巴 ≈ 框底
    half = max(chin - ny, fh * 0.18)              # 鼻尖→下巴
    top = ny - half + head_shift                  # 上边界
    left = x - fw * pad_lr
    right = x + fw * (1 + pad_lr)
    x1 = max(0, int(round(left)))
    y1 = max(0, int(round(top)))
    x2 = min(w, int(round(right)))
    y2 = min(h, int(round(chin)))
    if x2 - x1 < 20 or y2 - y1 < 20:
        return coord_placeholder
    return (x1, y1, x2, y2)


def get_landmark_and_bbox(img_list, upperbondrange=0):
    frames = read_imgs(img_list)
    return bbox_from_frames(frames, upperbondrange), frames


def bbox_from_frames(frames, upperbondrange=0):
    coords = []
    last = coord_placeholder
    for frame in frames:
        f = _detect(frame)
        if f is None:
            coords.append(last)                   # 漏检沿用上一帧，避免整帧跳过
            continue
        b = face_to_bbox(f, frame.shape[1], frame.shape[0], upperbondrange)
        if b == coord_placeholder:
            b = last
        else:
            last = b
        coords.append(b)
    if all(c == coord_placeholder for c in coords):
        raise RuntimeError("画面里没检测到人脸；口型同步需要清晰的正面人像")
    return coords
