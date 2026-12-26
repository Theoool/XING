"""作品聚合视图服务：editorial_run + topic + content 的聚合、中断与重启。

``api/v1/production/works.py`` 只保留 HTTP 参数校验与 SSE 帧格式；
读模型与写库都在这里完成，返回可直接 JSON 序列化的 dict。
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core import realtime
from xing.core.errors import ApiError
from xing.db.session import SessionLocal, bind_rls
from xing.editorial.presentation import next_label, progress, stage_label
from xing.models.content import Content
from xing.models.editorial import EditorialRunStatus
from xing.models.event import ExternalEvent
from xing.models.task import Task, TaskStatus
from xing.models.topic import Topic
from xing.services import content_service, editorial_service, topic_service


def _progress(run) -> float:
    return progress(status=run.status, stage=run.stage)


def _next_label(run) -> str:
    return next_label(status=run.status, stage=run.stage)


def _run_payload(run) -> dict[str, Any]:
    return {
        "id": str(run.id),
        "origin": run.origin,
        "stage": run.stage,
        "stage_label": stage_label(run.stage),
        "status": run.status,
        "attempt": run.attempt,
        "max_rounds": run.max_rounds,
        "max_chars": (run.state or {}).get("max_chars"),
        "topic_id": str(run.topic_id) if run.topic_id else None,
        "content_id": str(run.content_id) if run.content_id else None,
        "progress": _progress(run),
        "next_label": _next_label(run),
        "updated_at": run.updated_at.isoformat() if run.updated_at else None,
    }


def _gate_payload(state) -> dict[str, Any] | None:
    if not state.gate.name or state.gate.name == "无门禁":
        return None
    return {
        "name": state.gate.name,
        "passed": state.gate.passed,
        "blocking": state.gate.blocking,
        "repairable": state.gate.repairable,
        "summary": state.gate.summary,
        "findings": [finding.as_dict() for finding in state.gate.findings],
    }


async def list_works(
    session: AsyncSession, *, workspace_id: UUID, limit: int = 100
) -> list[dict[str, Any]]:
    runs = await editorial_service.list_runs(session, workspace_id=workspace_id, limit=limit)
    topic_ids = {run.topic_id for run in runs if run.topic_id}
    content_ids = {run.content_id for run in runs if run.content_id}
    topics = {
        row.id: row
        for row in (
            await session.execute(select(Topic).where(Topic.id.in_(topic_ids)))
        ).scalars()
    } if topic_ids else {}
    contents = {
        row.id: row
        for row in (
            await session.execute(select(Content).where(Content.id.in_(content_ids)))
        ).scalars()
    } if content_ids else {}
    rows: list[dict[str, Any]] = []
    for run in runs:
        topic = topics.get(run.topic_id) if run.topic_id is not None else None
        content = contents.get(run.content_id) if run.content_id is not None else None
        rows.append(
            {
                **_run_payload(run),
                "topic_title": topic.title if topic is not None else None,
                "content_title": content.title if content is not None else None,
            }
        )
    return rows


async def get_work_detail(
    session: AsyncSession, *, workspace_id: UUID, work_id: UUID
) -> dict[str, Any]:
    run = await editorial_service.get_run(session, workspace_id=workspace_id, run_id=work_id)
    state, decision, cost = await editorial_service.describe(session, run)
    tasks = await editorial_service.run_tasks(session, run)
    topic = (
        await topic_service.get_topic(
            session, workspace_id=workspace_id, topic_id=run.topic_id
        )
        if run.topic_id
        else None
    )
    resolved_content_id = await editorial_service.resolve_content_id(session, run)
    content = (
        await content_service.get_content(
            session, workspace_id=workspace_id, content_id=resolved_content_id
        )
        if resolved_content_id
        else None
    )
    source_lead = None
    if topic is not None and topic.seed_event_id is not None:
        event = await session.scalar(
            select(ExternalEvent).where(
                ExternalEvent.id == topic.seed_event_id,
                ExternalEvent.workspace_id == workspace_id,
            )
        )
        if event is not None:
            source_lead = {
                "id": str(event.id),
                "title": event.title,
                "summary": event.summary,
                "url": event.url,
                "source_type": event.source_type,
                "source_published_at": event.source_published_at.isoformat()
                if event.source_published_at
                else None,
            }
    gate = _gate_payload(state)
    run_payload = _run_payload(run)
    if resolved_content_id is not None:
        run_payload["content_id"] = str(resolved_content_id)
    return {
        "run": {
            **run_payload,
            "reason": decision.reason,
            "next_action": decision.action,
            "next_action_label": decision.label,
            "cost_total": cost,
            "gate": gate,
            "tasks": [
                {"id": str(task.id), "task_type": task.task_type, "status": task.status}
                for task in tasks
            ],
            "topic_title": topic.title if topic else None,
            "content_title": content.title if content else None,
        },
        "topic": topic.model_dump(mode="json") if topic else None,
        "source_lead": source_lead,
        "content": content.model_dump(mode="json") if content else None,
    }


async def cancel_work(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    work_id: UUID,
    reason: str | None,
    user_id: UUID,
) -> dict[str, Any]:
    """中断一条作品，保留已生成内容。

    中断不是放弃选题：选题仍然是 SELECTED，之后可以 restart 重新开一条作品。
    """
    run = await editorial_service.get_run(session, workspace_id=workspace_id, run_id=work_id)
    if run.status not in (EditorialRunStatus.RUNNING, EditorialRunStatus.WAITING_HUMAN):
        raise ApiError(409, "WORK_NOT_CANCELLABLE", "作品当前状态不能中断")
    tasks = await editorial_service.run_tasks(session, run)
    active_ids = [task.id for task in tasks if task.status in TaskStatus.CANCELLABLE]
    if active_ids:
        await session.execute(
            update(Task)
            .where(Task.id.in_(active_ids))
            .values(
                status=TaskStatus.CANCELLED,
                completed_at=func.now(),
                error={"reason": reason or "用户中断创作", "cancelled_by": "user"},
            )
        )
    state = dict(run.state or {})
    state["cancelled_at"] = datetime.now(UTC).isoformat()
    state["cancelled_by"] = str(user_id)
    state["cancel_reason"] = reason or "用户中断创作"
    run.state = state
    run.status = EditorialRunStatus.CANCELLED
    run.updated_at = func.now()
    await session.flush()
    await session.refresh(run)
    await realtime.notify_run_changed(workspace_id, run.id, topic_id=run.topic_id)
    return _run_payload(run)


async def restart_work(
    session: AsyncSession, *, workspace_id: UUID, work_id: UUID, user_id: UUID
) -> dict[str, Any]:
    run = await editorial_service.get_run(session, workspace_id=workspace_id, run_id=work_id)
    if run.status != EditorialRunStatus.CANCELLED:
        raise ApiError(409, "WORK_NOT_CANCELLED", "只有已中断的作品可以重新开始")
    if run.topic_id is None:
        raise ApiError(422, "WORK_TOPIC_MISSING", "这条作品没有选题，无法重新开始")
    new_run, _decision, _task_id = await editorial_service.create_run(
        session,
        workspace_id=workspace_id,
        user_id=user_id,
        topic_id=run.topic_id,
        content_id=None,
        max_chars=(run.state or {}).get("max_chars"),
    )
    return await get_work_detail(session, workspace_id=workspace_id, work_id=new_run.id)


async def work_snapshot(
    workspace_id: UUID, *, user_id: UUID, work_id: UUID
) -> tuple[dict[str, Any], tuple[Any, ...], bool]:
    """SSE 用的一次快照：独立短会话重算，返回 ``(payload, signature, done)``。"""
    async with SessionLocal() as session:
        await bind_rls(session, user_id=user_id, workspace_id=workspace_id)
        run = await editorial_service.get_run(session, workspace_id=workspace_id, run_id=work_id)
        state, decision, cost = await editorial_service.describe(session, run)
        payload = {
            **_run_payload(run),
            "reason": decision.reason,
            "next_action": decision.action,
            "next_action_label": decision.label,
            "cost_total": cost,
            "gate": _gate_payload(state),
        }
        signature = (run.stage, run.status, decision.action, run.updated_at)
        done = run.status == "PASSED"
    return payload, signature, done
