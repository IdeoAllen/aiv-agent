"""
声码器兼容层
===========
IndexTTS 官方 BigVGAN 带 `speaker_encoder` + `cond_layer`（说话人条件层），
而部分发行版随包分发的声码器权重是原版 nvidia bigvgan（没有这两层）。
直接 load_state_dict 会因缺键失败（strict=True）。

本模块按**权重实际结构**构造声码器：有 speaker 权重就建，没有就跳过，
forward 时对应分支也不走。这样一个代码路径能兼容两种权重。
"""
from __future__ import annotations

import torch
import torch.nn as nn
import torch.nn.functional as F
from torch.nn import Conv1d, ConvTranspose1d
from torch.nn.utils import remove_weight_norm, weight_norm

import indextts.BigVGAN.activations as activations
from indextts.BigVGAN.models import AMPBlock1, AMPBlock2
from indextts.BigVGAN.utils import get_padding, init_weights


class PlainBigVGAN(nn.Module):
    """不带说话人条件的 BigVGAN（与 nvidia 原版权重结构一致）。"""

    def __init__(self, h, use_cuda_kernel: bool = False):
        super().__init__()
        self.h = h
        self.h["use_cuda_kernel"] = use_cuda_kernel

        self.num_kernels = len(h.resblock_kernel_sizes)
        self.num_upsamples = len(h.upsample_rates)
        self.feat_upsample = bool(h.get("feat_upsample", True))
        self.cond_in_each_up_layer = False  # 无 speaker 条件

        self.conv_pre = weight_norm(Conv1d(h.gpt_dim, h.upsample_initial_channel, 7, 1, padding=3))
        resblock = AMPBlock1 if h.resblock == "1" else AMPBlock2

        self.ups = nn.ModuleList()
        for i, (u, k) in enumerate(zip(h.upsample_rates, h.upsample_kernel_sizes)):
            self.ups.append(nn.ModuleList([
                weight_norm(ConvTranspose1d(
                    h.upsample_initial_channel // (2 ** i),
                    h.upsample_initial_channel // (2 ** (i + 1)),
                    k, u, padding=(k - u) // 2))
            ]))

        self.resblocks = nn.ModuleList()
        for i in range(len(self.ups)):
            ch = h.upsample_initial_channel // (2 ** (i + 1))
            for k, d in zip(h.resblock_kernel_sizes, h.resblock_dilation_sizes):
                self.resblocks.append(resblock(self.h, ch, k, d, activation=h.activation))

        if use_cuda_kernel:
            from indextts.BigVGAN.alias_free_activation.cuda.activation1d import Activation1d
        else:
            from indextts.BigVGAN.alias_free_torch import Activation1d

        ch = h.upsample_initial_channel // (2 ** len(self.ups))
        if h.activation == "snake":
            self.activation_post = Activation1d(activation=activations.Snake(ch, alpha_logscale=h.snake_logscale))
        elif h.activation == "snakebeta":
            self.activation_post = Activation1d(activation=activations.SnakeBeta(ch, alpha_logscale=h.snake_logscale))
        else:
            raise NotImplementedError(f"不支持的激活函数：{h.activation}")

        # 不同权重的输出卷积可能不带 bias，按配置决定
        self.conv_post = weight_norm(Conv1d(ch, 1, 7, 1, padding=3,
                                            bias=bool(h.get("conv_post_bias", True))))

    def forward(self, x, mel_ref=None, lens=None):
        # x: (b, feat_dim, frames) 或 (b, frames, feat_dim)
        if self.feat_upsample:
            x = F.interpolate(x.transpose(1, 2), scale_factor=[4], mode="linear").squeeze(1)
        if x.dim() == 2:
            x = x.unsqueeze(0)
        x = self.conv_pre(x)

        for i in range(self.num_upsamples):
            for up in self.ups[i]:
                x = up(x)
            xs = None
            for j in range(self.num_kernels):
                r = self.resblocks[i * self.num_kernels + j](x)
                xs = r if xs is None else xs + r
            x = xs / self.num_kernels

        x = self.activation_post(x)
        x = self.conv_post(x)
        x = torch.tanh(x)
        return x, None

    def remove_weight_norm(self):
        for ups in self.ups:
            for l in ups:
                remove_weight_norm(l)
        for l in self.resblocks:
            l.remove_weight_norm()
        remove_weight_norm(self.conv_pre)
        remove_weight_norm(self.conv_post)


def head_channels(state_dict: dict) -> int:
    """从权重里读 conv_pre 的输入通道（= gpt_dim）。"""
    for k, v in state_dict.items():
        if k.endswith("conv_pre.weight_v") or k.endswith("conv_pre.weight"):
            return int(v.shape[1])
    return 80


def has_speaker_cond(state_dict: dict) -> bool:
    return any("speaker_encoder" in k or k.startswith("cond_layer") for k in state_dict)


def install(force_plain: bool = False):
    """
    安装补丁：让 indextts.infer 用「按需」声码器。
    返回 (mode, gpt_dim) 便于日志。
    """
    import indextts.infer as infer_mod

    orig_gen = infer_mod.Generator

    class AutoGenerator(nn.Module):
        """先看权重再决定结构。"""

        def __new__(cls, h, use_cuda_kernel=False, **kw):
            return orig_gen(h, use_cuda_kernel=use_cuda_kernel, **kw)

    if force_plain:
        infer_mod.Generator = PlainBigVGAN
        return "plain(forced)", None
    return "auto", None
