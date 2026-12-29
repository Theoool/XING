"""Cohesive slice of workflow_service: actions."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.authz import Perm
from xing.core.errors import ApiError
from xing.models.editorial import EditorialRun, EditorialRunStatus
from xing.models.task import Task, TaskStatus
from xing.models.topic import Topic, TopicStatus
from xing.schemas.task import TaskCreate
from xing.schemas.workflow import (
    WorkflowActionOut,
    WorkflowActionRequest,
    WorkflowCreate,
    WorkflowStepDetail,
)
from xing.services import (
    chain_service,
    content_service,
    editorial_service,
    task_service,
    topic_service,
    trace_service,
)
from xing.services.hotlist_candidates import resolve_hotlist_event
from xing.services.workflow.common import _require_permission, make_ref, parse_ref
from xing.services.workflow.discovery import (
    _discovery_snapshot,
    _latest_approval,
    _latest_run_for_topic,
)
from xing.services.workflow.works import (
    _approval_payload,
    _decision_payload,
    _find_failed_step_task,
    _latest_topic_decision,
    _legacy_topic_snapshot,
    _load_content_and_version,
    _work_snapshot,
    get_snapshot,
)


async def create_discovery(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    role: str,
    payload: WorkflowCreate,
) -> WorkflowActionOut:
    _require_permission(role, Perm.TOPIC_WRITE)
    # 任务 input 落 JSONB：UUID 等非 JSON 原生类型必须先转成字符串/ISO 时间。
    task_input = payload.model_dump(mode="json", exclude_none=True)
    if payload.seed_type == "event" and payload.event_id is not None:
        # 发现页可能把公共热榜条目作为虚拟 event_id 传进来：先幂等落成当前
        # workspace 的真实 external_event，任务后续才能按外键查标题与证据。
        resolved = await resolve_hotlist_event(
            session, workspace_id=workspace_id, event_id=payload.event_id
        )
        if resolved is not None:
            task_input["event_id"] = str(resolved.id)
    task = await task_service.create_task(
        session,
        workspace_id=workspace_id,
        created_by=user_id,
        payload=TaskCreate(
            task_type="expand_topics",
            priority=10,
            input=task_input,
            assigned_agent="expander",
        ),
    )
    workflow_ref = make_ref("seed", task.id)
    snapshot = await get_snapshot(
        session, workspace_id=workspace_id, workflow_ref=workflow_ref, role=role
    )
    return WorkflowActionOut(
        workflow_id=workflow_ref,
        snapshot=snapshot,
        message="已开始展开选题",
    )


async def _select_topic_action(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    role: str,
    workflow_ref: str,
    payload: WorkflowActionRequest,
) -> WorkflowActionOut:
    _require_permission(role, Perm.TOPIC_WRITE)
    _require_permission(role, Perm.CONTENT_WRITE)
    if payload.topic_id is None:
        raise ApiError(422, "TOPIC_REQUIRED", "选定动作需要 topic_id")

    kind, root_id = parse_ref(workflow_ref)
    if kind == "work":
        raise ApiError(409, "ACTION_NOT_SUPPORTED", "该工作流已经进入制作阶段")
    topic = await session.scalar(
        select(Topic).where(
            Topic.id == payload.topic_id,
            Topic.workspace_id == workspace_id,
        )
    )
    if topic is None:
        raise ApiError(404, "TOPIC_NOT_FOUND", "选题不存在")
    if kind == "seed" and topic.seed_task_id != root_id:
        raise ApiError(409, "TOPIC_NOT_IN_WORKFLOW", "这条选题不属于当前工作流")
    if kind == "topic" and topic.id != root_id:
        raise ApiError(409, "TOPIC_NOT_IN_WORKFLOW", "这条选题不属于当前工作流")

    if topic.status in TopicStatus.SELECTABLE:
        await topic_service.select_topic(
            session,
            workspace_id=workspace_id,
            topic_id=topic.id,
            user_id=user_id,
            selected_option=topic.title,
            rationale=payload.rationale,
            enqueue_chain=False,
        )
    elif topic.status not in (TopicStatus.SELECTED, TopicStatus.USED):
        raise ApiError(409, "TOPIC_NOT_SELECTABLE", "这个选题当前不能选定")

    run = await _latest_run_for_topic(session, workspace_id=workspace_id, topic_id=topic.id)
    if run is None or run.status == EditorialRunStatus.CANCELLED:
        run, _decision, _task_id = await editorial_service.create_run(
            session,
            workspace_id=workspace_id,
            user_id=user_id,
            topic_id=topic.id,
            content_id=None,
            max_chars=payload.max_chars,
            content_type=payload.content_type,
        )

    workflow_id = make_ref("work", run.id)
    snapshot = await _work_snapshot(session, workspace_id=workspace_id, run_id=run.id, role=role)
    return WorkflowActionOut(
        workflow_id=workflow_id,
        redirect_workflow_id=workflow_id,
        snapshot=snapshot,
        message="已选定选题，开始创作",
    )


async def _reject_topic_action(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    role: str,
    workflow_ref: str,
    payload: WorkflowActionRequest,
) -> WorkflowActionOut:
    _require_permission(role, Perm.TOPIC_WRITE)
    if payload.topic_id is None:
        raise ApiError(422, "TOPIC_REQUIRED", "放弃动作需要 topic_id")
    kind, root_id = parse_ref(workflow_ref)
    if kind == "work":
        raise ApiError(409, "ACTION_NOT_SUPPORTED", "该工作流不支持放弃选题")
    topic = await session.scalar(
        select(Topic).where(Topic.id == payload.topic_id, Topic.workspace_id == workspace_id)
    )
    if topic is None:
        raise ApiError(404, "TOPIC_NOT_FOUND", "选题不存在")
    if kind == "seed" and topic.seed_task_id != root_id:
        raise ApiError(409, "TOPIC_NOT_IN_WORKFLOW", "这条选题不属于当前工作流")
    if kind == "topic" and topic.id != root_id:
        raise ApiError(409, "TOPIC_NOT_IN_WORKFLOW", "这条选题不属于当前工作流")
    await topic_service.reject_topic(
        session,
        workspace_id=workspace_id,
        topic_id=topic.id,
        user_id=user_id,
        reason=payload.reason or payload.rationale,
    )
    snapshot = await get_snapshot(
        session, workspace_id=workspace_id, workflow_ref=workflow_ref, role=role
    )
    return WorkflowActionOut(workflow_id=workflow_ref, snapshot=snapshot, message="已放弃候选")


async def _maybe_run_for_ref(
    session: AsyncSession, *, workspace_id: UUID, workflow_ref: str
) -> EditorialRun | None:
    kind, entity_id = parse_ref(workflow_ref)
    if kind == "work":
        return await editorial_service.get_run(session, workspace_id=workspace_id, run_id=entity_id)
    if kind == "topic":
        return await _latest_run_for_topic(session, workspace_id=workspace_id, topic_id=entity_id)
    return None


async def _run_for_work_ref(
    session: AsyncSession, *, workspace_id: UUID, workflow_ref: str
) -> EditorialRun:
    run = await _maybe_run_for_ref(session, workspace_id=workspace_id, workflow_ref=workflow_ref)
    if run is None:
        raise ApiError(409, "ACTION_NOT_SUPPORTED", "只有作品工作流支持该动作")
    return run


async def _legacy_failed_step(
    session: AsyncSession, *, workspace_id: UUID, topic_id: UUID
) -> str | None:
    chain = await chain_service.get_status(session, workspace_id=workspace_id, topic_id=topic_id)
    for step in chain.steps:
        if step.status in ("FAILED", "CANCELLED") and step.key in ("deepen", "write", "review"):
            return {"deepen": "research", "write": "draft", "review": "review"}[step.key]
    return chain.failed_step


async def _discovery_failed_task(
    session: AsyncSession, *, workspace_id: UUID, seed_task_id: UUID
) -> Task | None:
    seed = await session.scalar(
        select(Task).where(Task.id == seed_task_id, Task.workspace_id == workspace_id)
    )
    if seed is None:
        return None
    candidates = [seed]
    rows = list(
        (
            await session.execute(
                select(Task).where(
                    Task.workspace_id == workspace_id,
                    Task.dedup_key.in_([f"{seed_task_id}:opinion", f"{seed_task_id}:score"]),
                )
            )
        )
        .scalars()
        .all()
    )
    by_key = {row.dedup_key: row for row in rows if row.dedup_key}
    candidates.extend(
        item
        for item in (
            by_key.get(f"{seed_task_id}:opinion"),
            by_key.get(f"{seed_task_id}:score"),
        )
        if item is not None
    )
    for task in candidates:
        if task.status in (TaskStatus.FAILED, TaskStatus.CANCELLED):
            return task
    return None


async def perform_action(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    role: str,
    workflow_ref: str,
    payload: WorkflowActionRequest,
) -> WorkflowActionOut:
    action = payload.action
    if action == "select_topic":
        return await _select_topic_action(
            session,
            workspace_id=workspace_id,
            user_id=user_id,
            role=role,
            workflow_ref=workflow_ref,
            payload=payload,
        )
    if action == "reject_topic":
        return await _reject_topic_action(
            session,
            workspace_id=workspace_id,
            user_id=user_id,
            role=role,
            workflow_ref=workflow_ref,
            payload=payload,
        )

    if action in ("approve", "request_revision"):
        _require_permission(role, Perm.CONTENT_APPROVE)
        run = await _run_for_work_ref(session, workspace_id=workspace_id, workflow_ref=workflow_ref)
        if run.status == EditorialRunStatus.PASSED and action == "approve":
            snapshot = await get_snapshot(
                session, workspace_id=workspace_id, workflow_ref=workflow_ref, role=role
            )
            return WorkflowActionOut(
                workflow_id=workflow_ref, snapshot=snapshot, message="终审已通过"
            )
        if run.status != EditorialRunStatus.WAITING_HUMAN or run.stage != "human":
            raise ApiError(409, "WORKFLOW_NOT_WAITING_HUMAN", "当前工作流不在人工终审阶段")
        content_id = await editorial_service.resolve_content_id(session, run)
        if content_id is None:
            raise ApiError(409, "CONTENT_NOT_READY", "还没有可终审的稿件")
        if action == "approve":
            await content_service.approve_content(
                session,
                workspace_id=workspace_id,
                content_id=content_id,
                user_id=user_id,
                comment=payload.comment,
            )
            await editorial_service.advance(
                session, workspace_id=workspace_id, user_id=user_id, run_id=run.id
            )
            message = "已通过终审"
        else:
            comment = (payload.comment or "").strip()
            if not comment:
                raise ApiError(422, "COMMENT_REQUIRED", "驳回修订需要填写修改意见")
            await content_service.reject_content(
                session,
                workspace_id=workspace_id,
                content_id=content_id,
                user_id=user_id,
                comment=comment,
            )
            await editorial_service.advance(
                session, workspace_id=workspace_id, user_id=user_id, run_id=run.id
            )
            message = "已驳回，进入修订"
        snapshot = await get_snapshot(
            session, workspace_id=workspace_id, workflow_ref=workflow_ref, role=role
        )
        return WorkflowActionOut(workflow_id=workflow_ref, snapshot=snapshot, message=message)

    if action == "retry_stage":
        _require_permission(role, Perm.CONTENT_WRITE)
        kind, entity_id = parse_ref(workflow_ref)
        if kind == "seed":
            failed = await _discovery_failed_task(
                session, workspace_id=workspace_id, seed_task_id=entity_id
            )
            if failed is None:
                raise ApiError(409, "STEP_NOT_RETRYABLE", "当前没有可重试的失败任务")
            await task_service.retry_task(
                session,
                workspace_id=workspace_id,
                task_id=failed.id,
                user_id=user_id,
                reason=payload.reason or "用户从工作流页面重试",
            )
            snapshot = await _discovery_snapshot(
                session, workspace_id=workspace_id, seed_task_id=entity_id, role=role
            )
            return WorkflowActionOut(
                workflow_id=workflow_ref, snapshot=snapshot, message="已重新排入当前步骤"
            )
        run_probe = await _maybe_run_for_ref(
            session, workspace_id=workspace_id, workflow_ref=workflow_ref
        )
        if run_probe is not None:
            run = await editorial_service.get_run(
                session, workspace_id=workspace_id, run_id=run_probe.id
            )
            tasks = await editorial_service.run_tasks(session, run)
            failed = _find_failed_step_task(run, tasks)
            if failed is None:
                raise ApiError(409, "STEP_NOT_RETRYABLE", "当前没有可重试的失败任务")
            await task_service.retry_task(
                session,
                workspace_id=workspace_id,
                task_id=failed.id,
                user_id=user_id,
                reason=payload.reason or "用户从工作流页面重试",
            )
            # retry_task 会 commit；把 run 从 WAITING_HUMAN 拉回 RUNNING，
            # worker 成功收尾时才会触发 auto_advance。
            run = await editorial_service.get_run(
                session, workspace_id=workspace_id, run_id=entity_id
            )
            if run.status == EditorialRunStatus.WAITING_HUMAN:
                run.status = EditorialRunStatus.RUNNING
                run.updated_at = func.now()
                await session.flush()
                await session.refresh(run)
            snapshot = await get_snapshot(
                session, workspace_id=workspace_id, workflow_ref=workflow_ref, role=role
            )
            return WorkflowActionOut(
                workflow_id=workflow_ref, snapshot=snapshot, message="已重新排入当前步骤"
            )
        if kind == "topic":
            topic = await session.scalar(
                select(Topic).where(Topic.id == entity_id, Topic.workspace_id == workspace_id)
            )
            if topic is None:
                raise ApiError(404, "TOPIC_NOT_FOUND", "选题不存在")
            step_key = payload.step or await _legacy_failed_step(
                session, workspace_id=workspace_id, topic_id=entity_id
            )
            mapping = {
                "research": "deepen",
                "draft": "write",
                "review": "review",
                "deepen": "deepen",
                "write": "write",
            }
            retry_step_name = mapping.get(step_key or "")
            if retry_step_name is None:
                raise ApiError(409, "STEP_NOT_RETRYABLE", "当前没有可重试的失败步骤")
            await chain_service.retry_step(
                session,
                workspace_id=workspace_id,
                topic_id=entity_id,
                step=retry_step_name,  # type: ignore[arg-type]
                user_id=user_id,
            )
            snapshot = await _legacy_topic_snapshot(
                session, workspace_id=workspace_id, topic_id=entity_id, role=role
            )
            return WorkflowActionOut(
                workflow_id=workflow_ref, snapshot=snapshot, message="已重新排入失败环节"
            )
        raise ApiError(409, "ACTION_NOT_SUPPORTED", "该工作流不支持重试")

    if action in ("cancel", "restart"):
        _require_permission(role, Perm.CONTENT_WRITE)
        run = await _run_for_work_ref(session, workspace_id=workspace_id, workflow_ref=workflow_ref)
        if action == "cancel":
            if run.status not in (EditorialRunStatus.RUNNING, EditorialRunStatus.WAITING_HUMAN):
                raise ApiError(409, "WORKFLOW_NOT_CANCELLABLE", "工作流当前状态不能中断")
            tasks = await editorial_service.run_tasks(session, run)
            active_ids = [task.id for task in tasks if task.status in TaskStatus.CANCELLABLE]
            if active_ids:
                await session.execute(
                    update(Task)
                    .where(Task.id.in_(active_ids), Task.workspace_id == workspace_id)
                    .values(
                        status=TaskStatus.CANCELLED,
                        completed_at=func.now(),
                        error={
                            "reason": payload.reason or "用户中断工作流",
                            "cancelled_by": "user",
                        },
                    )
                )
            state = dict(run.state or {})
            state["cancelled_by"] = str(user_id)
            state["cancel_reason"] = payload.reason or "用户中断工作流"
            run.state = state
            run.status = EditorialRunStatus.CANCELLED
            run.updated_at = func.now()
            await session.flush()
            await session.refresh(run)
            snapshot = await get_snapshot(
                session, workspace_id=workspace_id, workflow_ref=workflow_ref, role=role
            )
            return WorkflowActionOut(
                workflow_id=workflow_ref, snapshot=snapshot, message="工作流已中断"
            )
        if run.status != EditorialRunStatus.CANCELLED:
            raise ApiError(409, "WORKFLOW_NOT_CANCELLED", "只有已中断的工作流可以重新开始")
        if run.topic_id is None and run.content_id is None:
            raise ApiError(422, "WORKFLOW_SOURCE_MISSING", "这条工作流没有可重启的来源")
        new_run, _decision, _task_id = await editorial_service.create_run(
            session,
            workspace_id=workspace_id,
            user_id=user_id,
            topic_id=run.topic_id,
            content_id=None if run.topic_id is not None else run.content_id,
            max_chars=(run.state or {}).get("max_chars"),
            content_type=(run.state or {}).get("content_type"),
        )
        new_ref = make_ref("work", new_run.id)
        snapshot = await _work_snapshot(
            session, workspace_id=workspace_id, run_id=new_run.id, role=role
        )
        return WorkflowActionOut(
            workflow_id=new_ref,
            redirect_workflow_id=new_ref,
            snapshot=snapshot,
            message="已重新开始工作流",
        )

    raise ApiError(422, "UNKNOWN_ACTION", "未知的工作流动作")


async def get_step_detail(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    workflow_ref: str,
    step_key: str,
    role: str,
) -> WorkflowStepDetail:
    snapshot = await get_snapshot(
        session, workspace_id=workspace_id, workflow_ref=workflow_ref, role=role
    )
    step = next((item for item in snapshot.steps if item.key == step_key), None)
    if step is None:
        raise ApiError(404, "WORKFLOW_STEP_NOT_FOUND", "工作流步骤不存在")
    detail = WorkflowStepDetail(
        workflow_id=workflow_ref,
        step=step,
        summary=step.summary,
    )

    if step.task_id is not None:
        try:
            detail.trace = await trace_service.task_trace(
                session, workspace_id=workspace_id, task_id=step.task_id
            )
        except ApiError:
            detail.trace = None

    content_id = snapshot.artifacts.content_id
    if content_id is not None and step_key in ("draft", "review", "human"):
        content, version = await _load_content_and_version(
            session, workspace_id=workspace_id, content_id=content_id
        )
        if content is not None and version is not None:
            metadata = dict(version.extra_metadata or {})
            detail.result = {
                "content_id": str(content.id),
                "title": version.title,
                "content_type": content.content_type,
                "status": content.status,
                "version_number": version.version_number,
                "char_count": metadata.get("char_count")
                if metadata.get("char_count") is not None
                else len("".join(version.body.split())),
                "brief_doc": metadata.get("brief_doc"),
                "body": version.body,
            }
            detail.checks = {"grounding": metadata.get("grounding") or {}}
            raw_context = metadata.get("context")
            detail.context = raw_context if isinstance(raw_context, dict) else None

    if step_key == "select":
        topic_decision = await _latest_topic_decision(
            session, workspace_id=workspace_id, topic_id=snapshot.artifacts.topic_id
        )
        detail.decision = _decision_payload(topic_decision)

    if step_key == "human":
        approval = await _latest_approval(session, workspace_id=workspace_id, content_id=content_id)
        detail.approval = _approval_payload(approval)

    run = await _maybe_run_for_ref(session, workspace_id=workspace_id, workflow_ref=workflow_ref)
    if run is not None:
        state, run_decision, cost = await editorial_service.describe(session, run)
        detail.checks["gate"] = {
            "name": state.gate.name,
            "passed": state.gate.passed,
            "blocking": state.gate.blocking,
            "summary": state.gate.summary,
            "findings": [finding.as_dict() for finding in state.gate.findings],
        }
        detail.checks["workflow"] = {
            "stage": run.stage,
            "status": run.status,
            "attempt": run.attempt,
            "max_rounds": run.max_rounds,
            "next_action": run_decision.action,
            "next_action_label": run_decision.label,
            "reason": run_decision.reason,
            "cost_total": cost,
        }
    return detail
