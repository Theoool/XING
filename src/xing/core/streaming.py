"""把后台协程产出的事件桥接成 async generator（SSE 流式接口用）。

ask 与 conversation 两条流式链路结构相同：一个后台 task 逐步 emit 事件，
外层 async generator 逐条 yield 给 SSE 端点。这段脚手架只留这一份。
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncGenerator, Awaitable, Callable
from typing import Any

#: 流式事件的发射器：每 emit 一条，生成器就 yield 一条。
Emit = Callable[[dict[str, Any]], Awaitable[None]]


async def stream_worker_events(
    work: Callable[[Emit], Awaitable[None]],
) -> AsyncGenerator[dict[str, Any], None]:
    """在独立 task 里跑 ``work(emit)``，把 emit 的事件按顺序 yield 给调用方。

    - ``work`` 抛普通 ``Exception`` → 先 yield 一条
      ``{"type": "error", "message": ...}`` 再收尾；``CancelledError`` 等
      ``BaseException`` 继续上抛；
    - 消费方提前关闭生成器（如客户端断开）→ 取消 worker 并等它退出。
    """
    queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()

    async def emit(event: dict[str, Any]) -> None:
        await queue.put(event)

    async def runner() -> None:
        try:
            await work(emit)
        except BaseException as exc:
            if isinstance(exc, Exception):
                await emit({"type": "error", "message": str(exc)[:500]})
            else:
                raise
        finally:
            await queue.put(None)

    worker = asyncio.create_task(runner())
    try:
        while True:
            event = await queue.get()
            if event is None:
                break
            yield event
    finally:
        if not worker.done():
            worker.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await worker
