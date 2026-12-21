"""GFPGAN v1.4 人脸增强器（对齐裁剪 → 生成式修复 → 解析掩膜羽化贴回）。

为什么存在：MuseTalk 把嘴部按 256×256 重建后贴回，整脸贴回区会明显比原片
发软；单靠锐化只能提边缘对比，无法恢复皮肤/睫毛/牙齿细节。GFPGAN 在
512×512 对齐人脸空间做生成式修复，再按面部解析掩膜羽化贴回，能把贴回区
拉回接近原片的观感。

时序稳定性：解码器噪声固定（randomize_noise=False）+ 静态形象缓存关键点，
保证同一张脸逐帧输出一致，不引入 GAN 抖屏。
"""
from __future__ import annotations

import copy
from pathlib import Path
from typing import List, Optional

import cv2
import numpy as np
import torch
from torchvision.transforms.functional import normalize

from .gfpganv1_clean_arch import GFPGANv1Clean


def _img2tensor(img: np.ndarray, bgr2rgb: bool = False, float32: bool = False) -> torch.Tensor:
    if img.ndim == 3:
        if bgr2rgb:
            img = img[:, :, ::-1]
        out = torch.from_numpy(np.ascontiguousarray(img.transpose(2, 0, 1)))
    else:
        out = torch.from_numpy(np.ascontiguousarray(img))
    if float32:
        out = out.float()
    return out


def _tensor2img(tensor: torch.Tensor, rgb2bgr: bool = True, min_max=(-1, 1)) -> np.ndarray:
    out = tensor.detach().squeeze().float().cpu().numpy()
    if out.ndim == 3:
        out = np.transpose(out, (1, 2, 0))
        if rgb2bgr:
            out = out[:, :, ::-1]
    if min_max is not None:
        out = (out - min_max[0]) / (min_max[1] - min_max[0]) * 255.0
    return np.clip(out, 0, 255).round().astype(np.uint8)


class GFPGANEnhancer:
    """一次加载、逐帧复用；显存占用约 1.2GB（512 单脸）。"""

    def __init__(self, weights_dir: str, device: Optional[str] = None,
                 strength: float = 0.5, face_size: int = 512,
                 only_center_face: bool = True) -> None:
        self.weights_dir = Path(weights_dir)
        self.strength = float(np.clip(strength, 0.0, 1.0))
        self.face_size = int(face_size)
        self.only_center_face = bool(only_center_face)
        self.device = torch.device(device or ("cuda" if torch.cuda.is_available() else "cpu"))
        self._lm5: Optional[List[np.ndarray]] = None
        self._layout: List[dict] = []
        self._load()

    # ---------------- 加载 ----------------
    def _load(self) -> None:
        from facexlib.utils.face_restoration_helper import FaceRestoreHelper

        ckpt = self.weights_dir / "GFPGANv1.4.pth"
        if not ckpt.is_file():
            raise FileNotFoundError(f"缺少 GFPGAN 权重：{ckpt}")
        model = GFPGANv1Clean(
            out_size=self.face_size,
            num_style_feat=512,
            channel_multiplier=2,
            decoder_load_path=None,
            fix_decoder=False,
            num_mlp=8,
            input_is_latent=True,
            different_w=True,
            narrow=1,
            sft_half=True)
        net = torch.load(str(ckpt), map_location="cpu", weights_only=False)
        state = net.get("params_ema") or net.get("params") or net
        model.load_state_dict(state, strict=True)
        model.eval()
        self.model = model.to(self.device)
        if self.device.type == "cuda":
            try:
                self.model = self.model.half()
                self.dtype = torch.float16
            except Exception:
                self.dtype = torch.float32
        else:
            self.dtype = torch.float32

        self.face_helper = FaceRestoreHelper(
            upscale_factor=1,
            face_size=self.face_size,
            crop_ratio=(1, 1),
            det_model='retinaface_resnet50',
            save_ext='png',
            use_parse=True,
            device=self.device,
            model_rootpath=str(self.weights_dir / "weights"))

    # ---------------- 推理 ----------------
    @torch.no_grad()
    def _restore_crops(self) -> None:
        for crop in self.face_helper.cropped_faces:
            t = _img2tensor(crop / 255.0, bgr2rgb=True, float32=True)
            normalize(t, (0.5, 0.5, 0.5), (0.5, 0.5, 0.5), inplace=True)
            t = t.unsqueeze(0).to(self.device).to(self.dtype)
            out = self.model(t, return_rgb=False, randomize_noise=False)[0]
            face = _tensor2img(out.squeeze(0), rgb2bgr=True, min_max=(-1, 1))
            self.face_helper.add_restored_face(face)

    def _soft_mask(self, restored_face: np.ndarray) -> np.ndarray:
        """按面部解析结果生成软掩膜（与 facexlib 粘贴逻辑等价，坐标在对齐人脸空间）。"""
        face_input = cv2.resize(restored_face, (512, 512), interpolation=cv2.INTER_LINEAR)
        t = _img2tensor(face_input.astype("float32") / 255.0, bgr2rgb=True, float32=True)
        normalize(t, (0.5, 0.5, 0.5), (0.5, 0.5, 0.5), inplace=True)
        t = torch.unsqueeze(t, 0).to(self.device)
        with torch.no_grad():
            out = self.face_helper.face_parse(t)[0]
        out = out.argmax(dim=1).squeeze().cpu().numpy()
        mask = np.zeros(out.shape)
        colormap = [0, 255, 255, 255, 255, 255, 255, 255, 255, 255, 255, 255, 255, 255, 0, 255, 0, 0, 0]
        for idx, color in enumerate(colormap):
            mask[out == idx] = color
        mask = cv2.GaussianBlur(mask, (101, 101), 11)
        mask = cv2.GaussianBlur(mask, (101, 101), 11)
        thres = 10
        mask[:thres, :] = 0
        mask[-thres:, :] = 0
        mask[:, :thres] = 0
        mask[:, -thres:] = 0
        mask = mask / 255.0
        return cv2.resize(mask, restored_face.shape[:2])

    def _build_layout(self, h: int, w: int) -> None:
        """首帧生成「贴回布局」：逆仿射矩阵 + 帧空间软掩膜，逐帧复用。

        静态形象（口播默认）整段人脸位置不变，逐帧重算解析掩膜与逆变换纯属浪费；
        缓存后单帧耗时从 ~260ms 降到 ~90ms，且掩膜恒定不会随帧抖动。
        """
        self._layout = []
        helper = self.face_helper
        for i, inv_affine in enumerate(helper.inverse_affine_matrices):
            aff = np.array(inv_affine, dtype=np.float64, copy=True)
            if helper.upscale_factor > 1:
                aff[:, 2] += 0.5 * helper.upscale_factor
            mask = self._soft_mask(helper.restored_faces[i])
            mask = cv2.warpAffine(mask, aff, (w, h), flags=3)
            self._layout.append({"affine": aff, "mask": mask[:, :, None].astype(np.float32)})

    def _paste_cached(self, img_bgr: np.ndarray) -> np.ndarray:
        """用缓存布局把增强后的人脸贴回帧（避免整帧 LANCZOS 缩放与重复解析）。"""
        h, w = img_bgr.shape[:2]
        if not self._layout:
            return img_bgr
        out = img_bgr.astype(np.float32)
        for layout, face in zip(self._layout, self.face_helper.restored_faces):
            inv_restored = cv2.warpAffine(face, layout["affine"], (w, h)).astype(np.float32)
            m = layout["mask"]
            out = m * inv_restored + (1.0 - m) * out
        return np.clip(out, 0, 255).astype(np.uint8)

    def enhance(self, img_bgr: np.ndarray, reuse_layout: bool = False) -> np.ndarray:
        """增强单帧；``reuse_layout`` 用于静态形象（关键点/掩膜复用首帧，不再重复检测）。"""
        helper = self.face_helper
        helper.clean_all()
        helper.read_image(img_bgr)
        if not (reuse_layout and self._lm5):
            helper.get_face_landmarks_5(only_center_face=self.only_center_face,
                                        eye_dist_threshold=5)
            if not helper.all_landmarks_5:
                return img_bgr
            self._lm5 = copy.deepcopy(helper.all_landmarks_5)
        else:
            helper.all_landmarks_5 = copy.deepcopy(self._lm5)
        helper.align_warp_face()
        if not helper.cropped_faces:
            return img_bgr
        self._restore_crops()
        helper.get_inverse_affine(None)

        h, w = img_bgr.shape[:2]
        if reuse_layout and self._layout:
            restored = self._paste_cached(img_bgr)
        else:
            self._build_layout(h, w)
            restored = self._paste_cached(img_bgr)
        if restored.shape != img_bgr.shape:
            return img_bgr
        s = self.strength
        if s >= 0.999:
            return restored
        if s <= 0.001:
            return img_bgr
        return cv2.addWeighted(img_bgr, 1.0 - s, restored, s, 0.0)


def maybe_build(weights_dir: str, strength: float, device: Optional[str] = None) -> Optional[GFPGANEnhancer]:
    """权重不在位或依赖缺失时返回 None（调用方按 none 处理，绝不阻断出片）。"""
    try:
        d = Path(weights_dir)
        if not (d / "GFPGANv1.4.pth").is_file():
            return None
        return GFPGANEnhancer(str(d), device=device, strength=strength)
    except Exception as exc:  # noqa: BLE001
        print(f"[gfpgan] 增强器不可用，按 none 处理：{exc}")
        return None
