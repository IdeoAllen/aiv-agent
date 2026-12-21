"""本地重推理并发互斥锁（防多开把本机 GPU / CPU / 内存跑死）。

本地唇形 / 克隆 TTS 都在独立 venv 子进程里跑 torch；同一后端进程内同一时刻
只允许一条本地重推理。第二条请求**非阻塞**快速拒绝（回落云端 / 稍后重试），
不排队、不叠加显存，避免 8GB 便携机被并发任务占满崩溃。

说明：进程内锁只在同一后端进程内互斥；跨进程并发由各子进程自身的显存预算
（脚本内按空闲显存降 batch）兜底。
"""
from __future__ import annotations

import threading
from contextlib import contextmanager
from typing import Iterator

_lock = threading.Semaphore(1)


class LocalBusyError(RuntimeError):
    """本地推理已被占用，请勿并发触发。"""


@contextmanager
def local_inference_lock(what: str = "本地推理") -> Iterator[None]:
    """持有本地重推理锁；拿不到立即抛 LocalBusyError，不排队等待。"""
    if not _lock.acquire(blocking=False):
        raise LocalBusyError(
            f"{what} 正在运行，本机资源占用中，请稍后再试或改用云端通道。")
    try:
        yield
    finally:
        _lock.release()
