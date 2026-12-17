"""worker 进程入口。

结构与之前不同：**一个运维协程 + N 个消费协程**。

    消费 × N   各自循环：领取一个任务并执行（队列空则退避 POLL_INTERVAL）
    运维 × 1   每 5 秒把退避到期的 RETRYING 转成 READY；
               每 30 秒回收租约过期的 RUNNING；
               每 120 秒对账僵尸 run（任务已终态或超时，却还停在 RUNNING）
               每小时清理超过 30 天的回收站资产
    心跳 × 1   每 5 秒往 Redis 写一次心跳

为什么拆成 N 个消费协程：一个 LLM 应用 90% 的时间在等网络（一次 expand 30~40 秒）。
串行消费时，这段时间进程完全空转，吞吐被绑死在「进程数 × 1」上。
``claim_one`` 已经是 ``FOR UPDATE SKIP LOCKED``，多协程并发领取天然安全 ——
不需要额外的锁，也不需要「哪个协程领哪个任务」的调度器。

为什么运维不在消费循环里：N 个消费者各跑一遍 promote / reclaim / reap，
等于把同一张表的维护 SQL 放大 N 倍，而且它们互相之间没有协调。
运维是全局动作，只该有一个执行者。

心跳为什么独立：主循环被任务占住时（跑一趟重试更久），心跳仍要按时写，
否则界面会报「worker 不在」而实际上它正在干活。

用法：
    python -m xing.worker.main                # 消费所有类型
    python -m xing.worker.main --agent writer # 只消费 assigned_agent 为空或 writer 的任务
    python -m xing.worker.main --concurrency 8
"""

import argparse
import asyncio
import contextlib
import signal
import time

import structlog

from xing.cache import heartbeat
from xing.cache.redis import close_redis
from xing.core.config import settings
from xing.core.logging import setup_logging
from xing.hotlist import service as hotlist_service
from xing.rss import maintenance
from xing.services import (
    digest_service,
    editorial_service,
    import_service,
    knowledge_service,
    rss_service,
    trash_service,
)
from xing.worker import queue, reaper, runner
from xing.worker.db import WorkerSession, dispose
from xing.worker.handlers import registered_types

log = structlog.get_logger(__name__)

POLL_INTERVAL = 1.0
PROMOTE_INTERVAL = 5.0
RECLAIM_INTERVAL = 30.0
REAP_INTERVAL = 120.0
ADVANCE_RECOVERY_INTERVAL = 30.0
TRASH_PURGE_INTERVAL = 3600.0
RSS_STALE_RUN_INTERVAL = 600.0
MAINTENANCE_TICK = 1.0


async def _heartbeat(worker_id: str, agent: str | None, stop: asyncio.Event) -> None:
    """独立协程发心跳。

    不能跟着消费循环写：一次 expand 会占住 30~40 秒，跑一趟重试更久，
    心跳跟着它就会在「正在干活」的时候过期，界面反而报 worker 不在。
    Redis 挂了只记一条日志，不退出 —— 队列能不能消费不取决于心跳。
    """
    while not stop.is_set():
        try:
            await heartbeat.beat(worker_id, agent=agent)
        except Exception as exc:  # noqa: BLE001
            log.warning("worker.heartbeat_failed", error=str(exc))
        await asyncio.sleep(heartbeat.INTERVAL)


async def _maintenance(stop: asyncio.Event) -> None:
    """全局维护：推进重试、回收租约、对账僵尸 run。只有一个实例在跑。"""
    last_promote = 0.0
    last_reclaim = 0.0
    last_reap = 0.0
    last_advance_recovery = 0.0
    last_trash_purge = 0.0
    last_rss_tick = 0.0
    last_rss_stale = 0.0
    last_digest_tick = 0.0

    while not stop.is_set():
        now = time.monotonic()

        if now - last_promote >= PROMOTE_INTERVAL:
            last_promote = now
            async with WorkerSession() as session:
                promoted = await queue.promote_retrying(session)
            if promoted:
                log.info("worker.promoted", count=promoted)

        if now - last_reclaim >= RECLAIM_INTERVAL:
            last_reclaim = now
            async with WorkerSession() as session:
                retrying, failed = await queue.reclaim_expired(session)
            if retrying or failed:
                log.warning("worker.reclaimed", to_retry=retrying, to_failed=failed)

        if now - last_reap >= REAP_INTERVAL:
            last_reap = now
            async with WorkerSession() as session:
                reaped = await reaper.reap_stale_runs(session)
            if reaped:
                # 这是异常信号：正常路径上 run 一定在任务终结前收尾。
                log.warning("worker.reaped_orphan_runs", count=reaped)

        if now - last_advance_recovery >= ADVANCE_RECOVERY_INTERVAL:
            last_advance_recovery = now
            try:
                recovered = await editorial_service.recover_completed_stages()
                if recovered:
                    log.info("worker.editorial_stages_recovered", count=recovered)
            except Exception as exc:  # noqa: BLE001 - 补偿失败不能带崩 worker
                log.warning("worker.editorial_recovery_failed", error=str(exc)[:300])

        if (
            settings.digest_scheduler_enabled
            and now - last_digest_tick >= settings.digest_scheduler_interval_seconds
        ):
            last_digest_tick = now
            try:
                async with WorkerSession() as session:
                    queued = await digest_service.enqueue_due(session)
                if queued:
                    log.info("worker.digest_scheduled", enqueued=queued)
            except Exception as exc:  # noqa: BLE001
                log.warning("worker.digest_schedule_failed", error=str(exc))

        if (
            settings.rss_scheduler_enabled
            and now - last_rss_tick >= settings.rss_scheduler_interval_seconds
        ):
            last_rss_tick = now
            try:
                async with WorkerSession() as session:
                    due = await rss_service.enqueue_due(session, limit=settings.rss_scheduler_batch)
                if due.enqueued:
                    log.info(
                        "worker.rss_scheduled",
                        enqueued=due.enqueued,
                        due=due.due,
                    )
            except Exception:  # noqa: BLE001 - 调度失败不能带崩整个 worker
                log.exception("worker.rss_schedule_failed")

        if now - last_rss_stale >= RSS_STALE_RUN_INTERVAL:
            last_rss_stale = now
            async with WorkerSession() as session:
                stale = await rss_service.fail_stale_runs(session)
            if stale:
                log.warning("worker.rss_stale_runs", count=stale)

        if now - last_trash_purge >= TRASH_PURGE_INTERVAL:
            last_trash_purge = now
            async with WorkerSession() as session:
                purged = await trash_service.purge_expired(session)
            if purged:
                log.info("worker.trash_purged", count=purged)
            async with WorkerSession() as session:
                stale_pending = await knowledge_service.purge_stale_pending(session)
            if stale_pending:
                log.info("worker.knowledge_pending_purged", count=stale_pending)
            async with WorkerSession() as session:
                orphan_objects = await import_service.cleanup_orphan_storage(session)
            if orphan_objects:
                log.info("worker.import_orphans_purged", count=orphan_objects)
            async with WorkerSession() as session:
                purged_rss_tasks = await maintenance.purge_terminal_tasks(session)
            if purged_rss_tasks:
                log.info("worker.rss_tasks_purged", count=purged_rss_tasks)
            async with WorkerSession() as session:
                purged_rss_runs = await maintenance.purge_fetch_runs(
                    session, retention_days=settings.rss_run_retention_days
                )
            if purged_rss_runs:
                log.info("worker.rss_runs_purged", count=purged_rss_runs)
            async with WorkerSession() as session:
                purged_feed_items, purged_feeds = await maintenance.purge_feed_cache(
                    session, retention_days=settings.rss_feed_item_retention_days
                )
            if purged_feed_items or purged_feeds:
                log.info(
                    "worker.rss_feed_cache_purged",
                    items=purged_feed_items,
                    feeds=purged_feeds,
                )

        await asyncio.sleep(MAINTENANCE_TICK)


async def _hotlist(stop: asyncio.Event) -> None:
    """热榜采集协程。

    不走任务队列：``tasks.workspace_id`` 非空，而热榜是公共数据、没有租户。
    采集是「HTTP 一次 + 小事务」，放在独立协程里即可；失败只写回源状态，
    不占用消费泳道。多个 worker 并发扫描由 ``FOR UPDATE SKIP LOCKED`` 互斥。
    """
    if not settings.hotlist_scheduler_enabled:
        return
    while not stop.is_set():
        try:
            async with WorkerSession() as session:
                count = await hotlist_service.collect_due(
                    session, limit=settings.hotlist_batch
                )
            if count:
                log.info("worker.hotlist_collected", platforms=count)
        except Exception:  # noqa: BLE001 - 采集失败不能带崩 worker
            log.exception("worker.hotlist_failed")
        await asyncio.sleep(max(10.0, settings.hotlist_tick_seconds))


async def _consume(
    *,
    lane: int,
    worker_id: str,
    agent: str | None,
    stop: asyncio.Event,
    poll_interval: float,
) -> None:
    """一条消费泳道：领一个、跑完、再领。队列空时退避。"""
    idle = 0
    while not stop.is_set():
        try:
            outcome = await runner.claim_and_run(worker_id=worker_id, agent=agent)
        except Exception:
            # 单次执行失败不能让整条泳道退出：队列里还有别人的任务。
            log.exception("worker.tick_failed", lane=lane)
            outcome = None

        if outcome is None:
            idle += 1
            # 空闲退避，上限 5 秒。不用固定 1 秒轮询，是为了让空队列时数据库安静。
            await asyncio.sleep(min(poll_interval * min(idle, 5), 5.0))
        else:
            idle = 0


async def serve(
    *,
    agent: str | None,
    stop: asyncio.Event,
    poll_interval: float = POLL_INTERVAL,
    concurrency: int | None = None,
) -> None:
    worker_id = runner.make_worker_id()
    lanes = max(1, concurrency if concurrency is not None else settings.worker_concurrency)

    log.info(
        "worker.started",
        worker_id=worker_id,
        agent=agent,
        lanes=lanes,
        handlers=registered_types(),
        env=settings.app_env,
    )

    hb = asyncio.create_task(_heartbeat(worker_id, agent, stop))
    maintenance = asyncio.create_task(_maintenance(stop))
    hotlist = asyncio.create_task(_hotlist(stop))
    consumers = [
        asyncio.create_task(
            _consume(
                lane=index,
                worker_id=worker_id,
                agent=agent,
                stop=stop,
                poll_interval=poll_interval,
            )
        )
        for index in range(lanes)
    ]

    try:
        await stop.wait()
    finally:
        # 停止信号之后：先给在跑的任务 ``worker_shutdown_grace`` 秒收尾，
        # 再取消。直接 cancel 会把任务留在 RUNNING，要等租约过期才被回收 ——
        # 那段时间队列看起来是「有人在跑」，实际上没人。
        _, still_running = await asyncio.wait(consumers, timeout=settings.worker_shutdown_grace)
        for task in still_running:
            task.cancel()
        maintenance.cancel()
        hotlist.cancel()
        hb.cancel()
        await asyncio.gather(*consumers, maintenance, hotlist, hb, return_exceptions=True)
        await heartbeat.retire(worker_id)

    log.info("worker.stopped", worker_id=worker_id)


async def _main(agent: str | None, concurrency: int | None) -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()

    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, stop.set)

    try:
        await serve(agent=agent, stop=stop, concurrency=concurrency)
    finally:
        await dispose()
        await close_redis()


def main() -> None:
    parser = argparse.ArgumentParser(description="XING worker")
    parser.add_argument(
        "--agent",
        default=None,
        help="只消费该 Agent 的任务（assigned_agent 为该值或为空）",
    )
    parser.add_argument(
        "--concurrency",
        type=int,
        default=None,
        help="并发消费的泳道数（默认取 WORKER_CONCURRENCY，4）",
    )
    args = parser.parse_args()

    setup_logging()
    asyncio.run(_main(args.agent, args.concurrency))


if __name__ == "__main__":
    main()
