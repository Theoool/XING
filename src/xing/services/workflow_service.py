"""工作流聚合读模型与统一动作。

这个模块是交互层的 application service：只读快照从现有业务表派生，
动作复用现有 ``topic_service`` / ``editorial_service`` / ``content_service`` /
``task_service`` 的实现，不另造一套工作流状态机，也不新增数据库表。

职责边界：

- ``seed_<task_id>``：展开 → 舆论检测 → 评分 → 等待选定；
- ``work_<run_id>``：选题/稿件进入 editorial run 后的研究 → 写作 → 评审 → 终审；
- ``topic_<topic_id>``：旧数据与旧链路兼容视图。
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.authz import Perm, has_permission
from xing.core.errors import ApiError
from xing.models.content import Approval, ApprovalStage, Content, ContentVersion
from xing.models.decision import Decision, DecisionType
from xing.models.editorial import EditorialRun, EditorialRunStatus
from xing.models.event import ExternalEvent
from xing.models.runtime import AgentRun
from xing.models.task import Task, TaskStatus
from xing.models.topic import Topic, TopicStatus
from xing.schemas.task import TaskCreate
from xing.schemas.workflow import (
    WorkflowAction,
    WorkflowActionId,
    WorkflowActionOut,
    WorkflowActionRequest,
    WorkflowArtifacts,
    WorkflowCandidate,
    WorkflowCreate,
    WorkflowGate,
    WorkflowProgress,
    WorkflowSnapshot,
    WorkflowStatus,
    WorkflowStep,
    WorkflowStepDetail,
)
from xing.services import (
    chain_service,
    content_service,
    editorial_service,
    task_service,
    topic_gate,
    topic_service,
    trace_service,
)

_TERMINAL = ("DONE", "FAILED", "CANCELLED", "REJECTED")

_TASK_TO_STEP: dict[str, str] = {
    TaskStatus.PENDING: "PENDING",
    TaskStatus.READY: "WAITING",
    TaskStatus.WAITING: "WAITING",
    TaskStatus.RUNNING: "RUNNING",
    TaskStatus.RETRYING: "RETRYING",
    TaskStatus.SUCCEEDED: "DONE",
    TaskStatus.FAILED: "FAILED",
    TaskStatus.CANCELLED: "CANCELLED",
}

_STEP_LABELS: dict[str, str] = {
    "expand": "展开候选",
    "opinion": "舆论检测",
    "score": "选题评分",
    "select": "选定选题",
    "research": "研究取证",
    "draft": "写作",
    "review": "评审",
    "human": "人工终审",
}

_ACTION_PERMISSIONS: dict[WorkflowActionId, Perm] = {
    "select_topic": Perm.TOPIC_WRITE,
    "reject_topic": Perm.TOPIC_WRITE,
    "approve": Perm.CONTENT_APPROVE,
    "request_revision": Perm.CONTENT_APPROVE,
    "retry_stage": Perm.CONTENT_WRITE,
    "cancel": Perm.CONTENT_WRITE,
    "restart": Perm.CONTENT_WRITE,
}

_STAGE_TASK_TYPE: dict[str, str] = {
    "research": "deepen_topic",
    "draft": "write_content",
    "review": "review_content",
    "revise": "rewrite_content",
}


# ---------------------------------------------------------------------------
# 基础工具


def parse_ref(workflow_ref: str) -> tuple[str, UUID]:
    """把外部 workflow_ref（seed_/work_/topic_ + UUID）解析成类型与 id。"""
    for prefix in ("seed_", "work_", "topic_"):
        if workflow_ref.startswith(prefix):
            raw = workflow_ref[len(prefix) :]
            try:
                return prefix[:-1], UUID(raw)
            except ValueError:
                break
    raise ApiError(404, "WORKFLOW_NOT_FOUND", "工作流不存在")


def make_ref(kind: str, entity_id: UUID) -> str:
    return f"{kind}_{entity_id}"


def _require_permission(role: str, permission: Perm) -> None:
    if not has_permission(role, permission):
        raise ApiError(
            403,
            "FORBIDDEN",
            f"当前角色（{role}）没有这个操作的权限",
            details={"permission": str(permission), "role": role},
        )


def _action(
    action_id: WorkflowActionId,
    label: str,
    kind: str = "secondary",
    requires_input: Sequence[str] = (),
) -> WorkflowAction:
    return WorkflowAction(
        id=action_id,
        label=label,
        kind=kind,  # type: ignore[arg-type]
        requires_input=list(requires_input),
    )


def _allowed_actions(actions: Iterable[WorkflowAction], role: str) -> list[WorkflowAction]:
    return [item for item in actions if has_permission(role, _ACTION_PERMISSIONS[item.id])]


def _duration_ms(task: Task) -> int | None:
    """只给已完成任务返回耗时；进行中的耗时由前端本地计时，避免快照每秒抖动。"""
    if task.started_at is None or task.completed_at is None:
        return None
    return max(0, int((task.completed_at - task.started_at).total_seconds() * 1000))


def _task_error(task: Task) -> dict[str, Any] | None:
    if not isinstance(task.error, dict) or not task.error:
        return None
    return dict(task.error)


def _error_message(task: Task) -> str:
    error = _task_error(task) or {}
    for key in ("message", "reason", "detail", "code"):
        value = error.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return "任务失败"


async def _task_cost_map(
    session: AsyncSession, *, workspace_id: UUID, task_ids: Sequence[UUID]
) -> dict[UUID, float]:
    if not task_ids:
        return {}
    rows = (
        await session.execute(
            select(
                AgentRun.task_id,
                func.coalesce(func.sum(AgentRun.total_cost), 0),
            )
            .where(
                AgentRun.workspace_id == workspace_id,
                AgentRun.task_id.in_(list(task_ids)),
            )
            .group_by(AgentRun.task_id)
        )
    ).all()
    return {
        task_id: round(float(total or 0), 4)
        for task_id, total in rows
        if task_id is not None
    }


def _task_step(
    key: str,
    task: Task | None,
    *,
    summary: str | None = None,
    cost_map: dict[UUID, float] | None = None,
    retryable: bool = True,
    inspectable: bool = True,
    attempt: int | None = None,
    status_override: str | None = None,
) -> WorkflowStep:
    label = _STEP_LABELS[key]
    if task is None:
        return WorkflowStep(
            key=key,
            label=label,
            status=status_override or "PENDING",  # type: ignore[arg-type]
            summary=summary or "尚未开始",
            retryable=False,
            inspectable=False,
            attempt=attempt,
        )
    status = status_override or _TASK_TO_STEP.get(task.status, "PENDING")
    error = _task_error(task)
    if summary is None:
        if status == "RUNNING":
            summary = "正在执行"
        elif status == "WAITING":
            summary = "排队等待执行"
        elif status == "RETRYING":
            summary = "模型调用失败，正在自动重试"
        elif status == "FAILED":
            summary = _error_message(task)
        elif status == "CANCELLED":
            summary = "任务已取消"
        elif status == "DONE":
            summary = "已完成"
        else:
            summary = "尚未开始"
    return WorkflowStep(
        key=key,
        label=label,
        status=status,  # type: ignore[arg-type]
        summary=summary,
        task_id=task.id,
        started_at=task.started_at,
        completed_at=task.completed_at,
        duration_ms=_duration_ms(task),
        cost=(cost_map or {}).get(task.id),
        retryable=bool(retryable and status in ("FAILED", "CANCELLED")),
        inspectable=bool(inspectable and task is not None),
        attempt=attempt,
        error=error,
    )


def _plain_step(
    key: str,
    status: str,
    summary: str,
    *,
    error: dict[str, Any] | None = None,
    retryable: bool = False,
    attempt: int | None = None,
) -> WorkflowStep:
    return WorkflowStep(
        key=key,
        label=_STEP_LABELS[key],
        status=status,  # type: ignore[arg-type]
        summary=summary,
        retryable=retryable,
        inspectable=False,
        attempt=attempt,
        error=error,
    )


def _progress(steps: Sequence[WorkflowStep]) -> WorkflowProgress:
    total = len(steps)
    done = sum(1 for item in steps if item.status in ("DONE", "SKIPPED"))
    percent = round(done / total * 100) if total else 0
    return WorkflowProgress(done=done, total=total, percent=percent)


def _max_dt(*values: datetime | None) -> datetime:
    present = [value for value in values if value is not None]
    return max(present) if present else datetime.now().astimezone()


def snapshot_signature(snapshot: WorkflowSnapshot) -> str:
    """用于 SSE 去重。``updated_at`` 不参与签名，避免仅时间戳变化导致重推。"""
    data = snapshot.model_dump(mode="json")
    data.pop("updated_at", None)
    raw = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


async def _latest_task_of(tasks: Sequence[Task], task_types: Sequence[str]) -> Task | None:
    for task in reversed(tasks):
        if task.task_type in task_types:
            return task
    return None

# ---------------------------------------------------------------------------
# Discovery（seed_）：展开 → 检测 → 评分 → 选定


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

    task_ids = [seed_task.id] + [
        item.id for item in (opinion_task, score_task) if item is not None
    ]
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
    candidates = [
        _candidate_from_topic(topic, opinion_failed=opinion_failed) for topic in topics
    ]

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
        select_step = _plain_step(
            "select", "SKIPPED", "候选均未通过舆论检测，没有可继续的选题"
        )
    elif score_task is not None and score_task.status == TaskStatus.SUCCEEDED and selectable:
        select_step = _plain_step(
            "select", "WAITING", f"{len(selectable)} 个可选候选，等待选定"
        )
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

# ---------------------------------------------------------------------------
# Work / Editorial（work_）与旧 topic_ 视图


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
        ),
        cost_total=round(float(editorial_cost or 0.0) + prelude_cost, 4),
        started_at=discovery_started_at or run.created_at,
        updated_at=editorial_updated,
    )

# ---------------------------------------------------------------------------
# Legacy topic_：旧选题链兼容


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

    chain = await chain_service.get_status(
        session, workspace_id=workspace_id, topic_id=topic_id
    )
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
        return await _work_snapshot(
            session, workspace_id=workspace_id, run_id=entity_id, role=role
        )
    return await _legacy_topic_snapshot(
        session, workspace_id=workspace_id, topic_id=entity_id, role=role
    )


# ---------------------------------------------------------------------------
# 创建动作


async def create_discovery(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    role: str,
    payload: WorkflowCreate,
) -> WorkflowActionOut:
    _require_permission(role, Perm.TOPIC_WRITE)
    task_input = payload.model_dump(exclude_none=True)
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


# ---------------------------------------------------------------------------
# 动作执行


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
        )

    workflow_id = make_ref("work", run.id)
    snapshot = await _work_snapshot(
        session, workspace_id=workspace_id, run_id=run.id, role=role
    )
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
        return await _latest_run_for_topic(
            session, workspace_id=workspace_id, topic_id=entity_id
        )
    return None


async def _run_for_work_ref(
    session: AsyncSession, *, workspace_id: UUID, workflow_ref: str
) -> EditorialRun:
    run = await _maybe_run_for_ref(
        session, workspace_id=workspace_id, workflow_ref=workflow_ref
    )
    if run is None:
        raise ApiError(409, "ACTION_NOT_SUPPORTED", "只有作品工作流支持该动作")
    return run


async def _legacy_failed_step(
    session: AsyncSession, *, workspace_id: UUID, topic_id: UUID
) -> str | None:
    chain = await chain_service.get_status(
        session, workspace_id=workspace_id, topic_id=topic_id
    )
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
        run = await _run_for_work_ref(
            session, workspace_id=workspace_id, workflow_ref=workflow_ref
        )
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
                await session.commit()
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
        run = await _run_for_work_ref(
            session, workspace_id=workspace_id, workflow_ref=workflow_ref
        )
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
            await session.commit()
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


# ---------------------------------------------------------------------------
# 单步详情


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
        approval = await _latest_approval(
            session, workspace_id=workspace_id, content_id=content_id
        )
        detail.approval = _approval_payload(approval)

    run = await _maybe_run_for_ref(
        session, workspace_id=workspace_id, workflow_ref=workflow_ref
    )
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


__all__ = [
    "create_discovery",
    "get_snapshot",
    "get_step_detail",
    "make_ref",
    "parse_ref",
    "perform_action",
    "snapshot_signature",
]
