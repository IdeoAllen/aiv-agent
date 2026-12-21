"""GFPGAN 轻量兼容层：替代 basicsr 的注册表与初始化工具。

上游 gfpgan 的 clean 版架构只用到 basicsr 的两个符号（ARCH_REGISTRY、
default_init_weights），却因 basicsr 顶层依赖 torchvision 旧接口 + 运行时
编译 CUDA 扩展，在 Windows / 新版 torch 上装不上、装上也会 import 失败。
这里用等价的最简实现替代，权重加载后这些初始化调用不影响结果。
"""
from __future__ import annotations

from torch import nn
from torch.nn import init


class _Registry:
    """极简模块注册表（与 basicsr 装饰器用法兼容，仅供构造器标记）。"""

    def __init__(self) -> None:
        self._store = {}

    def register(self, obj=None):
        def _wrap(cls):
            self._store[cls.__name__] = cls
            return cls

        if obj is None:
            return _wrap
        return _wrap(obj)

    def get(self, name: str):
        return self._store[name]


ARCH_REGISTRY = _Registry()


def default_init_weights(module_list, scale=1, bias_fill=0, **kwargs):
    """basicsr.archs.arch_util.default_init_weights 的等价实现。"""
    if not isinstance(module_list, list):
        module_list = [module_list]
    for module in module_list:
        for m in module.modules():
            if isinstance(m, nn.Conv2d):
                init.kaiming_normal_(m.weight, **kwargs)
                m.weight.data *= scale
                if m.bias is not None:
                    m.bias.data.fill_(bias_fill)
            elif isinstance(m, nn.Linear):
                init.kaiming_normal_(m.weight, **kwargs)
                m.weight.data *= scale
                if m.bias is not None:
                    m.bias.data.fill_(bias_fill)
            elif isinstance(m, nn.BatchNorm2d):
                init.ones_(m.weight)
                if m.bias is not None:
                    init.zeros_(m.bias)
