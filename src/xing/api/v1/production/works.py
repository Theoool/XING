"""作品聚合与事件流。

作品不是第四张业务表：它是 editorial_run + topic + content 的聚合视图。
这里提供三件事：

- 列表：一次返回作品标题、阶段、进度、下一步，避免前端 runs + N 次 topic；
- 详情：一次返回 run/topic/content/gate；
- 事件流：阶段级 SSE，先把「现在走到哪」实时推给前端，token 流后续再接。

SSE 由写入方在事务提交后发布 Redis Pub/Sub 失效通知；每个连接只在收到
信号时用短会话重算一次快照，其余时间仅发送 heartbeat，并以低频兜底重算
防止通知丢失。连接本身不再按秒轮询数据库。
"""

from __future__ import annotations

import contextlib
import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update

from xing.api.deps import ContentWrite, WorkspaceCtx, WorkspaceDb
from xing.core import realtime
from xing.core.errors import ApiError
from xing.db.session import SessionLocal, bind_rls
from xing.models.content import Content
from xing.models.editorial import EditorialRunStatus
from xing.models.event import ExternalEvent
from xing.models.task import Task, TaskStatus
from xing.models.topic import Topic
from xing.services import content_service, editorial_service, topic_service

router = APIRouter(prefix="/workspaces/{workspace_id}/works", tags=["works"])


class WorkCancelIn(BaseModel):
    reason: str | None = Field(default=None, max_length=500)


def _progress(run) -> float:
    if run.status == "PASSED" or run.stage == "done":
        return 1.0
    if run.stage == "human":
        return 0.88
    if run.stage in ("review", "revise"):
        return 0.68
    if run.stage == "draft":
        return 0.42
    return 0.18


def _next_label(run) -> str:
    if run.status == "PASSED" or run.stage == "done":
        return "查看成稿"
    if run.status == "WAITING_HUMAN":
        return "去终审"
    if run.status == "FAILED":
        return "处理失败"
    if run.status == "CANCELLED":
        return "重新开始"
    if run.stage == "research":
        return "查看调研"
    if run.stage == "draft":
        return "查看写作"
    if run.stage in ("review", "revise"):
        return "查看评审"
    return "继续创作"


def _run_payload(run) -> dict:
    return {
        "id": str(run.id),
        "origin": run.origin,
        "stage": run.stage,
        "stage_label": {
            "research": "研究取证",
            "draft": "写作",
            "review": "评审",
            "revise": "修订",
            "human": "人工终审",
            "done": "完成",
        }.get(run.stage, run.stage),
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


def _sse(event: str, payload: dict) -> str:
    data = json.dumps(payload, ensure_ascii=False, default=str)
    return f"event: {event}\ndata: {data}\n\n"


@router.get("", summary="作品列表（聚合）")
async def list_works(workspace_id: UUID, session: WorkspaceDb) -> list[dict]:
    runs = await editorial_service.list_runs(session, workspace_id=workspace_id, limit=100)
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


@router.get("/{work_id}", summary="作品详情（聚合）")
async def get_work(workspace_id: UUID, work_id: UUID, session: WorkspaceDb) -> dict:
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
    gate = None
    if state.gate.name and state.gate.name != "无门禁":
        gate = {
            "name": state.gate.name,
            "passed": state.gate.passed,
            "blocking": state.gate.blocking,
            "repairable": state.gate.repairable,
            "summary": state.gate.summary,
            "findings": [finding.as_dict() for finding in state.gate.findings],
        }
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


@router.post("/{work_id}/cancel", summary="中断作品")
async def cancel_work(
    workspace_id: UUID,
    work_id: UUID,
    payload: WorkCancelIn,
    session: WorkspaceDb,
    ctx: ContentWrite,
) -> dict:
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
                error={"reason": payload.reason or "用户中断创作", "cancelled_by": "user"},
            )
        )
    state = dict(run.state or {})
    state["cancelled_at"] = datetime.now(UTC).isoformat()
    state["cancelled_by"] = str(ctx.user_id)
    state["cancel_reason"] = payload.reason or "用户中断创作"
    run.state = state
    run.status = EditorialRunStatus.CANCELLED
    run.updated_at = func.now()
    await session.commit()
    await session.refresh(run)
    await realtime.notify_run_changed(workspace_id, run.id, topic_id=run.topic_id)
    return _run_payload(run)


@router.post("/{work_id}/restart", summary="重新开始作品")
async def restart_work(
    workspace_id: UUID,
    work_id: UUID,
    session: WorkspaceDb,
    ctx: ContentWrite,
) -> dict:
    run = await editorial_service.get_run(session, workspace_id=workspace_id, run_id=work_id)
    if run.status != EditorialRunStatus.CANCELLED:
        raise ApiError(409, "WORK_NOT_CANCELLED", "只有已中断的作品可以重新开始")
    if run.topic_id is None:
        raise ApiError(422, "WORK_TOPIC_MISSING", "这条作品没有选题，无法重新开始")
    new_run, _decision, _task_id = await editorial_service.create_run(
        session,
        workspace_id=workspace_id,
        user_id=ctx.user_id,
        topic_id=run.topic_id,
        content_id=None,
        max_chars=(run.state or {}).get("max_chars"),
    )
    return await get_work(workspace_id, new_run.id, session)


@router.get("/{work_id}/events", summary="作品事件流（SSE）")
async def stream_work(workspace_id: UUID, work_id: UUID, ctx: WorkspaceCtx) -> StreamingResponse:
    async def events() -> AsyncIterator[str]:
        last_signature = None
        async with contextlib.aclosing(
            realtime.watch(workspace_id, work_id=str(work_id))
        ) as signals:
            async for signal in signals:
                if signal == "heartbeat":
                    yield "event: heartbeat\ndata: {}\n\n"
                    continue
                try:
                    async with SessionLocal() as session:
                        await bind_rls(session, user_id=ctx.user_id, workspace_id=workspace_id)
                        run = await editorial_service.get_run(
                            session, workspace_id=workspace_id, run_id=work_id
                        )
                        state, decision, cost = await editorial_service.describe(session, run)
                        gate = None
                        if state.gate.name and state.gate.name != "无门禁":
                            gate = {
                                "name": state.gate.name,
                                "passed": state.gate.passed,
                                "blocking": state.gate.blocking,
                                "repairable": state.gate.repairable,
                                "summary": state.gate.summary,
                                "findings": [
                                    finding.as_dict() for finding in state.gate.findings
                                ],
                            }
                        payload = {
                            **_run_payload(run),
                            "reason": decision.reason,
                            "next_action": decision.action,
                            "next_action_label": decision.label,
                            "cost_total": cost,
                            "gate": gate,
                        }
                except Exception as exc:  # noqa: BLE001 - 流里的错误也是事件
                    yield _sse("error", {"message": str(exc)[:500]})
                    return

                signature = (run.stage, run.status, decision.action, run.updated_at)
                if last_signature is None:
                    yield _sse("snapshot", payload)
                elif signature != last_signature:
                    yield _sse("stage", payload)
                last_signature = signature
                if run.status == "PASSED":
                    yield _sse("done", payload)
                    return

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
