"""run 级工作记忆（``agent_run_notes``）的读写与渲染。

两张消费面共用这一个 service：

- 对话图 ``graphs.orchestrator`` 的 prepare 节点用 :func:`render_for_prompt`
  把笔记渲染成 prompt 里的一小段（按 指令 > 决策 > 缺口 > 其余 排序）；
- API（``agent_service.list_run_notes`` / ``add_run_note``）用 :func:`list_notes`
  / :func:`add_note`（GAP 去重、pinned、租户校验）。

原 ``agents/run_notes.py`` 已删，两套实现合并到这里。
"""

from __future__ import annotations

from uuid import UUID

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.errors import ApiError
from xing.models.runtime import AgentRun, AgentRunNote

log = structlog.get_logger(__name__)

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


KINDS: frozenset[str] = frozenset(
    {"FACT", "DECISION", "REJECTED", "GAP", "INSTRUCTION"}
)
MAX_CONTENT_CHARS = 4000
MAX_RENDER_CHARS = 500


def _check_kind(kind: str) -> str:
    if kind not in KINDS:
        raise ApiError(422, "INVALID_NOTE_KIND", f"未知的 run 笔记类型: {kind}")
    return kind


async def _require_run(
    session: AsyncSession, *, workspace_id: UUID, run_id: UUID
) -> AgentRun:
    run = await session.get(AgentRun, run_id)
    if run is None or run.workspace_id != workspace_id:
        raise ApiError(404, "AGENT_RUN_NOT_FOUND", "执行记录不存在")
    return run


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
    commit: bool = True,
) -> AgentRunNote:
    """写一条 run 笔记。``commit=False`` 时由调用方统一提交。"""
    _check_kind(kind)
    text = " ".join(content.split())
    if not text:
        raise ApiError(422, "EMPTY_NOTE", "笔记内容不能为空")
    if len(text) > MAX_CONTENT_CHARS:
        text = f"{text[:MAX_CONTENT_CHARS]}…"

    await _require_run(session, workspace_id=workspace_id, run_id=run_id)

    if kind == "GAP":
        existing = await session.scalar(
            select(AgentRunNote).where(
                AgentRunNote.workspace_id == workspace_id,
                AgentRunNote.run_id == run_id,
                AgentRunNote.kind == kind,
                AgentRunNote.content == text,
            )
        )
        if existing is not None:
            if pinned and not existing.pinned:
                existing.pinned = True
                if commit:
                    await session.commit()
            return existing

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
    if commit:
        await session.commit()
        await session.refresh(note)
    else:
        await session.flush()
    return note


async def list_notes(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    run_id: UUID,
    kinds: list[str] | None = None,
    limit: int = 50,
) -> list[AgentRunNote]:
    await _require_run(session, workspace_id=workspace_id, run_id=run_id)
    stmt = (
        select(AgentRunNote)
        .where(
            AgentRunNote.workspace_id == workspace_id,
            AgentRunNote.run_id == run_id,
        )
        .order_by(AgentRunNote.pinned.desc(), AgentRunNote.created_at.desc())
        .limit(limit)
    )
    if kinds:
        unknown = [kind for kind in kinds if kind not in KINDS]
        if unknown:
            raise ApiError(422, "INVALID_NOTE_KIND", f"未知的 run 笔记类型: {unknown[0]}")
        stmt = stmt.where(AgentRunNote.kind.in_(kinds))
    return list((await session.execute(stmt)).scalars().all())


def render_notes(notes: list[AgentRunNote]) -> str:
    """渲染成 prompt 里的一小段。为空时返回空串，不制造空标签。"""
    if not notes:
        return ""
    lines: list[str] = []
    for note in notes:
        body = " ".join(note.content.split())
        if len(body) > MAX_RENDER_CHARS:
            body = f"{body[:MAX_RENDER_CHARS]}…"
        ref = f" ref={note.ref_id}" if note.ref_id is not None else ""
        pin = " [pinned]" if note.pinned else ""
        lines.append(f"- [{note.kind}]{pin} {body}{ref}")
    return "\n".join(lines)


def note_to_dict(note: AgentRunNote) -> dict[str, object]:
    return {
        "id": str(note.id),
        "run_id": str(note.run_id),
        "kind": note.kind,
        "content": note.content,
        "ref_id": str(note.ref_id) if note.ref_id is not None else None,
        "pinned": note.pinned,
        "created_by": str(note.created_by) if note.created_by is not None else None,
        "created_at": note.created_at.isoformat(),
    }


__all__ = [
    "KINDS",
    "add_note",
    "list_notes",
    "note_to_dict",
    "render_for_prompt",
    "render_notes",
]
