"""编辑流程服务：把「一篇作品走到哪」变成可查询、可推进的事实。

设计上刻意做薄：

- 执行仍然投 `tasks`，这里不跑任何 handler；
- 阶段由「本 run 建过的任务 + 产出物」推导，不靠 handler 回写；
- 决策是纯函数（``editorial.control.decide``），服务只负责执行动作。

这样同一份状态可以被三个地方读：API、UI、测试；三处不会各自漂移。
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.errors import ApiError
from xing.editorial import control
from xing.editorial.registry import FIRST_STAGE, STAGES
from xing.editorial.state import EditorialState, GateFinding, GateResult, TaskView
from xing.models.content import Approval, ApprovalStage, ApprovalStatus, Content, ContentVersion
from xing.models.editorial import EditorialRun, EditorialRunStatus
from xing.models.runtime import AgentRun
from xing.models.task import Task
from xing.models.topic import Topic
from xing.schemas.task import TaskCreate
from xing.services import activity_service, task_service

log = structlog.get_logger(__name__)

#: G6 阈值。先按 P0 实测（带宽中位 8.5%）与目标（30%）取中间偏下；
#: 每季度按真实数据上调一次，不在这里拍脑袋。
MIN_BANDWIDTH = 0.15

REVIEW_FOCUS = (
    "事实是否都能在证据里找到出处；有没有把证据的结论强度放大；"
    "论点是否被反例拆掉却没有回应。"
)

_ACTIVE = (EditorialRunStatus.RUNNING, EditorialRunStatus.WAITING_HUMAN)


# ------------------------------------------------------------------ 创建 / 读取


async def create_run(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    topic_id: UUID | None,
    content_id: UUID | None,
) -> tuple[EditorialRun, control.Decision, UUID | None]:
    if (topic_id is None) == (content_id is None):
        raise ApiError(422, "RUN_SOURCE_REQUIRED", "必须且只能指定 topic_id 或 content_id")

    if topic_id is not None:
        exists = await session.scalar(
            select(Topic.id).where(Topic.id == topic_id, Topic.workspace_id == workspace_id)
        )
        if exists is None:
            raise ApiError(404, "TOPIC_NOT_FOUND", "选题不存在")
        origin = "TOPIC"
    else:
        exists = await session.scalar(
            select(Content.id).where(
                Content.id == content_id,
                Content.workspace_id == workspace_id,
                Content.deleted_at.is_(None),
            )
        )
        if exists is None:
            raise ApiError(404, "CONTENT_NOT_FOUND", "内容不存在")
        origin = "CONTENT"

    # 同一对象只允许一条活跃 run：两条会让「卡在哪」有两个答案。
    active = await session.scalar(
        select(EditorialRun).where(
            EditorialRun.workspace_id == workspace_id,
            EditorialRun.status.in_(_ACTIVE),
            _run_source_filter(topic_id=topic_id, content_id=content_id),
        )
    )
    if active is not None:
        return active, control.Decision("wait", "已有进行中的流程", active.stage), None

    run = EditorialRun(
        workspace_id=workspace_id,
        topic_id=topic_id,
        content_id=content_id,
        origin=origin,
        stage=FIRST_STAGE[origin],
        status=EditorialRunStatus.RUNNING,
        attempt=0,
        max_rounds=2,
        state={"task_ids": []},
        created_by=user_id,
    )
    session.add(run)
    await session.flush()

    # 首阶段要「执行当前阶段」，不是「推进到下一阶段」——
    # 用 _apply("run_stage") 会把 review 直接推到 human，看起来像秒过审。
    task_id = await _enqueue_stage(session, run, run.stage, user_id)
    decision = control.Decision("run_stage", "开始流程", run.stage)
    state = dict(run.state or {})
    state["last_action"] = decision.action
    state["reason"] = decision.reason
    run.state = state
    await activity_service.record(
        session,
        workspace_id=workspace_id,
        actor_id=user_id,
        source="EDITORIAL",
        event_type="editorial.run_created",
        importance=3,
        entity_type="editorial_run",
        entity_id=run.id,
        payload={"origin": origin, "stage": run.stage},
        dedupe_key=f"editorial:{run.id}:created",
    )
    await session.commit()
    await session.refresh(run)
    return run, decision, task_id


def _run_source_filter(*, topic_id: UUID | None, content_id: UUID | None):
    """「同一对象只能有一条活跃 run」的过滤条件。

    拆成函数而不是写在内联条件表达式里：``a == x if x else b == y``
    读起来像三元表达式套比较，实际靠运算符优先级才对，评审时没人愿意推理它。
    """
    if topic_id is not None:
        return EditorialRun.topic_id == topic_id
    return EditorialRun.content_id == content_id


async def list_runs(
    session: AsyncSession, *, workspace_id: UUID, limit: int = 20
) -> list[EditorialRun]:
    return list(
        (
            await session.execute(
                select(EditorialRun)
                .where(EditorialRun.workspace_id == workspace_id)
                .order_by(EditorialRun.updated_at.desc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )


async def get_run(
    session: AsyncSession, *, workspace_id: UUID, run_id: UUID
) -> EditorialRun:
    run = await session.scalar(
        select(EditorialRun).where(
            EditorialRun.id == run_id, EditorialRun.workspace_id == workspace_id
        )
    )
    if run is None:
        raise ApiError(404, "RUN_NOT_FOUND", "流程不存在")
    return run


async def describe(
    session: AsyncSession, run: EditorialRun
) -> tuple[EditorialState, control.Decision, float]:
    """只读投影：状态 + 决策 + 成本。GET 用它，不改库。"""
    state = await _state(session, run)
    decision = control.decide(state)
    cost = await _cost(session, run)
    return state, decision, cost


# ------------------------------------------------------------------ 推进


async def advance(
    session: AsyncSession, *, workspace_id: UUID, user_id: UUID, run_id: UUID
) -> tuple[EditorialRun, control.Decision, UUID | None]:
    run = await session.scalar(
        select(EditorialRun)
        .where(EditorialRun.id == run_id, EditorialRun.workspace_id == workspace_id)
        .with_for_update()
    )
    if run is None:
        raise ApiError(404, "RUN_NOT_FOUND", "流程不存在")

    state = await _state(session, run)
    decision = control.decide(state)
    decision, task_id = await _apply(session, run, decision, user_id)

    await activity_service.record(
        session,
        workspace_id=workspace_id,
        actor_id=user_id,
        source="EDITORIAL",
        event_type=f"editorial.{decision.action}",
        importance=3,
        entity_type="editorial_run",
        entity_id=run.id,
        payload={"stage": run.stage, "reason": decision.reason},
        dedupe_key=f"editorial:{run.id}:{decision.action}:{run.stage}:{run.attempt}",
    )
    await session.commit()
    await session.refresh(run)
    return run, decision, task_id


async def _apply(
    session: AsyncSession,
    run: EditorialRun,
    decision: control.Decision,
    user_id: UUID,
) -> tuple[control.Decision, UUID | None]:
    """执行一个决策。幂等：重复调用只会命中同一个 dedup_key。"""
    task_id: UUID | None = None
    run.updated_at = func.now()

    if decision.action == "wait":
        pass
    elif decision.action == "ask_human":
        run.status = EditorialRunStatus.WAITING_HUMAN
    elif decision.action == "finish":
        run.stage = "done"
        run.status = EditorialRunStatus.PASSED
    elif decision.action == "run_stage":
        nxt = STAGES[run.stage].next
        if nxt in (None, "done"):
            run.stage = "done"
            run.status = EditorialRunStatus.PASSED
        elif nxt == "human":
            run.stage = "human"
            run.status = EditorialRunStatus.WAITING_HUMAN
        else:
            run.stage = nxt
            run.status = EditorialRunStatus.RUNNING
            task_id = await _enqueue_stage(session, run, nxt, user_id)
    elif decision.action in ("revise",):
        if run.attempt >= run.max_rounds:
            return control.Decision("ask_human", "修订轮次用尽", run.stage), None
        run.attempt += 1
        run.stage = "revise"
        run.status = EditorialRunStatus.RUNNING
        task_id = await _enqueue_stage(session, run, "revise", user_id)
    elif decision.action in ("research_more", "replan"):
        if run.attempt >= run.max_rounds:
            return control.Decision("ask_human", "研究轮次用尽", run.stage), None
        run.attempt += 1
        run.stage = "research"
        run.status = EditorialRunStatus.RUNNING
        task_id = await _enqueue_stage(session, run, "research", user_id)

    state = dict(run.state or {})
    state["last_action"] = decision.action
    state["reason"] = decision.reason
    state["decided_at_stage"] = decision.stage
    run.state = state
    return decision, task_id


# ------------------------------------------------------------------ 状态投影


async def _state(session: AsyncSession, run: EditorialRun) -> EditorialState:
    spec = STAGES.get(run.stage) or STAGES["done"]
    task = None
    if spec.task_type:
        task = await _latest_task(session, run, spec.task_type)

    gate = GateResult.ok(spec.gate or "无门禁", "尚未执行")
    if task is not None and task.status == "SUCCEEDED" and spec.gate:
        gate = await _evaluate_gate(session, run, spec.gate)

    human_approved = await _human_verdict(session, run) if run.stage == "human" else None
    return EditorialState(
        run_id=run.id,
        origin=run.origin,
        stage=run.stage,
        attempt=run.attempt,
        max_rounds=run.max_rounds,
        gate=gate,
        task=_to_view(task) if task else None,
        human_approved=human_approved,
    )


def _to_view(task: Task) -> TaskView:
    return TaskView(
        id=task.id,
        task_type=task.task_type,
        status=task.status,
        error=dict(task.error or {}) if task.error else None,
        output=dict(task.output or {}) if task.output else {},
    )


async def _latest_task(
    session: AsyncSession, run: EditorialRun, task_type: str
) -> Task | None:
    ids = _task_ids(run)
    if not ids:
        return None
    return await session.scalar(
        select(Task)
        .where(Task.id.in_(ids), Task.task_type == task_type)
        .order_by(Task.created_at.desc())
        .limit(1)
    )


def _task_ids(run: EditorialRun) -> list[UUID]:
    raw = (run.state or {}).get("task_ids") or []
    result: list[UUID] = []
    for item in raw:
        try:
            result.append(UUID(str(item)))
        except (TypeError, ValueError):
            continue
    return result


def _remember(run: EditorialRun, task_id: UUID) -> None:
    state = dict(run.state or {})
    ids = list(state.get("task_ids") or [])
    ids.append(str(task_id))
    state["task_ids"] = ids
    state["last_task_id"] = str(task_id)
    run.state = state


# ------------------------------------------------------------------ 门禁


async def _evaluate_gate(session: AsyncSession, run: EditorialRun, gate_name: str) -> GateResult:
    if gate_name == "G3":
        return await _gate_research(session, run)
    if gate_name == "G6":
        return await _gate_draft(session, run)
    if gate_name == "G7":
        return await _gate_review(session, run)
    return GateResult.ok(gate_name)


async def _gate_research(session: AsyncSession, run: EditorialRun) -> GateResult:
    if run.topic_id is None:
        return GateResult.ok("G3", "非选题流程，跳过研究门禁")
    brief = await session.scalar(
        select(Topic.brief).where(Topic.id == run.topic_id, Topic.workspace_id == run.workspace_id)
    )
    brief = brief or {}
    findings: list[GateFinding] = []
    if not brief.get("thesis"):
        findings.append(GateFinding("NO_THESIS", "BLOCKING", "没有可被反驳的核心论点"))
    if len(brief.get("outline") or []) < 3:
        findings.append(GateFinding("OUTLINE_THIN", "BLOCKING", "提纲少于 3 节"))
    if not brief.get("evidence_refs"):
        findings.append(GateFinding("NO_EVIDENCE", "BLOCKING", "没有任何带编号的证据"))
    if not brief.get("counterpoints"):
        findings.append(GateFinding("NO_COUNTER", "BLOCKING", "没有记录反例"))
    if not findings:
        return GateResult.ok("G3", "论点、提纲、证据、反例齐备")
    return GateResult(
        name="G3",
        passed=False,
        blocking=True,
        repairable=True,
        repair_action="research_more",
        summary=f"研究未过关：{'；'.join(item.detail for item in findings)}",
        findings=tuple(findings),
    )


async def _gate_draft(session: AsyncSession, run: EditorialRun) -> GateResult:
    content_id = await _content_id(session, run)
    if content_id is None:
        return GateResult(
            name="G6",
            passed=False,
            blocking=True,
            summary="没有找到成稿",
            findings=(GateFinding("NO_DRAFT", "BLOCKING", "写作任务没有产出内容"),),
        )
    grounding = await session.scalar(
        select(ContentVersion.extra_metadata["grounding"])
        .join(Content, Content.id == ContentVersion.content_id)
        .where(
            ContentVersion.content_id == content_id,
            ContentVersion.workspace_id == run.workspace_id,
            ContentVersion.version_number == Content.current_version_number,
        )
    )
    data = dict(grounding or {})
    findings: list[GateFinding] = []
    if not data:
        findings.append(GateFinding("NO_GROUNDING", "BLOCKING", "缺少接地机检结果"))
    else:
        if data.get("citation_range_ok") is False:
            findings.append(GateFinding("CITATION_RANGE", "BLOCKING", "引用了不存在的编号"))
        if int(data.get("anchors") or 0) == 0:
            findings.append(GateFinding("ZERO_ANCHORS", "BLOCKING", "正文没有任何引用锚点"))
        if float(data.get("bandwidth") or 0.0) < MIN_BANDWIDTH:
            findings.append(
                GateFinding(
                    "LOW_BANDWIDTH",
                    "MAJOR",
                    f"证据带宽 {float(data.get('bandwidth') or 0.0):.1%} 低于 {MIN_BANDWIDTH:.0%}",
                )
            )
    if not findings:
        return GateResult.ok("G6", f"接地检查通过（锚点 {data.get('anchors')}）")
    return GateResult(
        name="G6",
        passed=False,
        blocking=True,
        repairable=True,
        repair_action="revise",
        summary=f"接地未过关：{'；'.join(item.detail for item in findings)}",
        findings=tuple(findings),
    )


async def _gate_review(session: AsyncSession, run: EditorialRun) -> GateResult:
    task = await _latest_task(session, run, "review_content")
    output = dict(task.output or {}) if task and task.output else {}
    verdict = str(output.get("verdict") or "").upper()
    if verdict == "PASS":
        return GateResult.ok("G7", f"评审通过（{output.get('score')} 分）")
    if verdict in {"FAIL", "REVISE"}:
        issues = output.get("issues") or []
        return GateResult(
            name="G7",
            passed=False,
            blocking=True,
            repairable=True,
            repair_action="revise",
            summary=f"评审未通过（{output.get('score')} 分，{len(issues)} 条问题）",
            findings=tuple(
                GateFinding(f"ISSUE_{index + 1}", "BLOCKING", str(item))
                for index, item in enumerate(issues[:5])
            ),
        )
    return GateResult(
        name="G7",
        passed=False,
        blocking=True,
        repairable=False,
        summary="评审没有给出可用的结论",
        findings=(GateFinding("NO_VERDICT", "BLOCKING", "verdict 缺失或无法识别"),),
    )


async def _human_verdict(session: AsyncSession, run: EditorialRun) -> bool | None:
    content_id = await _content_id(session, run)
    if content_id is None:
        return None
    status = await session.scalar(
        select(Approval.status)
        .where(
            Approval.content_id == content_id,
            Approval.workspace_id == run.workspace_id,
            Approval.stage == ApprovalStage.CONTENT,
        )
        .order_by(Approval.created_at.desc())
        .limit(1)
    )
    if status == ApprovalStatus.APPROVED:
        return True
    if status == ApprovalStatus.REJECTED:
        return False
    return None


# ------------------------------------------------------------------ 排产


async def _enqueue_stage(
    session: AsyncSession, run: EditorialRun, stage: str, user_id: UUID
) -> UUID | None:
    spec = STAGES[stage]
    if spec.task_type is None:
        return None
    dedup = f"run:{run.id}:{stage}:{run.attempt}"

    if stage == "research":
        task = await _ensure_task(
            session,
            run,
            task_type="deepen_topic",
            dedup_key=dedup,
            assigned="deepener",
            input={
                "topic_id": str(run.topic_id),
                "actor_id": str(user_id),
                "editorial_run_id": str(run.id),
            },
            created_by=user_id,
        )
        return task

    if stage == "draft":
        topic = await _load_topic(session, run)
        if topic is None:
            return None
        from xing.agents.deepener import render_brief

        brief_text = render_brief(topic.title, topic.brief or {})
        task = await _ensure_task(
            session,
            run,
            task_type="write_content",
            dedup_key=dedup,
            assigned="writer",
            input={
                "topic_id": str(topic.id),
                "title": topic.title,
                "brief": brief_text,
                "actor_id": str(user_id),
                "editorial_run_id": str(run.id),
            },
            created_by=user_id,
        )
        return task

    if stage == "review":
        content_id = await _content_id(session, run)
        if content_id is None:
            return None
        task = await _ensure_task(
            session,
            run,
            task_type="review_content",
            dedup_key=dedup,
            assigned="reviewer",
            input={
                "content_id": str(content_id),
                "topic_id": str(run.topic_id) if run.topic_id else None,
                "focus": REVIEW_FOCUS,
                "editorial_run_id": str(run.id),
            },
            created_by=user_id,
        )
        return task

    if stage == "revise":
        content_id = await _content_id(session, run)
        if content_id is None:
            return None
        version = await session.scalar(
            select(Content.current_version_number).where(
                Content.id == content_id, Content.workspace_id == run.workspace_id
            )
        )
        review = await _latest_task(session, run, "review_content")
        instruction = _instruction_from(review)
        rewrite = await _ensure_task(
            session,
            run,
            task_type="rewrite_content",
            dedup_key=dedup,
            assigned="rewriter",
            input={
                "content_id": str(content_id),
                "base_version": int(version or 1),
                "instruction": instruction,
                "affected_only": True,
                "auto_revision": True,
                "editorial_run_id": str(run.id),
            },
            created_by=user_id,
        )
        if rewrite is None:
            return None
        # 复审：依赖修订任务，并把 content_id 直接带上（评审会优先读上游）。
        await _ensure_task(
            session,
            run,
            task_type="review_content",
            dedup_key=f"{dedup}:review",
            assigned="reviewer",
            depends_on=[rewrite],
            input={
                "content_id": str(content_id),
                "topic_id": str(run.topic_id) if run.topic_id else None,
                "focus": REVIEW_FOCUS,
                "editorial_run_id": str(run.id),
            },
            created_by=user_id,
        )
        return rewrite

    return None


async def _ensure_task(
    session: AsyncSession,
    run: EditorialRun,
    *,
    task_type: str,
    dedup_key: str,
    assigned: str,
    input: dict[str, Any],
    created_by: UUID,
    depends_on: list[UUID] | None = None,
) -> UUID | None:
    try:
        task = await task_service.create_task(
            session,
            workspace_id=run.workspace_id,
            created_by=created_by,
            payload=TaskCreate(
                task_type=task_type,
                input={key: value for key, value in input.items() if value is not None},
                assigned_agent=assigned,
                dedup_key=dedup_key,
                depends_on=depends_on or [],
            ),
        )
    except Exception as exc:  # noqa: BLE001 —— 排产失败要让 run 停在原地并可见
        log.warning(
            "editorial.enqueue_failed",
            run_id=str(run.id),
            stage=run.stage,
            error=str(exc)[:200],
        )
        return None
    _remember(run, task.id)
    return task.id


def _instruction_from(review: Task | None) -> str:
    output = dict(review.output or {}) if review and review.output else {}
    issues = output.get("issues") or []
    texts: list[str] = []
    for item in issues[:5]:
        if isinstance(item, dict):
            texts.append(str(item.get("issue") or item.get("problem") or item))
        else:
            texts.append(str(item))
    return "；".join(text for text in texts if text) or "按评审意见修订"


async def _load_topic(session: AsyncSession, run: EditorialRun) -> Topic | None:
    if run.topic_id is None:
        return None
    return await session.scalar(
        select(Topic).where(Topic.id == run.topic_id, Topic.workspace_id == run.workspace_id)
    )


async def _content_id(session: AsyncSession, run: EditorialRun) -> UUID | None:
    if run.content_id is not None:
        return run.content_id
    if run.topic_id is None:
        return None
    return await session.scalar(
        select(Content.id)
        .where(
            Content.workspace_id == run.workspace_id,
            Content.topic_id == run.topic_id,
            Content.deleted_at.is_(None),
        )
        .order_by(Content.created_at.desc())
        .limit(1)
    )


async def run_tasks(session: AsyncSession, run: EditorialRun) -> list[Task]:
    """本 run 建过的任务，按时间正序。UI 用它画阶段轨道。"""
    ids = _task_ids(run)
    if not ids:
        return []
    return list(
        (
            await session.execute(
                select(Task).where(Task.id.in_(ids)).order_by(Task.created_at)
            )
        )
        .scalars()
        .all()
    )


async def _cost(session: AsyncSession, run: EditorialRun) -> float:
    ids = _task_ids(run)
    if not ids:
        return 0.0
    total = await session.scalar(
        select(func.coalesce(func.sum(AgentRun.total_cost), 0)).where(AgentRun.task_id.in_(ids))
    )
    return round(float(total or 0), 4)
