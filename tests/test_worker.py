"""worker 骨架的并发、状态与 fencing 测试。

六件事，每件都是「推理不可靠、只能实测」的：

1. 领取后状态与租约正确，代次递增
2. 多 worker 并发领取时，同一个任务不会被执行两次
3. 失败按重试额度分流到 RETRYING / FAILED
4. 租约过期能被回收，且重试额度耗尽时直接 FAILED
5. **旧代次的写入被 fence 掉**（A 卡住 → B 接管 → A 恢复，A 的结果必须作废）
6. 创建时的初始状态由依赖决定（无依赖 READY / 依赖未满足 PENDING）

用显式的 ``privileged_worker_session`` 做队列/测试 seed；业务会话必须绑定租户并使用
scoped 角色。seed 数据走迁移用连接。
worker engine 是模块级全局，必须在用例结束时释放，否则下一个用例
会在已关闭的事件循环上复用连接（与 conftest 里主 engine 同一个坑）。
"""

from __future__ import annotations

import asyncio
from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.db.worker import WorkerSession, bind_worker_tenant, privileged_worker_session
from xing.llm import direct as runtime
from xing.models.core import WorkspaceMember
from xing.models.task import Task, TaskStatus
from xing.rss import maintenance
from xing.worker import handlers, queue, runner
from xing.worker import main as worker_main
from xing.worker.db import dispose as dispose_worker


@pytest.fixture(autouse=True)
async def _dispose_worker_engine():
    yield
    await dispose_worker()


@pytest.fixture
async def workspace_id():
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        user_id = (
            await conn.execute(
                text(
                    "insert into users (email, display_name) "
                    "values (:email, 'worker-test') returning id"
                ),
                {"email": f"worker-{uuid4()}@x.test"},
            )
        ).scalar_one()
        ws_id = (
            await conn.execute(
                text(
                    "insert into workspaces (name, created_by) "
                    "values ('worker-test', :uid) returning id"
                ),
                {"uid": user_id},
            )
        ).scalar_one()
        await conn.execute(
            text(
                "insert into workspace_members (workspace_id, user_id, role) "
                "values (:ws, :uid, 'OWNER')"
            ),
            {"ws": ws_id, "uid": user_id},
        )

    yield ws_id

    async with admin.begin() as conn:
        await conn.execute(text("delete from workspaces where id = :id"), {"id": ws_id})
    await admin.dispose()


async def test_worker_session_without_tenant_fails_closed(workspace_id: UUID) -> None:
    """业务 WorkerSession 不允许靠“没绑租户”默认获得 BYPASSRLS。"""
    with pytest.raises(RuntimeError, match="bind_worker_tenant"):
        async with WorkerSession() as session:
            await session.scalar(select(Task.id).limit(1))


async def test_system_task_without_user_still_uses_scoped_worker_role(
    workspace_id: UUID,
) -> None:
    """系统任务没有 actor，也不能退回 xing_worker BYPASSRLS。"""
    with bind_worker_tenant(workspace_id=workspace_id, user_id=None):
        async with WorkerSession() as session:
            role, configured_ws, configured_user = (
                await session.execute(
                    select(
                        text("current_user"),
                        text("current_setting('app.workspace_id')"),
                        text("current_setting('app.user_id')"),
                    )
                )
            ).one()
    assert role == "xing_worker_scoped"
    assert configured_ws == str(workspace_id)
    assert configured_user == ""


async def test_privileged_session_commits_on_context_exit(workspace_id: UUID) -> None:
    async with privileged_worker_session() as session:
        task = Task(workspace_id=workspace_id, task_type="exit-commit", input={})
        session.add(task)
        await session.flush()
        task_id = task.id
    async with privileged_worker_session() as session:
        assert await session.get(Task, task_id) is not None


async def test_privileged_session_rolls_back_on_exception(workspace_id: UUID) -> None:
    task_id: UUID | None = None
    with pytest.raises(RuntimeError, match="boom"):
        async with privileged_worker_session() as session:
            task = Task(workspace_id=workspace_id, task_type="exit-rollback", input={})
            session.add(task)
            await session.flush()
            task_id = task.id
            raise RuntimeError("boom")
    async with privileged_worker_session() as session:
        assert task_id is not None
        assert await session.get(Task, task_id) is None


async def _add_task(
    ws: UUID,
    *,
    status: str | None = None,
    task_type: str = "echo",
    payload: dict | None = None,
    **extra: Any,
) -> UUID:
    """插一个任务。

    ``status`` 默认不传：初始状态由触发器 ``trg_tasks_promote_on_insert``
    按 ``depends_on`` 决定 —— 无依赖 READY，有未满足依赖 PENDING。
    测试若硬写 READY，就等于绕过了被测行为，所以默认交给数据库。
    """
    async with privileged_worker_session() as session:
        kwargs: dict[str, Any] = {}
        if status is not None:
            kwargs["status"] = status
        task = Task(
            workspace_id=ws,
            task_type=task_type,
            input=payload or {},
            **kwargs,
            **extra,
        )
        session.add(task)
        await session.commit()
        return task.id


async def _get(task_id: UUID) -> Task | None:
    async with privileged_worker_session() as session:
        return await session.get(Task, task_id)


async def test_worker_transaction_drops_bypass_rls_inside_task_scope(workspace_id):
    async with privileged_worker_session() as session:
        outside = await session.scalar(text("select current_user"))
    assert outside == "xing_worker"

    async with privileged_worker_session() as session:
        owner_id = await session.scalar(
            select(WorkspaceMember.user_id)
            .where(WorkspaceMember.workspace_id == workspace_id)
            .limit(1)
        )
    assert owner_id is not None

    with bind_worker_tenant(workspace_id=workspace_id, user_id=owner_id):
        async with WorkerSession() as session:
            row = (
                await session.execute(
                    select(
                        text("current_user"),
                        text("current_setting('app.workspace_id')"),
                        text("current_setting('app.user_id')"),
                    )
                )
            ).one()
            other_workspaces = await session.scalar(
                select(func.count()).select_from(Task).where(Task.workspace_id != workspace_id)
            )
    assert row[0] == "xing_worker_scoped"
    assert UUID(str(row[1])) == workspace_id
    assert other_workspaces == 0


async def test_claim_marks_running_with_lease(workspace_id):
    task_id = await _add_task(workspace_id)

    async with privileged_worker_session() as session:
        claimed = await queue.claim_one(session, worker_id="w1", workspace_id=workspace_id)
        await session.commit()
        assert claimed is not None
        assert claimed.id == task_id
        assert claimed.status == TaskStatus.RUNNING
        assert claimed.locked_by == "w1"
        assert claimed.lease_expires_at is not None
        assert claimed.started_at is not None
        # 领取即换代：0 → 1
        assert claimed.lease_generation == 1

    # 已不是 READY，不能再被领
    async with privileged_worker_session() as session:
        assert await queue.claim_one(session, worker_id="w2", workspace_id=workspace_id) is None


async def test_concurrent_workers_execute_each_task_once(workspace_id, monkeypatch):
    calls: Counter[UUID] = Counter()

    async def counting_handler(task) -> dict:  # noqa: ANN001
        calls[task.id] += 1
        await asyncio.sleep(0.01)
        return {"task_id": str(task.id)}

    monkeypatch.setitem(handlers._REGISTRY, "echo", counting_handler)

    total = 20
    ids = {await _add_task(workspace_id) for _ in range(total)}

    async def consume(name: str) -> int:
        handled = 0
        # 钉住本文件的租户：其他测试文件留下的 READY 任务也在同一个池子里，
        # 不收紧的话这里会替别人跑任务，`set(calls) == ids` 随执行顺序变红。
        while (await runner.claim_and_run(worker_id=name, workspace_id=workspace_id)) is not None:
            handled += 1
        return handled

    # 12 个 worker 抢 20 个任务：必然有 worker 空手而归
    await asyncio.gather(*[consume(f"w{i}") for i in range(12)])

    assert set(calls) == ids, "有任务没被执行"
    assert max(calls.values()) == 1, f"存在重复执行: {calls.most_common(3)}"

    for task_id in ids:
        task = await _get(task_id)
        assert task is not None
        assert task.status == TaskStatus.SUCCEEDED
        assert task.locked_by is None
        assert task.lease_expires_at is None
        assert task.completed_at is not None


async def test_failure_moves_to_retrying_then_failed(workspace_id):
    # 额度 1：第一次失败进 RETRYING，第二次耗尽进 FAILED
    task_id = await _add_task(workspace_id, payload={"fail_with": "boom"}, max_retries=1)

    first = await runner.claim_and_run(worker_id="w1", workspace_id=workspace_id)
    assert first is not None and first.status == "RETRYING"
    task = await _get(task_id)
    assert task is not None
    assert task.status == TaskStatus.RETRYING
    assert task.retry_count == 1
    assert task.error is not None and task.error["code"] == "RuntimeError"
    assert task.locked_by is None

    # 让退避立即到期，避免测试等 10 秒
    async with privileged_worker_session() as session:
        await session.execute(
            text("update tasks set available_at = now() where id = :id"), {"id": task_id}
        )
        await session.commit()
        assert await queue.promote_retrying(session) >= 1

    second = await runner.claim_and_run(worker_id="w1", workspace_id=workspace_id)
    assert second is not None and second.status == "FAILED"
    task = await _get(task_id)
    assert task is not None
    assert task.status == TaskStatus.FAILED
    assert task.completed_at is not None
    assert task.locked_by is None


async def test_no_handler_fails_fast(workspace_id):
    task_id = await _add_task(workspace_id, task_type="not-registered")

    outcome = await runner.claim_and_run(worker_id="w1", workspace_id=workspace_id)
    assert outcome is not None and outcome.status == "FAILED"

    task = await _get(task_id)
    assert task is not None
    assert task.status == TaskStatus.FAILED
    assert task.error is not None and task.error["code"] == "NO_HANDLER"


async def test_reclaim_expired_lease(workspace_id):
    """租约过期且还有额度 → 回 RETRYING。

    这里**不**断言全局计数等于 1：``reclaim_expired`` 是全队列扫的运维函数
    （生产上就该一次扫全库），开发库里随时可能有别的遗留任务一起被回收，
    断言绝对值等于让测试结果依赖「库里现在有什么」。真正被测的是
    「这一行去哪了」，所以按行断言，计数只用来确认函数返回值接通了。
    """
    expired = datetime.now(UTC) - timedelta(seconds=5)
    task_id = await _add_task(
        workspace_id,
        status=TaskStatus.RUNNING,
        locked_by="dead-worker",
        locked_at=expired,
        lease_expires_at=expired,
        max_retries=3,
    )

    async with privileged_worker_session() as session:
        to_retry, _ = await queue.reclaim_expired(session)
    assert to_retry >= 1

    task = await _get(task_id)
    assert task is not None
    assert task.status == TaskStatus.RETRYING
    assert task.retry_count == 1
    assert task.locked_by is None
    assert task.error is not None and task.error["code"] == "LEASE_EXPIRED"


async def test_reclaim_without_retry_budget_fails(workspace_id):
    """额度耗尽 → 直接终态，不再回队列。同理只断言行，不断言全队列计数。"""
    expired = datetime.now(UTC) - timedelta(seconds=5)
    task_id = await _add_task(
        workspace_id,
        status=TaskStatus.RUNNING,
        locked_by="dead-worker",
        locked_at=expired,
        lease_expires_at=expired,
        retry_count=2,
        max_retries=2,
    )

    async with privileged_worker_session() as session:
        _, to_failed = await queue.reclaim_expired(session)
    assert to_failed >= 1

    task = await _get(task_id)
    assert task is not None
    assert task.status == TaskStatus.FAILED
    # 额度耗尽必须保留原 retry_count：+1 会被 tasks_retry_within_limit 挡住，
    # 若这里变成 3 说明分流判断挪到了应用层。
    assert task.retry_count == 2


async def test_illegal_transition_is_rejected_by_database(workspace_id):
    """服务层没有 if，非法迁移必须由数据库拒绝。这里验证那道防线确实在。"""
    task_id = await _add_task(workspace_id, status=TaskStatus.SUCCEEDED)

    async with privileged_worker_session() as session:
        task = await session.get(Task, task_id)
        assert task is not None
        task.status = TaskStatus.RUNNING
        with pytest.raises(DBAPIError) as exc:
            await session.commit()
        await session.rollback()

    assert "非法迁移" in str(exc.value)


async def test_stale_generation_write_is_fenced_out(workspace_id):
    """A 卡住 → 租约过期 → B 接管 → A 恢复。A 的结果必须被丢弃。

    这是 fencing 的唯一存在理由。没有它，A 的 UPDATE 只带主键，
    会把 B 正在执行的任务标成 SUCCEEDED 并清空 B 的租约；
    而 ``guard_task_status_transition`` 看到 RUNNING→SUCCEEDED 是合法边，
    **会放行** —— 它校验边，不校验谁有权走。
    """
    task_id = await _add_task(workspace_id)

    # 1. A 领取 → generation = 1
    async with privileged_worker_session() as session:
        claimed = await queue.claim_one(session, worker_id="worker-A", workspace_id=workspace_id)
        await session.commit()
        assert claimed is not None and claimed.id == task_id
        gen_a = claimed.lease_generation
    assert gen_a == 1

    # 2. A 卡住，租约过期被回收 → generation = 2，状态 RETRYING
    async with privileged_worker_session() as session:
        # 用固定过去时间而不是 ``now() - 1 second``：容器与宿主时钟可能有秒级偏移，
        # 而回收判断用的是宿主时钟 ``_now()``，依赖两钟同步会让用例随机失败。
        await session.execute(
            text(
                "update tasks set lease_expires_at = timestamptz '2000-01-01 00:00:00+00' "
                "where id = :id"
            ),
            {"id": task_id},
        )
        await session.commit()
    async with privileged_worker_session() as session:
        to_retry, _ = await queue.reclaim_expired(session)
    assert to_retry >= 1

    # 3. 退避到期，B 接管 → generation = 3
    async with privileged_worker_session() as session:
        await session.execute(
            text("update tasks set available_at = now() where id = :id"), {"id": task_id}
        )
        await session.commit()
        await queue.promote_retrying(session)
    async with privileged_worker_session() as session:
        claimed = await queue.claim_one(session, worker_id="worker-B", workspace_id=workspace_id)
        await session.commit()
        assert claimed is not None and claimed.id == task_id
        gen_b = claimed.lease_generation
    assert gen_b == 3

    # 4. A 恢复，用旧代次写结果：必须落空
    async with privileged_worker_session() as session:
        ok = await queue.finalize(
            session,
            task_id,
            worker_id="worker-A",
            generation=gen_a,
            status=TaskStatus.SUCCEEDED,
            completed_at=datetime.now(UTC),
            output={"from": "stale-A"},
        )
    assert ok is False, "旧代次的写入竟然成功了 —— fencing 失效"

    task = await _get(task_id)
    assert task is not None
    assert task.status == TaskStatus.RUNNING, "B 正在执行的任务被 A 改掉了"
    assert task.locked_by == "worker-B", "B 的租约被 A 清空了"
    assert task.output is None

    # 5. B 用当前代次写：必须成功
    async with privileged_worker_session() as session:
        ok = await queue.finalize(
            session,
            task_id,
            worker_id="worker-B",
            generation=gen_b,
            status=TaskStatus.SUCCEEDED,
            completed_at=datetime.now(UTC),
            output={"from": "B"},
        )
    assert ok is True

    task = await _get(task_id)
    assert task is not None
    assert task.status == TaskStatus.SUCCEEDED
    assert task.locked_by is None
    assert task.output == {"from": "B"}


async def test_created_task_is_ready_when_no_dependency(workspace_id):
    """无依赖的任务创建即 READY。停在 PENDING 的话，没有任何事件会推进它。"""
    task_id = await _add_task(workspace_id)
    task = await _get(task_id)
    assert task is not None
    assert task.status == TaskStatus.READY


async def test_created_task_waits_when_dependency_unmet(workspace_id):
    """上游未完成时，下游必须留在 PENDING —— 不能抢跑。"""
    upstream = await _add_task(workspace_id)
    downstream = await _add_task(workspace_id, depends_on=[upstream])

    task = await _get(downstream)
    assert task is not None
    assert task.status == TaskStatus.PENDING

    # 上游跑完，下游自动转 READY
    async with privileged_worker_session() as session:
        claimed = await queue.claim_one(session, worker_id="w1", workspace_id=workspace_id)
        await session.commit()
        assert claimed is not None and claimed.id == upstream
    await runner.run_task(upstream, worker_id="w1")

    task = await _get(downstream)
    assert task is not None
    assert task.status == TaskStatus.READY


async def test_created_task_is_ready_when_dependency_already_done(workspace_id):
    """上游早已 SUCCEEDED，之后才创建下游 —— 上游不会再成功一次，
    所以必须由 AFTER INSERT 触发器推进。这是原实现漏掉的核心路径。"""
    upstream = await _add_task(workspace_id)

    async with privileged_worker_session() as session:
        claimed = await queue.claim_one(session, worker_id="w1", workspace_id=workspace_id)
        await session.commit()
        assert claimed is not None and claimed.id == upstream
    await runner.run_task(upstream, worker_id="w1")

    done = await _get(upstream)
    assert done is not None and done.status == TaskStatus.SUCCEEDED

    downstream = await _add_task(workspace_id, depends_on=[upstream])
    task = await _get(downstream)
    assert task is not None
    assert task.status == TaskStatus.READY


# ---------------------------------------------------------------- 调度
#
# 下面四条测的都是「不加这行代码就会静默错」的地方：
# 限流不该消耗额度、宽限必须有上限、优先级排序、多泳道确实并行。


class _RateLimited(Exception):
    """长得像 SDK 的限流异常：有 status_code，类名不同。"""

    status_code = 429


async def test_rate_limit_does_not_consume_retry_budget(workspace_id, monkeypatch):
    """429 不是任务的错。消耗额度会让「供应商抖动三次」变成任务失败。"""

    async def limited(task):  # noqa: ANN001
        raise _RateLimited("429 Too Many Requests")

    monkeypatch.setitem(handlers._REGISTRY, "rate_limited", limited)
    task_id = await _add_task(workspace_id, task_type="rate_limited", max_retries=1)

    outcome = await runner.claim_and_run(worker_id="w1", workspace_id=workspace_id)
    assert outcome is not None and outcome.status == "RETRYING"

    task = await _get(task_id)
    assert task is not None
    assert task.status == TaskStatus.RETRYING
    assert task.retry_count == 0, "限流消耗了重试额度"
    assert task.error is not None
    assert task.error["code"] == "RATE_LIMIT"
    assert task.error["grace_attempts"] == 1
    # 退避是 10s×0.5~1：不能在几百毫秒内被重新领走，否则等于空转重试
    assert task.available_at > datetime.now(UTC) + timedelta(seconds=3)


async def test_transient_retry_gets_distinct_attempt(workspace_id, monkeypatch):
    """宽限重试也是新执行：第二次 start_run 不能撞 (task_id, attempt) 唯一键。"""

    async def flaky(task):  # noqa: ANN001
        run_id = await runtime.start_run(
            runtime.RunSpec(
                workspace_id=task.workspace_id,
                agent_name="flaky_expander",
                goal="flaky",
                task_id=task.id,
                attempt=task.attempt,
                max_steps=1,
            )
        )
        if task.attempt == 1:
            exc = _RateLimited("429")
            await runtime.close_run_safely(run_id, exc)
            raise exc
        await runtime.finish_run(run_id, output={"attempt": task.attempt})

    # 真实 handler 都通过装饰器绑定租户；测试直接塞注册表时也必须经过同一层。
    async def scoped_flaky(task):  # noqa: ANN001
        with bind_worker_tenant(workspace_id=task.workspace_id, user_id=task.created_by):
            return await flaky(task)

    monkeypatch.setitem(handlers._REGISTRY, "flaky_run", scoped_flaky)
    task_id = await _add_task(workspace_id, task_type="flaky_run", max_retries=0)

    first = await runner.claim_and_run(worker_id="w1", workspace_id=workspace_id)
    assert first is not None and first.status == "RETRYING"

    # 跳过退避，直接让 RETRYING 重新可领。
    async with privileged_worker_session() as session:
        await session.execute(
            update(Task)
            .where(Task.id == task_id)
            .values(status=TaskStatus.READY, available_at=func.now())
        )
        await session.commit()

    second = await runner.claim_and_run(worker_id="w1", workspace_id=workspace_id)
    assert second is not None and second.status == "SUCCEEDED", second


async def test_transient_grace_is_bounded(workspace_id, monkeypatch):
    """宽限不能无限：供应商长期 429 时任务必须能落到 FAILED。"""

    async def limited(task):  # noqa: ANN001
        raise _RateLimited("429")

    monkeypatch.setitem(handlers._REGISTRY, "rate_limited", limited)
    monkeypatch.setattr(settings, "task_transient_grace", 2)

    task_id = await _add_task(
        workspace_id,
        task_type="rate_limited",
        max_retries=0,
        # 之前已经宽限过 2 次：再来一次就超过上限
        error={"code": "RATE_LIMIT", "message": "429", "grace_attempts": 2},
    )

    outcome = await runner.claim_and_run(worker_id="w1", workspace_id=workspace_id)
    assert outcome is not None and outcome.status == "FAILED"

    task = await _get(task_id)
    assert task is not None
    assert task.status == TaskStatus.FAILED
    assert task.error is not None and task.error["code"] == "RATE_LIMIT"


async def test_claim_prefers_higher_priority(workspace_id):
    low = await _add_task(workspace_id, priority=0)
    high = await _add_task(workspace_id, priority=5)

    async with privileged_worker_session() as session:
        claimed = await queue.claim_one(session, worker_id="w1", workspace_id=workspace_id)
        await session.commit()

    assert claimed is not None
    assert claimed.id == high, "高优先级没有排到前面"
    assert claimed.id != low


async def test_waiting_task_eventually_overtakes_priority(workspace_id):
    """防饿死：等了 3 小时的低优先级任务，应该压过刚建的 priority=1。

    分数 = priority × 60 + min(等待分钟, 240)：180 > 60。
    没有这一条，持续的「急件」流会让普通任务永远排不上。
    """
    old = await _add_task(workspace_id, priority=0)
    async with privileged_worker_session() as session:
        await session.execute(
            text("update tasks set available_at = now() - interval '3 hours' where id = :id"),
            {"id": old},
        )
        await session.commit()

    await _add_task(workspace_id, priority=1)

    async with privileged_worker_session() as session:
        claimed = await queue.claim_one(session, worker_id="w1", workspace_id=workspace_id)
        await session.commit()

    assert claimed is not None
    assert claimed.id == old


async def test_serve_runs_lanes_in_parallel(workspace_id, monkeypatch):
    """N 条泳道必须同时在领任务，而不是排队等。

    不真的跑 handler：这里测的是 ``serve`` 的并发结构，用计数的假
    ``claim_and_run`` 就能把「同一时刻有几个在跑」量出来。
    """
    state = {"active": 0, "peak": 0}

    async def fake_claim(**_kwargs):  # noqa: ANN003
        state["active"] += 1
        state["peak"] = max(state["peak"], state["active"])
        try:
            await asyncio.sleep(0.05)
        finally:
            state["active"] -= 1
        return None

    monkeypatch.setattr(runner, "claim_and_run", fake_claim)

    stop = asyncio.Event()
    serving = asyncio.create_task(
        worker_main.serve(agent=None, stop=stop, poll_interval=0.01, concurrency=4)
    )
    await asyncio.sleep(0.3)
    stop.set()
    await serving

    assert state["peak"] == 4, f"并发泳道没有全部动起来（峰值 {state['peak']}）"


def test_provider_400_is_permanent() -> None:
    from xing.worker.failures import classify

    class BadRequestError(Exception):
        status_code = 400

    disposition = classify(BadRequestError("Input text data may contain inappropriate content."))
    assert disposition.permanent is True
    assert disposition.transient is False


async def test_purge_terminal_rss_tasks_keeps_short_window(workspace_id):
    now = datetime.now(UTC)
    old_ok = await _add_task(
        workspace_id,
        task_type="collect_rss",
        status=TaskStatus.SUCCEEDED,
        completed_at=now - timedelta(hours=7),
    )
    recent_ok = await _add_task(
        workspace_id,
        task_type="collect_rss",
        status=TaskStatus.SUCCEEDED,
        completed_at=now - timedelta(hours=1),
    )
    old_failed = await _add_task(
        workspace_id,
        task_type="collect_rss",
        status=TaskStatus.FAILED,
        completed_at=now - timedelta(days=8),
    )
    recent_failed = await _add_task(
        workspace_id,
        task_type="collect_rss",
        status=TaskStatus.FAILED,
        completed_at=now - timedelta(days=1),
    )

    async with privileged_worker_session() as session:
        purged = await maintenance.purge_terminal_tasks(session)

    assert purged == 2
    assert await _get(old_ok) is None
    assert await _get(old_failed) is None
    assert await _get(recent_ok) is not None
    assert await _get(recent_failed) is not None


async def test_maintenance_loop_isolates_failed_job_and_retries(monkeypatch):
    """一次瞬时 DB 异常不能让维护协程退出，且失败任务要快速重试。"""
    monkeypatch.setattr(settings, "digest_scheduler_enabled", False)
    monkeypatch.setattr(settings, "rss_scheduler_enabled", False)
    monkeypatch.setattr(worker_main, "MAINTENANCE_TICK", 0.005)
    monkeypatch.setattr(worker_main, "MAINTENANCE_RETRY_INTERVAL", 0.02)

    calls: Counter[str] = Counter()
    promoted_again = asyncio.Event()

    async def flaky_promote() -> None:
        calls["promote"] += 1
        if calls["promote"] == 1:
            raise RuntimeError("transient db outage")
        promoted_again.set()

    def counted_job(name: str):
        async def job() -> None:
            calls[name] += 1

        return job

    monkeypatch.setattr(worker_main, "_promote_retrying", flaky_promote)
    monkeypatch.setattr(worker_main, "_reclaim_expired_tasks", counted_job("reclaim"))
    monkeypatch.setattr(worker_main, "_reap_orphan_runs", counted_job("reap"))
    monkeypatch.setattr(worker_main, "_recover_editorial_stages", counted_job("recover"))
    monkeypatch.setattr(worker_main, "_fail_stale_rss_runs", counted_job("rss_stale"))
    monkeypatch.setattr(
        worker_main,
        "_PURGE_JOBS",
        (("purge", counted_job("purge")),),
    )

    stop = asyncio.Event()
    maintenance = asyncio.create_task(worker_main._maintenance(stop))
    try:
        await asyncio.wait_for(promoted_again.wait(), timeout=2.0)
    finally:
        stop.set()
        await asyncio.wait_for(maintenance, timeout=2.0)

    assert calls["promote"] == 2, "失败后没有在同一维护协程内重试"
    assert calls["reclaim"] >= 1, "promote 失败后，同一轮的其他维护任务被跳过"
    assert calls["purge"] >= 1


async def test_serve_fails_fast_when_maintenance_task_exits(monkeypatch):
    """维护协程意外退出时，worker 必须交给编排层重启，而不是带病继续跑。"""
    stop = asyncio.Event()
    monkeypatch.setattr(settings, "worker_shutdown_grace", 0.01)

    async def crashing_maintenance(_stop: asyncio.Event) -> None:
        await asyncio.sleep(0)
        raise RuntimeError("maintenance loop crashed")

    async def idle_heartbeat(
        _worker_id: str, _agent: str | None, stop_event: asyncio.Event
    ) -> None:
        await stop_event.wait()

    async def idle_hotlist(stop_event: asyncio.Event) -> None:
        await stop_event.wait()

    async def fake_claim(**_kwargs: Any) -> None:
        await asyncio.sleep(60)

    async def noop_retire(_worker_id: str) -> None:
        return None

    monkeypatch.setattr(worker_main, "_maintenance", crashing_maintenance)
    monkeypatch.setattr(worker_main, "_heartbeat", idle_heartbeat)
    monkeypatch.setattr(worker_main, "_hotlist", idle_hotlist)
    monkeypatch.setattr(runner, "claim_and_run", fake_claim)
    monkeypatch.setattr(worker_main.heartbeat, "retire", noop_retire)

    with pytest.raises(RuntimeError, match="worker.maintenance"):
        await asyncio.wait_for(
            worker_main.serve(agent=None, stop=stop, poll_interval=0.01, concurrency=1),
            timeout=2.0,
        )


async def test_serve_does_not_treat_disabled_hotlist_as_crash(monkeypatch):
    """热榜调度关闭时 _hotlist 会正常返回，不能触发 fail-fast。"""
    stop = asyncio.Event()
    monkeypatch.setattr(settings, "hotlist_scheduler_enabled", False)
    monkeypatch.setattr(settings, "worker_shutdown_grace", 0.01)

    async def idle_heartbeat(
        _worker_id: str, _agent: str | None, stop_event: asyncio.Event
    ) -> None:
        await stop_event.wait()

    async def idle_maintenance(stop_event: asyncio.Event) -> None:
        await stop_event.wait()

    async def fake_claim(**_kwargs: Any) -> None:
        return None

    async def noop_retire(_worker_id: str) -> None:
        return None

    monkeypatch.setattr(worker_main, "_heartbeat", idle_heartbeat)
    monkeypatch.setattr(worker_main, "_maintenance", idle_maintenance)
    monkeypatch.setattr(runner, "claim_and_run", fake_claim)
    monkeypatch.setattr(worker_main.heartbeat, "retire", noop_retire)

    serving = asyncio.create_task(
        worker_main.serve(agent=None, stop=stop, poll_interval=0.01, concurrency=1)
    )
    await asyncio.sleep(0.05)
    assert not serving.done(), "关闭热榜调度的正常返回被误判成后台任务崩溃"
    stop.set()
    await asyncio.wait_for(serving, timeout=2.0)
