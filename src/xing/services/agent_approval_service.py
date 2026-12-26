"""Agent 审批单：图里 ``interrupt()`` 的落库与结单（规范 §12 / E2）。

一张单对应一次被挂起的写工具调用。两条硬要求：

1. **建单幂等** —— 图在中断点恢复时会**重放整个节点**，所以「建 PENDING 单」
   必须可以被执行两次而不产生两张单（``agent_approvals_one_pending_per_run``
   部分唯一索引兜底）。
2. **结单幂等** —— 恢复后节点继续往下走，把状态改成 APPROVED / REJECTED；
   重复调用不会把已有结论改回去。
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from xing.models.runtime import AgentApproval


async def open_pending(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    run_id: UUID,
    thread_id: str,
    payload: dict[str, Any],
) -> UUID:
    """保证这个 run 有一张 PENDING 单，返回它的 id（重放时返回同一张）。"""
    existing = await session.scalar(
        select(AgentApproval.id).where(
            AgentApproval.run_id == run_id, AgentApproval.status == "PENDING"
        )
    )
    if existing is not None:
        return existing
    row = AgentApproval(
        workspace_id=workspace_id,
        run_id=run_id,
        thread_id=thread_id,
        payload=payload,
    )
    try:
        async with session.begin_nested():
            session.add(row)
            await session.flush()
    except IntegrityError:
        # 并发重放：另一条路径先建了。回滚到 savepoint 后取那一张。
        again = await session.scalar(
            select(AgentApproval.id).where(
                AgentApproval.run_id == run_id, AgentApproval.status == "PENDING"
            )
        )
        if again is None:
            raise
        return again
    await session.refresh(row)
    return row.id


async def decide(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    run_id: UUID,
    approved: bool,
    user_id: UUID | None = None,
) -> AgentApproval | None:
    """把 PENDING 单结掉。没有待批单（已结过）时返回 None，不改已有结论。"""
    row = await session.scalar(
        select(AgentApproval).where(
            AgentApproval.workspace_id == workspace_id,
            AgentApproval.run_id == run_id,
            AgentApproval.status == "PENDING",
        )
    )
    if row is None:
        return None
    row.status = "APPROVED" if approved else "REJECTED"
    row.decided_by = user_id
    row.decided_at = datetime.now(UTC)
    await session.flush()
    return row


async def latest_for_run(
    session: AsyncSession, *, workspace_id: UUID, run_id: UUID
) -> AgentApproval | None:
    return await session.scalar(
        select(AgentApproval)
        .where(AgentApproval.workspace_id == workspace_id, AgentApproval.run_id == run_id)
        .order_by(AgentApproval.created_at.desc())
        .limit(1)
    )


__all__ = ["decide", "latest_for_run", "open_pending"]
