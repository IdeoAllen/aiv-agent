"""ProgressEvent 广播 · WS 单通道（线性 stage 语义）。

设计成可注入 emitter：调度器只依赖 emit(event) 回调，
单测里换成一个收集列表即可，不需要真的起 WebSocket。
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Set

STATES = ("not_started", "waiting_input", "queued", "generating", "succeeded",
          "failed", "cancelled", "blocked_config", "cached")


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def progress_event(*, job_id: str, stage: str, state: str,
                   percent: Optional[float] = None, elapsed_ms: int = 0,
                   message: str = "", cancelable: bool = True,
                   cache_hit: bool = False, provider: Optional[str] = None,
                   profile: Optional[str] = None) -> Dict[str, Any]:
    """线性六态事件：{job_id, stage, state, ...}。"""
    return {
        "type": "ProgressEvent",
        "job_id": job_id, "stage": stage, "state": state,
        "percent": percent, "elapsed_ms": elapsed_ms,
        "message": message, "cancelable": cancelable,
        "cache_hit": cache_hit, "provider": provider, "profile": profile,
        "ts": now(),
    }


class EventBus:
    """管理 WebSocket 订阅者；线程安全地 broadcast（调度器在 worker 线程里跑）。"""

    def __init__(self):
        self._subscribers: Set[asyncio.Queue] = set()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._history: List[Dict[str, Any]] = []
        self._max_history = 500

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=1000)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._subscribers.discard(q)

    def emit(self, event: Dict[str, Any]) -> None:
        """线程安全广播。调度器（同步线程）调用本方法。"""
        self._history.append(event)
        if len(self._history) > self._max_history:
            self._history = self._history[-self._max_history:]
        if not self._subscribers or not self._loop:
            return
        for q in list(self._subscribers):
            try:
                self._loop.call_soon_threadsafe(q.put_nowait, event)
            except Exception:
                self._subscribers.discard(q)

    def history(self, job_id: Optional[str] = None) -> List[Dict[str, Any]]:
        if job_id:
            return [e for e in self._history if e.get("job_id") == job_id]
        return list(self._history)


# 全局单例；routers 与 scheduler 共用
bus = EventBus()


def make_emitter(extra: Optional[Callable[[Dict[str, Any]], None]] = None) -> Callable:
    """返回供 scheduler 使用的 emit 回调。"""
    def _emit(event: Dict[str, Any]) -> None:
        bus.emit(event)
        if extra:
            extra(event)
    return _emit
