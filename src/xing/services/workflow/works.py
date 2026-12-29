"""Cohesive slice of workflow_service: works."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.errors import ApiError
from xing.models.content import Approval, Content, ContentVersion
from xing.models.decision import Decision, DecisionType
from xing.models.editorial import EditorialRun, EditorialRunStatus
from xing.models.task import Task, TaskStatus
from xing.models.topic import Topic, TopicStatus
from xing.schemas.workflow import (
    WorkflowAction,
    WorkflowArtifacts,
    WorkflowCandidate,
    WorkflowGate,
    WorkflowSnapshot,
    WorkflowStatus,
    WorkflowStep,
)
from xing.services import (
    chain_service,
    editorial_service,
)
from xing.services.workflow.common import (
    _STAGE_TASK_TYPE,
    _STEP_LABELS,
    _TASK_TO_STEP,
    _action,
    _allowed_actions,
    _error_message,
    _latest_task_of,
    _max_dt,
    _plain_step,
    _progress,
    _task_cost_map,
    _task_step,
    make_ref,
    parse_ref,
)
from xing.services.workflow.discovery import (
    _discovery_snapshot,
    _latest_approval,
    _latest_run_for_topic,
)


async def _load_content_and_version(
    session: AsyncSession, *, workspace_id: UUID, content_id: UUID | None
) -> tuple[Content | None, ContentVersion | None]:
    if content_id is None:
        return None, None
    content = await session.scalar(
        select(Content).where(
            Content.id == content_id,
            Content.workspace_id == workspace_id,
            Content.deleted_at.is_(None),
        )
    )
    if content is None:
        return None, None
    version = await session.scalar(
        select(ContentVersion).where(
            ContentVersion.workspace_id == workspace_id,
            ContentVersion.content_id == content.id,
            ContentVersion.version_number == content.current_version_number,
        )
    )
    return content, version


def _approval_payload(approval: Approval | None) -> dict[str, Any] | None:
    if approval is None:
        return None
    return {
        "id": str(approval.id),
        "status": approval.status,
        "comment": approval.comment,
        "reviewer_id": str(approval.reviewer_id) if approval.reviewer_id else None,
        "decided_at": approval.decided_at.isoformat() if approval.decided_at else None,
        "created_at": approval.created_at.isoformat(),
    }


def _decision_payload(decision: Decision | None) -> dict[str, Any] | None:
    if decision is None:
        return None
    return {
        "id": str(decision.id),
        "decision_type": decision.decision_type,
        "status": decision.status,
        "selected_option": decision.selected_option,
        "rationale": decision.rationale,
        "score": float(decision.score) if decision.score is not None else None,
        "decided_by": str(decision.decided_by) if decision.decided_by else None,
        "decided_at": decision.decided_at.isoformat() if decision.decided_at else None,
        "created_at": decision.created_at.isoformat(),
    }


async def _latest_topic_decision(
    session: AsyncSession, *, workspace_id: UUID, topic_id: UUID | None
) -> Decision | None:
    if topic_id is None:
        return None
    return await session.scalar(
        select(Decision)
        .where(
            Decision.workspace_id == workspace_id,
            Decision.topic_id == topic_id,
            Decision.decision_type == DecisionType.TOPIC_SELECTION,
        )
        .order_by(Decision.created_at.desc(), Decision.id.desc())
        .limit(1)
    )


def _stage_task_summary(task: Task, key: str) -> str:
    status = _TASK_TO_STEP.get(task.status, "PENDING")
    if status == "RUNNING":
        return {
            "research": "正在检索材料、抽取证据并建立事实基线",
            "draft": "正在按简报写作",
            "review": "正在评审稿件",
            "revise": "正在修订稿件",
        }.get(key, "正在执行")
    if status == "WAITING":
        return "排队等待执行"
    if status == "RETRYING":
        return "模型调用失败，正在自动重试"
    if status == "FAILED":
        return _error_message(task)
    if status == "CANCELLED":
        return "任务已取消"
    if status != "DONE":
        return "尚未开始"
    out = task.output or {}
    if key == "research":
        parts: list[str] = []
        if out.get("doc_count") is not None:
            parts.append(f"检索 {out.get('doc_count')} 篇材料")
        if out.get("evidence_count") is not None:
            parts.append(f"整理 {out.get('evidence_count')} 条证据")
        return "，".join(parts) or "研究取证完成"
    if key == "draft":
        return "初稿已完成"
    if key == "review":
        verdict = str(out.get("verdict") or "").upper()
        score = out.get("score")
        raw_issues = out.get("issues")
        issue_count = len(raw_issues) if isinstance(raw_issues, list) else 0
        if verdict == "PASS":
            return f"评审通过（{score} 分）" if score is not None else "评审通过"
        if verdict in ("FAIL", "REVISE"):
            return (
                f"评审未通过（{score} 分，{issue_count} 条问题）"
                if score is not None
                else f"评审未通过（{issue_count} 条问题）"
            )
        return "评审完成"
    if key == "revise":
        return "修订完成"
    return "已完成"


def _find_failed_step_task(run: EditorialRun, tasks: Sequence[Task]) -> Task | None:
    """当前阶段失败/取消的最新任务。用于决定是否提供 retry_stage。"""
    if run.stage in ("human", "done"):
        return None
    task_type = _STAGE_TASK_TYPE.get(run.stage)
    if task_type is None:
        return None
    for task in reversed(tasks):
        if task.task_type == task_type and task.status in (TaskStatus.FAILED, TaskStatus.CANCELLED):
            return task
    return None


async def _work_snapshot(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    run_id: UUID,
    role: str,
    kind: str = "PRODUCTION",
    workflow_id_override: str | None = None,
) -> WorkflowSnapshot:
    run = await editorial_service.get_run(session, workspace_id=workspace_id, run_id=run_id)
    state, decision, editorial_cost = await editorial_service.describe(session, run)
    tasks = await editorial_service.run_tasks(session, run)
    content_id = await editorial_service.resolve_content_id(session, run)
    topic = (
        await session.scalar(
            select(Topic).where(Topic.id == run.topic_id, Topic.workspace_id == workspace_id)
        )
        if run.topic_id is not None
        else None
    )

    prelude_steps: list[WorkflowStep] = []
    candidates: list[WorkflowCandidate] = []
    prelude_cost = 0.0
    discovery_started_at: datetime | None = None
    if topic is not None and topic.seed_task_id is not None:
        discovery = await _discovery_snapshot(
            session,
            workspace_id=workspace_id,
            seed_task_id=topic.seed_task_id,
            role=role,
        )
        prelude_steps = list(discovery.steps)
        candidates = list(discovery.artifacts.candidates)
        prelude_cost = float(discovery.cost_total or 0.0)
        discovery_started_at = discovery.started_at

    content, version = await _load_content_and_version(
        session, workspace_id=workspace_id, content_id=content_id
    )
    approval = await _latest_approval(session, workspace_id=workspace_id, content_id=content_id)

    task_ids = [task.id for task in tasks]
    cost_map = await _task_cost_map(session, workspace_id=workspace_id, task_ids=task_ids)

    research_task = await _latest_task_of(tasks, ("deepen_topic",))
    draft_task = await _latest_task_of(tasks, ("write_content",))
    review_task = await _latest_task_of(tasks, ("review_content",))
    rewrite_task = await _latest_task_of(tasks, ("rewrite_content",))

    is_content_origin = run.origin == "CONTENT"
    planned = ["review", "human"] if is_content_origin else ["research", "draft", "review", "human"]
    if is_content_origin:
        stage_index = {"review": 0, "revise": 0, "human": 1, "done": 2}.get(run.stage, 0)
    else:
        stage_index = {
            "research": 0,
            "draft": 1,
            "review": 2,
            "revise": 2,
            "human": 3,
            "done": 4,
        }.get(run.stage, 0)

    def _content_chars() -> int | None:
        if version is not None and isinstance(version.extra_metadata, dict):
            raw = version.extra_metadata.get("char_count")
            if isinstance(raw, int | float):
                return int(raw)
        if version is not None and version.body:
            return len("".join(version.body.split()))
        return None

    def _task_for_step(step_key: str) -> Task | None:
        if step_key == "research":
            return research_task
        if step_key == "draft":
            return draft_task
        if step_key == "review":
            if run.stage == "revise":
                return rewrite_task or review_task
            return review_task
        return None

    production_steps: list[WorkflowStep] = []
    for index, step_key in enumerate(planned):
        task = _task_for_step(step_key)
        if step_key == "human":
            if run.status == EditorialRunStatus.PASSED or run.stage == "done":
                summary = (
                    "人工终审通过"
                    if (approval is not None and approval.status == "APPROVED")
                    or run.status == EditorialRunStatus.PASSED
                    else "流程已完成"
                )
                production_steps.append(_plain_step("human", "DONE", summary))
            elif run.stage == "human":
                production_steps.append(_plain_step("human", "WAITING", "等待你终审"))
            elif approval is not None and approval.status == "REJECTED":
                production_steps.append(
                    _plain_step(
                        "human",
                        "PENDING",
                        f"已驳回，等待修订：{approval.comment or '需要修订'}",
                    )
                )
            else:
                production_steps.append(_plain_step("human", "PENDING", "尚未进入终审"))
            continue

        if run.status == EditorialRunStatus.PASSED or run.stage == "done" or index < stage_index:
            if step_key == "draft":
                chars = _content_chars()
                summary = f"初稿完成，共 {chars} 字" if chars else "初稿已完成"
                production_steps.append(
                    _task_step(
                        "draft",
                        draft_task,
                        summary=summary,
                        cost_map=cost_map,
                        status_override="DONE",
                    )
                )
            elif step_key == "review":
                summary = (
                    _stage_task_summary(review_task, "review")
                    if review_task is not None
                    else "评审完成"
                )
                production_steps.append(
                    _task_step(
                        "review",
                        review_task,
                        summary=summary,
                        cost_map=cost_map,
                        status_override="DONE",
                    )
                )
            else:
                summary = (
                    _stage_task_summary(research_task, "research")
                    if research_task is not None
                    else "研究取证完成"
                )
                production_steps.append(
                    _task_step(
                        "research",
                        research_task,
                        summary=summary,
                        cost_map=cost_map,
                        status_override="DONE",
                    )
                )
            continue

        if index > stage_index:
            production_steps.append(_plain_step(step_key, "PENDING", "尚未开始"))
            continue

        # index == stage_index：当前阶段
        if run.stage == "revise" and step_key == "review":
            summary = (
                f"第 {run.attempt} 轮修订：{_stage_task_summary(rewrite_task, 'revise')}"
                if rewrite_task is not None
                else f"正在进行第 {run.attempt} 轮修订"
            )
            production_steps.append(
                _task_step(
                    "review",
                    rewrite_task or review_task,
                    summary=summary,
                    cost_map=cost_map,
                    retryable=True,
                    attempt=run.attempt,
                )
            )
            continue

        if run.stage == "draft" and step_key == "draft":
            draft_summary: str | None = None
            if draft_task is not None and draft_task.status == TaskStatus.SUCCEEDED:
                chars = _content_chars()
                draft_summary = f"初稿完成，共 {chars} 字" if chars else "初稿已完成"
            production_steps.append(
                _task_step(
                    "draft",
                    draft_task,
                    summary=draft_summary,
                    cost_map=cost_map,
                    retryable=True,
                )
            )
        else:
            current_summary = _stage_task_summary(task, step_key) if task is not None else None
            production_steps.append(
                _task_step(
                    step_key,
                    task,
                    summary=current_summary,
                    cost_map=cost_map,
                    retryable=True,
                )
            )

    # 门禁未过 / 任务失败导致停在非 human 阶段：当前步骤明确标成 FAILED，
    # 不能继续装作「在运行」。
    if run.status == EditorialRunStatus.WAITING_HUMAN and run.stage != "human":
        target_key = "review" if run.stage in ("review", "revise") else run.stage
        for i, step in enumerate(production_steps):
            if step.key == target_key:
                reason = (
                    state.gate.summary
                    if not state.gate.passed and state.gate.summary
                    else decision.reason
                )
                production_steps[i] = step.model_copy(
                    update={
                        "status": "FAILED",
                        "summary": reason or "需要人工处理",
                        "error": {"code": decision.action, "message": reason or "需要人工处理"},
                    }
                )
                break

    steps = [*prelude_steps, *production_steps]

    if run.status == EditorialRunStatus.PASSED or run.stage == "done":
        status: WorkflowStatus = "DONE"
        summary = f"已完成：{content.title}" if content is not None else "流程已完成"
    elif run.status == EditorialRunStatus.CANCELLED:
        status = "CANCELLED"
        summary = "工作流已中断，可以重新开始"
    elif run.status == EditorialRunStatus.FAILED:
        status = "FAILED"
        summary = decision.reason or "工作流失败"
    elif run.status == EditorialRunStatus.WAITING_HUMAN and run.stage == "human":
        status = "WAITING_HUMAN"
        summary = "评审已完成，等待人工终审"
    elif run.status == EditorialRunStatus.WAITING_HUMAN:
        status = "WAITING_HUMAN"
        summary = decision.reason or "需要人工处理"
    else:
        status = "RUNNING"
        summary = {
            "research": "正在研究取证，搜集材料与证据",
            "draft": "研究完成，正在写作",
            "review": "正在评审稿件",
            "revise": f"正在进行第 {run.attempt} 轮修订",
            "human": "等待人工终审",
        }.get(run.stage, "正在执行")

    retry_task = _find_failed_step_task(run, tasks)
    actions: list[WorkflowAction] = []
    gate: WorkflowGate | None = None

    if run.status == EditorialRunStatus.CANCELLED:
        if run.topic_id is not None or run.content_id is not None:
            actions = [_action("restart", "重新开始", "primary")]
    elif run.status == EditorialRunStatus.PASSED or run.stage == "done":
        actions = []
    elif run.status == EditorialRunStatus.WAITING_HUMAN and run.stage == "human":
        actions = [
            _action("approve", "通过终审", "primary", requires_input=["comment"]),
            _action("request_revision", "驳回并修订", "danger", requires_input=["comment"]),
            _action("cancel", "中断工作流", "secondary", requires_input=["reason"]),
        ]
        gate = WorkflowGate(
            type="HUMAN_REVIEW",
            title="等待人工终审",
            description="评审已通过，请查看稿件并决定通过或驳回修订。",
            actions=_allowed_actions(actions, role),
        )
    elif run.status == EditorialRunStatus.WAITING_HUMAN:
        actions = []
        if retry_task is not None:
            actions.append(_action("retry_stage", "重试当前步骤", "primary"))
        actions.append(_action("cancel", "中断工作流", "secondary", requires_input=["reason"]))
        gate = WorkflowGate(
            type="ATTENTION_REQUIRED",
            title="需要处理",
            description=decision.reason or state.gate.summary or "当前阶段需要人工处理",
            blocking_reason=(
                str((retry_task.error or {}).get("code") or "TASK_FAILED")
                if retry_task is not None and isinstance(retry_task.error, dict)
                else decision.action
            ),
            actions=_allowed_actions(actions, role),
        )
    else:
        actions = [_action("cancel", "中断工作流", "secondary", requires_input=["reason"])]

    allowed = list(gate.actions) if gate is not None else _allowed_actions(actions, role)

    editorial_updated = _max_dt(
        run.updated_at,
        *(task.updated_at for task in tasks),
        approval.decided_at if approval is not None else None,
    )
    return WorkflowSnapshot(
        workflow_id=workflow_id_override or make_ref("work", run.id),
        kind=kind,  # type: ignore[arg-type]
        title=(
            topic.title
            if topic is not None
            else (content.title if content is not None else f"作品 {run.id}")
        ),
        status=status,
        phase=run.stage,
        summary=summary,
        progress=_progress(steps),
        steps=steps,
        gate=gate,
        allowed_actions=allowed,
        artifacts=WorkflowArtifacts(
            candidates=candidates,
            topic_id=run.topic_id,
            content_id=content_id,
            editorial_run_id=run.id,
            content_type=(run.state or {}).get("content_type"),
        ),
        cost_total=round(float(editorial_cost or 0.0) + prelude_cost, 4),
        started_at=discovery_started_at or run.created_at,
        updated_at=editorial_updated,
    )


def _legacy_step_summary(key: str, status: str) -> str:
    if status == "RUNNING":
        return {
            "research": "正在检索材料、抽取证据",
            "draft": "正在写作",
            "review": "正在评审稿件",
        }.get(key, "正在执行")
    if status == "WAITING":
        return "排队等待执行"
    if status == "DONE":
        return {
            "expand": "展开完成",
            "opinion": "舆论检测完成",
            "score": "评分完成",
            "select": "已选定",
            "research": "研究取证完成",
            "draft": "初稿已完成",
            "review": "评审完成",
        }.get(key, "已完成")
    if status == "FAILED":
        return "任务失败"
    if status == "CANCELLED":
        return "任务已取消"
    return "尚未开始"


def _chain_status_to_workflow(status: str) -> str:
    return "WAITING" if status == "QUEUED" else status


async def _legacy_topic_snapshot(
    session: AsyncSession, *, workspace_id: UUID, topic_id: UUID, role: str
) -> WorkflowSnapshot:
    topic = await session.scalar(
        select(Topic).where(Topic.id == topic_id, Topic.workspace_id == workspace_id)
    )
    if topic is None:
        raise ApiError(404, "WORKFLOW_NOT_FOUND", "工作流不存在")

    latest_run = await _latest_run_for_topic(session, workspace_id=workspace_id, topic_id=topic_id)
    if latest_run is not None:
        return await _work_snapshot(
            session,
            workspace_id=workspace_id,
            run_id=latest_run.id,
            role=role,
            kind="LEGACY_TOPIC",
            workflow_id_override=make_ref("topic", topic_id),
        )

    chain = await chain_service.get_status(session, workspace_id=workspace_id, topic_id=topic_id)
    chain_by_key = {step.key: step for step in chain.steps}
    steps: list[WorkflowStep] = []

    discovery: WorkflowSnapshot | None = None
    candidates: list[WorkflowCandidate] = []
    started_at = topic.discovered_at
    prelude_cost = 0.0
    if topic.seed_task_id is not None:
        discovery = await _discovery_snapshot(
            session, workspace_id=workspace_id, seed_task_id=topic.seed_task_id, role=role
        )
        steps.extend(discovery.steps)
        candidates = list(discovery.artifacts.candidates)
        started_at = discovery.started_at
        prelude_cost = float(discovery.cost_total or 0.0)
    else:
        for key in ("expand", "opinion", "score", "select"):
            old = chain_by_key.get(key)
            if old is None:
                continue
            steps.append(
                WorkflowStep(
                    key=key,
                    label=old.label or _STEP_LABELS[key],
                    status=_chain_status_to_workflow(old.status),  # type: ignore[arg-type]
                    summary=_legacy_step_summary(key, old.status),
                    task_id=old.task_id,
                    retryable=old.retryable,
                    inspectable=old.task_id is not None,
                    error=old.error,
                )
            )

    prod_map = (("research", "deepen"), ("draft", "write"), ("review", "review"))
    task_ids: list[UUID] = []
    for new_key, old_key in prod_map:
        old = chain_by_key.get(old_key)
        if old is None:
            steps.append(_plain_step(new_key, "PENDING", "尚未开始"))
            continue
        if old.task_id is not None:
            task_ids.append(old.task_id)
        steps.append(
            WorkflowStep(
                key=new_key,
                label=_STEP_LABELS[new_key],
                status=_chain_status_to_workflow(old.status),  # type: ignore[arg-type]
                summary=_legacy_step_summary(new_key, old.status),
                task_id=old.task_id,
                retryable=old.retryable,
                inspectable=old.task_id is not None,
                error=old.error,
            )
        )

    cost_map = await _task_cost_map(session, workspace_id=workspace_id, task_ids=task_ids)
    for step in steps:
        if step.task_id is not None and step.task_id in cost_map:
            step.cost = cost_map[step.task_id]

    status: WorkflowStatus
    if chain.phase == "DONE":
        status = "DONE"
    elif chain.phase == "REJECTED" or topic.status == TopicStatus.REJECTED:
        status = "REJECTED"
    elif chain.phase == "FAILED":
        status = "FAILED"
    elif topic.status == TopicStatus.SELECTED or chain.phase == "AWAITING_SELECTION":
        status = "WAITING_HUMAN" if chain.can_select else "RUNNING"
    else:
        status = "RUNNING"

    actions: list[WorkflowAction] = []
    gate: WorkflowGate | None = None
    if status == "FAILED":
        actions = [_action("retry_stage", "重试当前步骤", "primary")]
        gate = WorkflowGate(
            type="ATTENTION_REQUIRED",
            title="这一步失败了",
            description="旧选题链失败，可以重试对应的失败步骤。",
            blocking_reason="CHAIN_FAILED",
            actions=_allowed_actions(actions, role),
        )
    elif chain.can_select and topic.status in TopicStatus.SELECTABLE:
        actions = [
            _action("select_topic", "选定并开始创作", "primary", requires_input=["topic_id"]),
            _action("reject_topic", "放弃候选", "secondary", requires_input=["topic_id", "reason"]),
        ]
        gate = WorkflowGate(
            type="TOPIC_SELECTION",
            title="请选定选题",
            description=chain.select_blocked_detail or "候选已完成检测，可以进入创作。",
            actions=_allowed_actions(actions, role),
        )

    allowed = list(gate.actions) if gate is not None else _allowed_actions(actions, role)
    summary = {
        "DONE": "流程已完成",
        "FAILED": "工作流失败",
        "REJECTED": "候选已放弃",
    }.get(
        status,
        "等待选定"
        if gate is not None and gate.type == "TOPIC_SELECTION"
        else f"正在处理：{topic.title}",
    )

    return WorkflowSnapshot(
        workflow_id=make_ref("topic", topic_id),
        kind="LEGACY_TOPIC",
        title=topic.title,
        status=status,
        phase=str(chain.phase).lower(),
        summary=summary,
        progress=_progress(steps),
        steps=steps,
        gate=gate,
        allowed_actions=allowed,
        artifacts=WorkflowArtifacts(
            candidates=candidates,
            topic_id=topic_id,
            content_id=chain.content_id,
        ),
        cost_total=round(prelude_cost + sum(cost_map.values()), 4),
        started_at=discovery.started_at if discovery is not None else started_at,
        updated_at=_max_dt(topic.updated_at, *(step.completed_at for step in steps)),
    )


async def get_snapshot(
    session: AsyncSession, *, workspace_id: UUID, workflow_ref: str, role: str
) -> WorkflowSnapshot:
    kind, entity_id = parse_ref(workflow_ref)
    if kind == "seed":
        return await _discovery_snapshot(
            session, workspace_id=workspace_id, seed_task_id=entity_id, role=role
        )
    if kind == "work":
        return await _work_snapshot(session, workspace_id=workspace_id, run_id=entity_id, role=role)
    if kind == "topic":
        # 有 editorial run 的选题直接给生产快照 —— ``topic_`` 旧入口只在还没
        # 进入 editorial 流程（历史七环数据）时才走 LEGACY_TOPIC 投影。
        run = await _latest_run_for_topic(session, workspace_id=workspace_id, topic_id=entity_id)
        if run is not None and run.status != EditorialRunStatus.CANCELLED:
            return await _work_snapshot(
                session, workspace_id=workspace_id, run_id=run.id, role=role
            )
    return await _legacy_topic_snapshot(
        session, workspace_id=workspace_id, topic_id=entity_id, role=role
    )
