"""run 级工作记忆的读写（图的版本）。

与 ``agents/run_notes.py`` 同表同语义；差别只在**不 import 旧运行时**：
图节点（``graphs.orchestrator``）只经 service 拿渲染好的文本，用来回喂 prompt。
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.models.runtime import AgentRunNote

#: 单条笔记渲染进 prompt 的最大长度。
MAX_RENDER_CHARS = 500

#: 回喂顺序：人写的指令最优先，其次决策，再是缺口与其余。
_KIND_ORDER = {"INSTRUCTION": 0, "DECISION": 1, "GAP": 2, "REJECTED": 3, "FACT": 4}


async def render_for_prompt(
    session: AsyncSession, *, workspace_id: UUID, run_id: UUID, limit: int = 12
) -> str:
    """把这次 run 的笔记渲染成 prompt 里的一小段。没有笔记时返回空串。"""
    rows = (
        (
            await session.execute(
                select(AgentRunNote)
                .where(
                    AgentRunNote.workspace_id == workspace_id,
                    AgentRunNote.run_id == run_id,
                )
                .order_by(AgentRunNote.created_at.asc())
                .limit(200)
            )
        )
        .scalars()
        .all()
    )
    if not rows:
        return ""
    picked = sorted(rows, key=lambda row: (_KIND_ORDER.get(row.kind, 9), row.created_at))[:limit]
    lines = [
        f"- [{row.kind}] {row.content[:MAX_RENDER_CHARS]}{'（钉住）' if row.pinned else ''}"
        for row in picked
    ]
    return "\n".join(lines)


async def add_note(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    run_id: UUID,
    kind: str,
    content: str,
    ref_id: UUID | None = None,
    pinned: bool = False,
    created_by: UUID | None = None,
) -> AgentRunNote:
    """写一条笔记并提交。``GAP`` 去重（同 run 同内容不再重复写）。"""
    text = " ".join(content.split())[:4000]
    if kind == "GAP":
        exists = await session.scalar(
            select(AgentRunNote.id).where(
                AgentRunNote.workspace_id == workspace_id,
                AgentRunNote.run_id == run_id,
                AgentRunNote.kind == "GAP",
                AgentRunNote.content == text,
            )
        )
        if exists is not None:
            row = await session.get(AgentRunNote, exists)
            assert row is not None
            return row
    note = AgentRunNote(
        workspace_id=workspace_id,
        run_id=run_id,
        kind=kind,
        content=text,
        ref_id=ref_id,
        pinned=pinned,
        created_by=created_by,
    )
    session.add(note)
    await session.commit()
    await session.refresh(note)
    return note


__all__ = ["add_note", "render_for_prompt"]
