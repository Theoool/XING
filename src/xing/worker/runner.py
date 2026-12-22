"""单个任务的执行：handler + 心跳 + 状态落库。

四条不变量：

1. **只有持有效租约代次的 worker 能改状态**。收尾一律走 :func:`queue.finalize`，
   它把 ``lease_generation`` 写进 WHERE；0 行影响意味着「结果作废」，
   不是错误。
2. **失败按原因处置，不是二分**。确定性失败 → ``FAILED``；限流 / 5xx 这类
   环境问题 → ``RETRYING`` 但**不消耗重试额度**（受宽限次数约束）；
   其它 → 消耗一次额度后退避重试，耗尽才 ``FAILED``。见 :mod:`xing.worker.failures`。
   两条路都必须清空租约，否则任务永远显示「有人在跑」。
3. **状态由 worker 写，Agent 不写**。handler 负责业务数据（contents 等），
   任务状态只在这里改。
4. **handler 不碰 Task 对象**。它拿到的是 :class:`TaskContext`（值对象），
   既不能改状态，也没有 session 可用来开长事务。这样「谁有权写状态」
   在代码层面只有一处。
"""

import asyncio
import contextlib
import os
import socket
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import structlog

from xing.core import realtime
from xing.core.actor import set_model_actor
from xing.core.config import settings
from xing.db.transaction import commit_phase
from xing.db.worker import bind_worker_tenant, privileged_worker_session
from xing.models.task import Task, TaskStatus
from xing.services import activity_service
from xing.worker import failures, queue
from xing.worker.context import TaskContext
from xing.worker.handlers import get_handler

log = structlog.get_logger(__name__)

#: 心跳间隔。必须明显小于租约时长，否则一次抖动就会丢租约。
HEARTBEAT_INTERVAL = 30


class LeaseLost(Exception):
    """租约已被他人接管。此时**不允许**再写任何状态。"""


@dataclass(frozen=True)
class Outcome:
    status: str  # SUCCEEDED / FAILED / RETRYING / SKIPPED / LEASE_LOST
    detail: str = ""


def make_worker_id() -> str:
    """worker 标识：主机名 + pid。只用于租约归属，不要求全局唯一到进程实例之外。"""
    return f"{socket.gethostname()}:{os.getpid()}"


async def _heartbeat_loop(
    task_id: UUID,
    worker_id: str,
    generation: int,
    lease_seconds: int,
    lost: asyncio.Event,
) -> None:
    while True:
        await asyncio.sleep(HEARTBEAT_INTERVAL)
        try:
            async with privileged_worker_session() as session:
                ok = await queue.heartbeat(
                    session,
                    task_id,
                    worker_id=worker_id,
                    generation=generation,
                    lease_seconds=lease_seconds,
                )
        except Exception:
            # 数据库抖动不等于丢租约。记一笔继续跑，真正的丢租约靠下面这行判断。
            log.warning("worker.heartbeat_error", task_id=str(task_id), exc_info=True)
            continue

        if not ok:
            log.warning(
                "worker.lease_lost",
                task_id=str(task_id),
                worker_id=worker_id,
                generation=generation,
            )
            lost.set()
            return


async def _race_with_lease(coro: Any, lost: asyncio.Event) -> dict[str, Any]:
    """跑 handler，同时盯着「租约是否被抢走」。先完成者胜。"""
    work = asyncio.create_task(coro)
    guard = asyncio.create_task(lost.wait())
    try:
        done, pending = await asyncio.wait({work, guard}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in (work, guard):
            if not task.done():
                task.cancel()
        for task in (work, guard):
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task

    if work in done and not work.cancelled():
        return work.result()
    raise LeaseLost()


async def run_task(
    task_id: UUID,
    *,
    worker_id: str,
    lease_seconds: int = queue.DEFAULT_LEASE_SECONDS,
) -> Outcome:
    hb: asyncio.Task[None] | None = None
    lost = asyncio.Event()

    try:
        async with privileged_worker_session() as session:
            task = await session.get(Task, task_id)
            if task is None or task.locked_by != worker_id or task.status != TaskStatus.RUNNING:
                return Outcome("SKIPPED", "租约不属于本 worker")

            # 本次执行的代次。之后所有写入都必须带上它。
            generation = task.lease_generation
            task_type = task.task_type
            # 把任务发起人带进 ContextVar：runtime.start_run 会把它写进
            # agent_runs.created_by，模型解析据此选择该用户的 BYOK 连接。
            set_model_actor(user_id=task.created_by, workspace_id=task.workspace_id)
            # 释放 session.get 开启的读事务再跑 handler。
            #
            # 库上设了 ``idle_in_transaction_session_timeout = 60s``：抱着一个
            # 空闲事务等 handler（批量抓全文可能跑几分钟）会被服务端掐断连接，
            # 收尾时 finalize 拿到的就是一条已关闭的连接。先提交掉，handler
            # 期间不占连接，finalize 时再按需取一条新的。
            await commit_phase(session)

            hb = asyncio.create_task(
                _heartbeat_loop(task_id, worker_id, generation, lease_seconds, lost)
            )

            fn = get_handler(task_type)
            if fn is None:
                await queue.finalize(
                    session,
                    task_id,
                    worker_id=worker_id,
                    generation=generation,
                    status=TaskStatus.FAILED,
                    completed_at=datetime.now(UTC),
                    error={
                        "code": "NO_HANDLER",
                        "message": f"没有注册 task_type={task_type!r} 的 handler",
                    },
                )
                await realtime.notify_task_changed(task)
                return Outcome("FAILED", "NO_HANDLER")

            try:
                output = await _race_with_lease(fn(TaskContext.from_task(task)), lost)
            except LeaseLost:
                await session.rollback()
                return Outcome("LEASE_LOST")
            except Exception as exc:
                # 事务可能已经脏了（handler 写到一半），先回滚再另起事务收尾
                await session.rollback()
                return await _record_failure(task_id, worker_id, generation, exc)

            ok = await queue.finalize(
                session,
                task_id,
                worker_id=worker_id,
                generation=generation,
                status=TaskStatus.SUCCEEDED,
                completed_at=datetime.now(UTC),
                output=output,
                error=None,
            )
            if not ok:
                # 执行期间租约被回收并由他人接管。业务副作用已经发生，
                # 但状态归接管者，本次结果必须丢弃 —— 由接管者重跑，
                # 重复副作用靠 1b 的 idempotency_key 兜住。
                log.warning(
                    "worker.finalize_fenced_out",
                    task_id=str(task_id),
                    worker_id=worker_id,
                    generation=generation,
                )
                return Outcome("LEASE_LOST")

            await realtime.notify_task_changed(task)
            try:
                await activity_service.record(
                    session,
                    workspace_id=task.workspace_id,
                    actor_id=task.created_by,
                    source="TASK",
                    event_type="task.succeeded",
                    importance=activity_service.task_importance(task_type),
                    entity_type="task",
                    entity_id=task.id,
                    task_id=task.id,
                    agent_run_id=task.agent_run_id,
                    payload={
                        "task_type": task_type,
                        "status": TaskStatus.SUCCEEDED,
                        "output_keys": sorted(output)[:12],
                    },
                    dedupe_key=f"task:{task.id}:succeeded:{generation}",
                    commit=True,
                )
            except Exception:  # noqa: BLE001 - the ledger must not fail the task
                log.warning("activity.task_succeeded_failed", task_id=str(task_id))

            log.info("worker.task_succeeded", task_id=str(task_id))
            # 自动推进是旁路：它成功与否都不能改写「这个任务成功了」。
            await _maybe_auto_advance(task)
            return Outcome("SUCCEEDED")
    finally:
        if hb is not None:
            hb.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await hb


async def _maybe_auto_advance(task: Task) -> None:
    """若这个任务属于一条编辑流程，成功后就推进一步。

    三条约束：

    1. 只有任务输入里带 ``editorial_run_id`` 才触发 —— 队列是全租户共享的，
       「猜」某条 run 属于这个任务会把它推到别人身上。
    2. 用新的 privileged_worker_session：当前连接刚 finalize 过，另开一条比赌可见性便宜。
    3. 任何异常只记 ``editorial.auto_advance_failed``，绝不影响任务结果 ——
       稿子已经写出来了，流程没推进是流程的事。
    """
    if not settings.editorial_auto_advance:
        return
    raw = (task.input or {}).get("editorial_run_id")
    if not raw:
        return
    try:
        run_id = UUID(str(raw))
    except (TypeError, ValueError):
        log.warning(
            "editorial.auto_advance_bad_ref",
            task_id=str(task.id),
            value=str(raw)[:80],
        )
        return

    from xing.services import editorial_service

    try:
        with bind_worker_tenant(
            workspace_id=task.workspace_id,
            user_id=getattr(task, "created_by", None),
        ):
            await editorial_service.auto_advance(run_id)
        log.info("editorial.auto_advanced", editorial_run_id=str(run_id), task_id=str(task.id))
    except Exception as exc:  # noqa: BLE001 —— 旁路失败不能污染任务结果
        log.warning(
            "editorial.auto_advance_failed",
            editorial_run_id=str(run_id),
            task_id=str(task.id),
            error=str(exc)[:200],
        )
        try:
            async with privileged_worker_session() as session:
                await activity_service.record(
                    session,
                    workspace_id=task.workspace_id,
                    actor_id=None,
                    source="EDITORIAL",
                    event_type="editorial.auto_advance_failed",
                    importance=3,
                    entity_type="editorial_run",
                    entity_id=run_id,
                    task_id=task.id,
                    payload={
                        "task_type": task.task_type,
                        "error": f"{type(exc).__name__}: {str(exc)[:300]}",
                    },
                    dedupe_key=f"editorial:{run_id}:auto_advance_failed:{task.id}",
                    commit=True,
                )
        except Exception:
            log.warning(
                "editorial.auto_advance_failed_unlogged",
                editorial_run_id=str(run_id),
            )


async def _record_failure(
    task_id: UUID, worker_id: str, generation: int, exc: Exception
) -> Outcome:
    """按失败原因处置，而不是二分「重试 / 不重试」。

    三档（见 :mod:`xing.worker.failures`）：

    1. **确定性失败** → 直接 FAILED。重试只会烧额度并让真实原因淹没在重试记录里。
    2. **环境问题**（限流 / 5xx / 超时）→ RETRYING，但 ``retry_count`` **不变**。
       429 三次就判任务失败是错的：任务本身没错，重跑就能成功。
       宽限次数记在 ``error.grace_attempts`` 里，超过 ``task_transient_grace``
       之后回到第 3 档 —— 供应商长期不可用时，任务必须能落到 FAILED。
    3. **其它** → 消耗一次额度；没额度了才 FAILED。

    退避统一走 ``retry_delay``：指数 + 抖动。原来是 ``10 * n``，
    一批任务同时失败就会同时醒来，把刚恢复的供应商再打一遍。
    """
    async with privileged_worker_session() as session:
        task = await session.get(Task, task_id)
        if task is None or task.locked_by != worker_id or task.lease_generation != generation:
            return Outcome("LEASE_LOST")

        now = datetime.now(UTC)
        disposition = failures.classify(exc)
        error: dict[str, Any] = {
            "code": disposition.code,
            "message": str(exc)[:2000],
        }

        if disposition.permanent:
            return await _fail(
                session,
                task_id,
                worker_id=worker_id,
                generation=generation,
                now=now,
                error=error,
                detail=str(exc),
            )

        # 环境问题不消耗重试额度，但必须计次：否则 429 会让任务永远转圈。
        grace = failures.grace_attempts(task.error) + 1 if disposition.transient else 0
        if disposition.transient and grace <= settings.task_transient_grace:
            delay = failures.retry_delay(grace)
            error["grace_attempts"] = grace
            ok = await queue.finalize(
                session,
                task_id,
                worker_id=worker_id,
                generation=generation,
                status=TaskStatus.RETRYING,
                # retry_count 刻意不变：这是宽限，不是消耗额度。
                available_at=now + timedelta(seconds=delay),
                error=error,
            )
            if not ok:
                return Outcome("LEASE_LOST")
            await realtime.notify_task_changed(task)
            log.warning(
                "worker.task_grace_retry",
                task_id=str(task_id),
                code=disposition.code,
                grace=grace,
                delay_s=round(delay, 1),
            )
            return Outcome("RETRYING", str(exc))

        next_retry = task.retry_count + 1
        if next_retry <= task.max_retries:
            delay = failures.retry_delay(next_retry)
            ok = await queue.finalize(
                session,
                task_id,
                worker_id=worker_id,
                generation=generation,
                status=TaskStatus.RETRYING,
                retry_count=next_retry,
                available_at=now + timedelta(seconds=delay),
                error=error,
            )
            if not ok:
                return Outcome("LEASE_LOST")
            await realtime.notify_task_changed(task)
            log.warning(
                "worker.task_retrying",
                task_id=str(task_id),
                retry=next_retry,
                code=disposition.code,
                detail=str(exc)[:400],
                delay_s=round(delay, 1),
            )
            return Outcome("RETRYING", str(exc))

        return await _fail(
            session,
            task_id,
            worker_id=worker_id,
            generation=generation,
            now=now,
            error=error,
            detail=str(exc),
        )


async def _fail(
    session: Any,
    task_id: UUID,
    *,
    worker_id: str,
    generation: int,
    now: datetime,
    error: dict[str, Any],
    detail: str,
) -> Outcome:
    ok = await queue.finalize(
        session,
        task_id,
        worker_id=worker_id,
        generation=generation,
        status=TaskStatus.FAILED,
        completed_at=now,
        error=error,
    )
    if not ok:
        return Outcome("LEASE_LOST")

    task = await session.get(Task, task_id)
    if task is not None:
        await realtime.notify_task_changed(task)
    try:
        if task is not None:
            await activity_service.record(
                session,
                workspace_id=task.workspace_id,
                actor_id=task.created_by,
                source="TASK",
                event_type="task.failed",
                importance=activity_service.task_importance(task.task_type, failed=True),
                entity_type="task",
                entity_id=task.id,
                task_id=task.id,
                agent_run_id=task.agent_run_id,
                payload={
                    "task_type": task.task_type,
                    "status": TaskStatus.FAILED,
                    "code": error.get("code"),
                    "message": str(error.get("message", ""))[:500],
                },
                dedupe_key=f"task:{task.id}:failed:{generation}",
                commit=True,
            )
    except Exception:  # noqa: BLE001 - the ledger must not mask the real failure
        log.warning("activity.task_failed_failed", task_id=str(task_id))

    log.error("worker.task_failed", task_id=str(task_id), error=detail, code=error["code"])
    return Outcome("FAILED", detail)


async def claim_and_run(
    *,
    worker_id: str,
    agent: str | None = None,
    workspace_id: UUID | None = None,
    lease_seconds: int = queue.DEFAULT_LEASE_SECONDS,
) -> Outcome | None:
    """领取并执行一个任务。队列空时返回 None。

    ``workspace_id`` 透传给 :func:`queue.claim_one`：默认全租户共享，
    需要隔离（或测试里只跑自己的队列）时收紧。
    """
    async with privileged_worker_session() as session:
        task = await queue.claim_one(
            session,
            worker_id=worker_id,
            agent=agent,
            workspace_id=workspace_id,
            lease_seconds=lease_seconds,
        )
        if task is None:
            return None
        task_id = task.id
        task_type = task.task_type
        await session.flush()

    log.info("worker.task_claimed", task_id=str(task_id), task_type=task_type)
    return await run_task(task_id, worker_id=worker_id, lease_seconds=lease_seconds)


__all__ = [
    "HEARTBEAT_INTERVAL",
    "LeaseLost",
    "Outcome",
    "claim_and_run",
    "make_worker_id",
    "run_task",
]
