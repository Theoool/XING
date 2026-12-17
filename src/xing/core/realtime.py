"""基于 Redis Pub/Sub 的实时失效通知。

SSE 连接不再按秒轮询数据库：写入事务提交后发布一条资源失效消息，订阅端收到
消息才用短会话重算一次快照。Redis 断线时订阅循环会重连并主动重算；另有低频
兜底重算，防止发布失败造成永久脏视图。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import AsyncGenerator, Iterable
from typing import Any
from uuid import UUID

import structlog
from redis.exceptions import RedisError

from xing.cache.redis import get_redis, get_redis_subscriber
from xing.core.config import settings

log = structlog.get_logger(__name__)

_CHANNEL_PREFIX = "xing:realtime:workspace:"


def workspace_channel(workspace_id: UUID | str) -> str:
    return f"{_CHANNEL_PREFIX}{workspace_id}"


def _strings(values: Iterable[Any]) -> list[str]:
    return sorted({str(value) for value in values if value not in (None, "")})


async def notify(
    workspace_id: UUID | str,
    *,
    workflow_refs: Iterable[Any] = (),
    work_ids: Iterable[Any] = (),
) -> None:
    """发布资源失效通知。通知失败只记日志，不能回滚已经提交的业务写入。"""
    refs = _strings(workflow_refs)
    works = _strings(work_ids)
    if not refs and not works:
        return
    payload = json.dumps(
        {"workflow_refs": refs, "work_ids": works},
        ensure_ascii=False,
        separators=(",", ":"),
    )
    try:
        await get_redis().publish(workspace_channel(workspace_id), payload)
    except Exception as exc:  # noqa: BLE001 - Redis 是加速器，不是写入真相
        log.warning(
            "realtime.publish_failed",
            workspace_id=str(workspace_id),
            error=str(exc)[:200],
        )


async def notify_refs(workspace_id: UUID | str, refs: Iterable[str]) -> None:
    normalized = [str(ref) for ref in refs if ref]
    work_ids = [ref[5:] for ref in normalized if ref.startswith("work_")]
    await notify(workspace_id, workflow_refs=normalized, work_ids=work_ids)


async def notify_run_changed(
    workspace_id: UUID | str,
    run_id: UUID | str,
    *,
    topic_id: UUID | str | None = None,
) -> None:
    refs = [f"work_{run_id}"]
    if topic_id is not None:
        refs.append(f"topic_{topic_id}")
    await notify(workspace_id, workflow_refs=refs, work_ids=[run_id])


async def notify_task_changed(task: Any) -> None:
    """把 worker 任务状态变化映射回聚合它的工作流/作品引用。"""
    workspace_id = getattr(task, "workspace_id", None)
    if workspace_id is None:
        return
    refs: set[str] = set()
    work_ids: set[str] = set()
    task_id = getattr(task, "id", None)
    if getattr(task, "task_type", None) == "expand_topics" and task_id is not None:
        refs.add(f"seed_{task_id}")
    data = getattr(task, "input", None)
    if isinstance(data, dict):
        seed_task_id = data.get("seed_task_id")
        if seed_task_id:
            refs.add(f"seed_{seed_task_id}")
        run_id = data.get("editorial_run_id")
        if run_id:
            refs.add(f"work_{run_id}")
            work_ids.add(str(run_id))
        topic_id = data.get("topic_id")
        if topic_id:
            refs.add(f"topic_{topic_id}")
    await notify(workspace_id, workflow_refs=refs, work_ids=work_ids)


def _decode(raw: Any) -> tuple[set[str], set[str]] | None:
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", "ignore")
    if not isinstance(raw, str):
        return None
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    refs = data.get("workflow_refs")
    works = data.get("work_ids")
    return (
        {str(item) for item in refs} if isinstance(refs, list) else set(),
        {str(item) for item in works} if isinstance(works, list) else set(),
    )


def _matches(
    raw: Any,
    *,
    workflow_ref: str | None,
    work_id: str | None,
) -> bool:
    if not workflow_ref and not work_id:
        return True
    decoded = _decode(raw)
    if decoded is None:
        return False
    refs, works = decoded
    if workflow_ref and workflow_ref in refs:
        return True
    return bool(work_id and (work_id in works or f"work_{work_id}" in refs))


async def watch(
    workspace_id: UUID | str,
    *,
    workflow_ref: str | None = None,
    work_id: str | None = None,
    max_seconds: float = 1800.0,
) -> AsyncGenerator[str, None]:
    """监听资源失效信号，产出 ``resync`` / ``changed`` / ``heartbeat``。

    不在这里访问数据库。调用方收到 ``resync`` 或 ``changed`` 才开短会话重算
    快照，收到 ``heartbeat`` 只发 SSE 保活帧。
    """
    channel = workspace_channel(workspace_id)
    loop = asyncio.get_running_loop()
    deadline = loop.time() + max(0.1, max_seconds)
    heartbeat = max(1.0, settings.realtime_heartbeat_seconds)
    resync_every = max(heartbeat, settings.realtime_resync_seconds)
    subscriber = get_redis_subscriber()
    pubsub = subscriber.pubsub(ignore_subscribe_messages=True)
    try:
        while loop.time() < deadline:
            try:
                await pubsub.subscribe(channel)
                # 订阅建立后再让调用方做首次快照，避免「查完快照、还没订阅」的空窗。
                yield "resync"
                last_resync = loop.time()
                while loop.time() < deadline:
                    wait = min(heartbeat, max(0.01, deadline - loop.time()))
                    message = await pubsub.get_message(timeout=wait)
                    changed = False
                    if message and message.get("type") == "message":
                        changed = _matches(
                            message.get("data"),
                            workflow_ref=workflow_ref,
                            work_id=work_id,
                        )
                        # 一批任务连续完成时，把已排队的通知一次吸收，只重算一次快照。
                        for _ in range(64):
                            extra = await pubsub.get_message(timeout=0)
                            if not extra:
                                break
                            if extra.get("type") == "message" and _matches(
                                extra.get("data"),
                                workflow_ref=workflow_ref,
                                work_id=work_id,
                            ):
                                changed = True
                    if changed:
                        last_resync = loop.time()
                        yield "changed"
                        continue
                    now = loop.time()
                    if now - last_resync >= resync_every:
                        last_resync = now
                        yield "resync"
                    else:
                        yield "heartbeat"
            except asyncio.CancelledError:
                raise
            except (RedisError, OSError, ConnectionError) as exc:
                log.warning(
                    "realtime.subscribe_failed",
                    workspace_id=str(workspace_id),
                    error=str(exc)[:200],
                )
                with contextlib.suppress(Exception):
                    await pubsub.aclose()
                pubsub = subscriber.pubsub(ignore_subscribe_messages=True)
                if loop.time() < deadline:
                    await asyncio.sleep(min(1.0, max(0.0, deadline - loop.time())))
    finally:
        with contextlib.suppress(Exception):
            await pubsub.aclose()


__all__ = [
    "notify",
    "notify_refs",
    "notify_run_changed",
    "notify_task_changed",
    "watch",
    "workspace_channel",
]
