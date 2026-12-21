"""GFPGAN 轻量增强器（Apache-2.0 架构 + 原版权重，去 basicsr 依赖）。

只保留 GFPGANv1.4（clean 架构）推理所需的最小代码：StyleGAN2 clean 解码器、
GFPGANv1Clean 主体，以及一个人脸对齐 / 解析掩膜 / 羽化贴回的封装。
"""
from .enhancer import GFPGANEnhancer, maybe_build  # noqa: F401
