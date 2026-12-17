"""Cohesive slice of workflow_service: discovery."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.errors import ApiError
from xing.models.content import Approval, ApprovalStage
from xing.models.editorial import EditorialRun
from xing.models.event import ExternalEvent
from xing.models.task import Task, TaskStatus
from xing.models.topic import Topic, TopicStatus
from xing.schemas.workflow import (
    WorkflowAction,
    WorkflowArtifacts,
    WorkflowCandidate,
    WorkflowGate,
    WorkflowSnapshot,
    WorkflowStatus,
)
from xing.services import (
    topic_gate,
)
from xing.services.workflow.common import (
    _STEP_LABELS,
    _TASK_TO_STEP,
    _action,
    _allowed_actions,
    _error_message,
    _max_dt,
    _plain_step,
    _progress,
    _task_cost_map,
    _task_step,
    make_ref,
)


def _expand_summary(task: Task) -> str:
    status = _TASK_TO_STEP.get(task.status, "PENDING")
    if status == "RUNNING":
        return "正在检索材料并抽取舆论立场"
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
    parts: list[str] = []
    if out.get("doc_count") is not None:
        parts.append(f"搜到 {out.get('doc_count')} 篇材料")
    if out.get("stance_count") is not None:
        parts.append(f"抽出 {out.get('stance_count')} 条立场")
    count = out.get("count")
    if count is None and isinstance(out.get("topic_ids"), list):
        count = len(out["topic_ids"])
    if count:
        parts.append(f"生成 {count} 个候选")
    return "，".join(parts) or "展开完成"


def _opinion_summary(task: Task) -> str:
    status = _TASK_TO_STEP.get(task.status, "PENDING")
    if status == "RUNNING":
        return "正在检测候选切面是否建立在真实舆论上"
    if status == "WAITING":
        return "排队等待执行"
    if status == "RETRYING":
        return "模型调用失败，正在自动重试"
    if status == "FAILED":
        return _error_message(task)
    if status == "CANCELLED":
        return "任务已取消"
    if status != "DONE":
        return "等待展开完成"
    out = task.output or {}
    checked = int(out.get("checked") or 0)
    kept = int(out.get("kept") or 0)
    rejected = out.get("rejected")
    rejected_n = len(rejected) if isinstance(rejected, list) else 0
    if checked == 0:
        return "没有可检测的候选"
    return f"检测 {checked} 个候选：保留 {kept} 个，拒绝 {rejected_n} 个"


def _score_summary(task: Task) -> str:
    status = _TASK_TO_STEP.get(task.status, "PENDING")
    if status == "RUNNING":
        return "正在按战略相关度与内容潜力评分"
    if status == "WAITING":
        return "排队等待执行"
    if status == "RETRYING":
        return "模型调用失败，正在自动重试"
    if status == "FAILED":
        return _error_message(task)
    if status == "CANCELLED":
        return "任务已取消"
    if status != "DONE":
        return "等待舆论检测完成"
    out = task.output or {}
    scored = int(out.get("scored") or 0)
    recommended = out.get("recommended")
    rec_n = len(recommended) if isinstance(recommended, list) else 0
    return f"完成 {scored} 个候选评分，推荐 {rec_n} 个"


def _candidate_from_topic(topic: Topic, *, opinion_failed: bool) -> WorkflowCandidate:
    brief = topic.brief if isinstance(topic.brief, dict) else {}
    facts = topic_gate.brief_facts(brief)
    raw_opinion = brief.get("opinion")
    opinion: dict[str, Any] = raw_opinion if isinstance(raw_opinion, dict) else {}
    reason_code = topic_gate.hard_block(
        status=topic.status,
        verdict=facts.verdict,
        opinion_failed=opinion_failed,
    )
    reason_text = opinion.get("reason")
    return WorkflowCandidate(
        id=topic.id,
        title=topic.title,
        status=topic.status,
        angle=str(brief.get("angle") or "") or None,
        audience=str(brief.get("audience") or "") or None,
        thesis=facts.thesis,
        verdict=facts.verdict,
        reason=str(reason_text) if reason_text else None,
        trend_score=float(topic.trend_score) if topic.trend_score is not None else None,
        relevance_score=float(topic.relevance_score) if topic.relevance_score is not None else None,
        potential_score=float(topic.potential_score) if topic.potential_score is not None else None,
        recommended=topic.status == TopicStatus.RECOMMENDED,
        stance_count=facts.stance_count,
        evidence_count=facts.evidence_count,
        can_select=reason_code is None,
        blocked_reason=reason_code,
        blocked_detail=topic_gate.detail(reason_code),
        gaps=topic_gate.soft_gaps(facts),
    )


async def _seed_title(session: AsyncSession, seed_task: Task) -> str:
    raw = seed_task.input or {}
    if raw.get("seed_type") == "event" and raw.get("event_id"):
        try:
            event_id = UUID(str(raw["event_id"]))
        except ValueError:
            event_id = None
        if event_id is not None:
            title = await session.scalar(
                select(ExternalEvent.title).where(
                    ExternalEvent.id == event_id,
                    ExternalEvent.workspace_id == seed_task.workspace_id,
                )
            )
            if title:
                return str(title)[:120]
        return "事件选题工作流"
    direction = str(raw.get("direction") or "").strip()
    return direction[:120] if direction else "新的选题工作流"


async def _latest_run_for_topic(
    session: AsyncSession, *, workspace_id: UUID, topic_id: UUID
) -> EditorialRun | None:
    return await session.scalar(
        select(EditorialRun)
        .where(
            EditorialRun.workspace_id == workspace_id,
            EditorialRun.topic_id == topic_id,
        )
        .order_by(EditorialRun.updated_at.desc(), EditorialRun.id.desc())
        .limit(1)
    )


async def _latest_approval(
    session: AsyncSession, *, workspace_id: UUID, content_id: UUID | None
) -> Approval | None:
    if content_id is None:
        return None
    return await session.scalar(
        select(Approval)
        .where(
            Approval.workspace_id == workspace_id,
            Approval.content_id == content_id,
            Approval.stage == ApprovalStage.CONTENT,
        )
        .order_by(Approval.created_at.desc(), Approval.id.desc())
        .limit(1)
    )


async def _discovery_snapshot(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    seed_task_id: UUID,
    role: str,
) -> WorkflowSnapshot:
    seed_task = await session.scalar(
        select(Task).where(Task.id == seed_task_id, Task.workspace_id == workspace_id)
    )
    if seed_task is None:
        raise ApiError(404, "WORKFLOW_NOT_FOUND", "工作流不存在")

    keys = [f"{seed_task_id}:opinion", f"{seed_task_id}:score"]
    task_rows = list(
        (
            await session.execute(
                select(Task).where(
                    Task.workspace_id == workspace_id,
                    Task.dedup_key.in_(keys),
                )
            )
        )
        .scalars()
        .all()
    )
    by_key = {row.dedup_key: row for row in task_rows if row.dedup_key}
    opinion_task = by_key.get(f"{seed_task_id}:opinion")
    score_task = by_key.get(f"{seed_task_id}:score")

    topics = list(
        (
            await session.execute(
                select(Topic)
                .where(
                    Topic.workspace_id == workspace_id,
                    Topic.seed_task_id == seed_task_id,
                )
                .order_by(Topic.created_at, Topic.id)
            )
        )
        .scalars()
        .all()
    )

    task_ids = [seed_task.id] + [item.id for item in (opinion_task, score_task) if item is not None]
    cost_map = await _task_cost_map(session, workspace_id=workspace_id, task_ids=task_ids)

    expand_step = _task_step(
        "expand",
        seed_task,
        summary=_expand_summary(seed_task),
        cost_map=cost_map,
        retryable=True,
    )

    opinion_failed = bool(
        opinion_task is not None
        and opinion_task.status in (TaskStatus.FAILED, TaskStatus.CANCELLED)
    )
    candidates = [_candidate_from_topic(topic, opinion_failed=opinion_failed) for topic in topics]

    expand_done = seed_task.status == TaskStatus.SUCCEEDED
    if opinion_task is not None:
        opinion_step = _task_step(
            "opinion",
            opinion_task,
            summary=_opinion_summary(opinion_task),
            cost_map=cost_map,
            retryable=True,
        )
    elif expand_done:
        opinion_step = _plain_step("opinion", "PENDING", "等待排产")
    else:
        opinion_step = _plain_step("opinion", "PENDING", "等待展开完成后排产")

    opinion_done = opinion_task is not None and opinion_task.status == TaskStatus.SUCCEEDED
    score_visible = expand_done and opinion_done
    if score_task is not None:
        score_step = _task_step(
            "score",
            score_task,
            summary=_score_summary(score_task),
            cost_map=cost_map,
            retryable=True,
        )
    elif score_visible:
        score_step = _plain_step("score", "PENDING", "等待排产")
    else:
        score_step = _plain_step("score", "PENDING", "等待舆论检测完成后排产")

    selected_topic = next(
        (topic for topic in topics if topic.status in (TopicStatus.SELECTED, TopicStatus.USED)),
        None,
    )
    selectable = [candidate for candidate in candidates if candidate.can_select]
    all_rejected = bool(topics) and all(topic.status == TopicStatus.REJECTED for topic in topics)

    if selected_topic is not None:
        select_step = _plain_step("select", "DONE", f"已选定：{selected_topic.title}")
    elif all_rejected:
        select_step = _plain_step("select", "SKIPPED", "候选均未通过舆论检测，没有可继续的选题")
    elif score_task is not None and score_task.status == TaskStatus.SUCCEEDED and selectable:
        select_step = _plain_step("select", "WAITING", f"{len(selectable)} 个可选候选，等待选定")
    elif opinion_task is not None and opinion_task.status == TaskStatus.SUCCEEDED and not topics:
        select_step = _plain_step("select", "SKIPPED", "没有生成候选")
    else:
        select_step = _plain_step("select", "PENDING", "等待候选完成检测与评分")

    steps = [expand_step, opinion_step, score_step, select_step]

    failed_pair: tuple[str, Task] | None = None
    for key, task in (("expand", seed_task), ("opinion", opinion_task), ("score", score_task)):
        if task is not None and task.status in (TaskStatus.FAILED, TaskStatus.CANCELLED):
            failed_pair = (key, task)
            break

    actions: list[WorkflowAction] = []
    gate: WorkflowGate | None = None
    next_workflow_id: str | None = None
    editorial_run_id: UUID | None = None

    if selected_topic is not None:
        status: WorkflowStatus = "DONE"
        phase = "DONE"
        summary = f"已选定「{selected_topic.title}」"
        run = await _latest_run_for_topic(
            session, workspace_id=workspace_id, topic_id=selected_topic.id
        )
        if run is not None:
            editorial_run_id = run.id
            next_workflow_id = make_ref("work", run.id)
    elif failed_pair is not None:
        failed_key, failed_task = failed_pair
        status = "FAILED"
        phase = failed_key.upper()
        summary = f"{_STEP_LABELS[failed_key]}失败：{_error_message(failed_task)}"
        actions = [_action("retry_stage", "重试当前步骤", "primary")]
        err = failed_task.error if isinstance(failed_task.error, dict) else {}
        gate = WorkflowGate(
            type="ATTENTION_REQUIRED",
            title="这一步失败了",
            description=summary,
            blocking_reason=str(err.get("code") or "TASK_FAILED"),
            actions=_allowed_actions(actions, role),
        )
    elif all_rejected:
        status = "REJECTED"
        phase = "REJECTED"
        summary = "所有候选都未通过舆论检测"
    elif score_task is not None and score_task.status == TaskStatus.SUCCEEDED and selectable:
        status = "WAITING_HUMAN"
        phase = "AWAITING_SELECTION"
        summary = f"已完成检测与评分，{len(selectable)} 个候选可选"
        actions = [
            _action("select_topic", "选定并开始创作", "primary", requires_input=["topic_id"]),
            _action("reject_topic", "放弃候选", "secondary", requires_input=["topic_id", "reason"]),
        ]
        gate = WorkflowGate(
            type="TOPIC_SELECTION",
            title="请选择一个选题",
            description="候选已经过舆论检测和评分，选定后会进入研究、写作与评审。",
            actions=_allowed_actions(actions, role),
        )
    else:
        status = "RUNNING"
        if seed_task.status != TaskStatus.SUCCEEDED:
            phase = "EXPANDING"
            summary = expand_step.summary
        elif opinion_task is None or opinion_task.status != TaskStatus.SUCCEEDED:
            phase = "CHECKING"
            summary = opinion_step.summary
        else:
            phase = "SCORING"
            summary = score_step.summary

    allowed = list(gate.actions) if gate is not None else []

    updated_at = _max_dt(
        seed_task.updated_at,
        opinion_task.updated_at if opinion_task is not None else None,
        score_task.updated_at if score_task is not None else None,
        *(topic.updated_at for topic in topics),
    )
    return WorkflowSnapshot(
        workflow_id=make_ref("seed", seed_task_id),
        kind="DISCOVERY",
        title=await _seed_title(session, seed_task),
        status=status,
        phase=phase,
        summary=summary,
        progress=_progress(steps),
        steps=steps,
        gate=gate,
        allowed_actions=allowed,
        artifacts=WorkflowArtifacts(
            candidates=candidates,
            topic_id=selected_topic.id if selected_topic is not None else None,
            editorial_run_id=editorial_run_id,
            next_workflow_id=next_workflow_id,
        ),
        cost_total=round(sum(cost_map.values()), 4) if cost_map else 0.0,
        started_at=seed_task.created_at,
        updated_at=updated_at,
    )
