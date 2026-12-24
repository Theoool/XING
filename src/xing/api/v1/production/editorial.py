"""Editorial runs：一篇作品走到哪、下一步做什么。"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter

from xing.api.deps import ContentWrite, CurrentUserId, WorkspaceDb
from xing.editorial import control
from xing.editorial.registry import STAGES
from xing.editorial.state import EditorialState
from xing.models.editorial import EditorialRun
from xing.schemas.editorial import (
    EditorialAdvanceOut,
    EditorialRunCreate,
    EditorialRunOut,
    GateFindingOut,
    GateOut,
    RunTaskOut,
)
from xing.services import editorial_service

router = APIRouter(prefix="/workspaces/{workspace_id}/editorial", tags=["editorial"])


def _to_out(
    run: EditorialRun,
    state: EditorialState,
    decision: control.Decision,
    tasks: list,
    cost: float,
) -> EditorialRunOut:
    spec = STAGES.get(run.stage)
    gate = None
    if state.gate.name and state.gate.name != "无门禁":
        gate = GateOut(
            name=state.gate.name,
            passed=state.gate.passed,
            blocking=state.gate.blocking,
            repairable=state.gate.repairable,
            summary=state.gate.summary,
            findings=[
                GateFindingOut(code=item.code, severity=item.severity, detail=item.detail)
                for item in state.gate.findings
            ],
        )
    return EditorialRunOut(
        id=run.id,
        origin=run.origin,
        stage=run.stage,
        stage_label=spec.label if spec else run.stage,
        status=run.status,
        attempt=run.attempt,
        max_rounds=run.max_rounds,
        max_chars=(run.state or {}).get("max_chars"),
        content_type=(run.state or {}).get("content_type"),
        topic_id=run.topic_id,
        content_id=run.content_id,
        next_action=decision.action,
        next_action_label=decision.label,
        reason=decision.reason,
        gate=gate,
        tasks=[
            RunTaskOut(id=task.id, task_type=task.task_type, status=task.status)
            for task in tasks
        ],
        cost_total=cost,
        updated_at=run.updated_at,
    )


async def _out(session, run: EditorialRun) -> EditorialRunOut:
    state, decision, cost = await editorial_service.describe(session, run)
    tasks = await editorial_service.run_tasks(session, run)
    return _to_out(run, state, decision, tasks, cost)


@router.post("/runs", response_model=EditorialAdvanceOut, status_code=201, summary="开一条流程")
async def create_run(
    workspace_id: UUID,
    payload: EditorialRunCreate,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: ContentWrite,
) -> EditorialAdvanceOut:
    run, decision, task_id = await editorial_service.create_run(
        session,
        workspace_id=workspace_id,
        user_id=user_id,
        topic_id=payload.topic_id,
        content_id=payload.content_id,
        max_chars=payload.max_chars,
        content_type=payload.content_type,
    )
    return EditorialAdvanceOut(
        run=await _out(session, run), action=decision.action, task_id=task_id
    )


@router.get("/runs", response_model=list[EditorialRunOut], summary="流程列表")
async def list_runs(
    workspace_id: UUID,
    session: WorkspaceDb,
    _: ContentWrite,
) -> list[EditorialRunOut]:
    runs = await editorial_service.list_runs(session, workspace_id=workspace_id)
    return [await _out(session, run) for run in runs]


@router.get("/runs/{run_id}", response_model=EditorialRunOut, summary="流程详情")
async def get_run(
    workspace_id: UUID,
    run_id: UUID,
    session: WorkspaceDb,
    _: ContentWrite,
) -> EditorialRunOut:
    run = await editorial_service.get_run(session, workspace_id=workspace_id, run_id=run_id)
    return await _out(session, run)


@router.post(
    "/runs/{run_id}/advance",
    response_model=EditorialAdvanceOut,
    summary="执行下一步建议",
)
async def advance(
    workspace_id: UUID,
    run_id: UUID,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: ContentWrite,
) -> EditorialAdvanceOut:
    run, decision, task_id = await editorial_service.advance(
        session, workspace_id=workspace_id, user_id=user_id, run_id=run_id
    )
    return EditorialAdvanceOut(
        run=await _out(session, run), action=decision.action, task_id=task_id
    )
