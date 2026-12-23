"""IP 叙事卡（v4）service：版本化读取 / 新增一版。"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.models.core import Workspace
from xing.models.ip_narrative import IpNarrativeVersion
from xing.schemas.ip_narrative import IpNarrativeCard, IpNarrativeVersionOut


async def get_current(session: AsyncSession, *, workspace_id: UUID) -> IpNarrativeVersion | None:
    """最新一版 IP 叙事卡（没有就是 None）。"""
    return await session.scalar(
        select(IpNarrativeVersion)
        .where(IpNarrativeVersion.workspace_id == workspace_id)
        .order_by(IpNarrativeVersion.version_number.desc())
        .limit(1)
    )


async def add_version(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    card: IpNarrativeCard,
    evidence: dict[str, Any] | None = None,
    change_summary: str | None = None,
    created_by: UUID | None = None,
) -> IpNarrativeVersion:
    """新增一版（不可变快照）：version_number = max + 1（锁 workspace 行防并发重号）。"""
    await session.execute(
        select(Workspace.id).where(Workspace.id == workspace_id).with_for_update()
    )
    current_max = await session.scalar(
        select(func.coalesce(func.max(IpNarrativeVersion.version_number), 0)).where(
            IpNarrativeVersion.workspace_id == workspace_id
        )
    )
    row = IpNarrativeVersion(
        workspace_id=workspace_id,
        version_number=int(current_max or 0) + 1,
        card=card.model_dump(),
        evidence=dict(evidence or {}),
        change_summary=change_summary,
        created_by=created_by,
    )
    session.add(row)
    await session.flush()
    await session.refresh(row)
    return row


def to_out(row: IpNarrativeVersion) -> IpNarrativeVersionOut:
    return IpNarrativeVersionOut(
        version_number=row.version_number,
        card=IpNarrativeCard.model_validate(row.card or {}),
        evidence=dict(row.evidence or {}),
        change_summary=row.change_summary,
        created_by=row.created_by,
        created_at=row.created_at,
    )


__all__ = ["add_version", "get_current", "to_out"]
