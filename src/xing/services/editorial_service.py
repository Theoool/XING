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

from xing.core import realtime
from xing.core.config import settings
from xing.core.errors import ApiError
from xing.editorial import control
from xing.editorial.registry import FIRST_STAGE, STAGES
from xing.editorial.state import EditorialState, GateFinding, GateResult, TaskView
from xing.models.content import Approval, ApprovalStage, ApprovalStatus, Content, ContentVersion
from xing.models.editorial import EditorialRun, EditorialRunStatus
from xing.models.event import ExternalEvent
from xing.models.runtime import AgentRun
from xing.models.task import Task
from xing.models.topic import Topic
from xing.schemas.task import TaskCreate
from xing.services import activity_service, task_service
from xing.worker.db import WorkerSession

log = structlog.get_logger(__name__)

#: G6 建议阈值。P0 实测带宽中位数约 8.5%；这里只用于产生 WARN，不再阻断。
MIN_BANDWIDTH = 0.08

REVIEW_FOCUS = (
    "只关注必须修改的硬问题：事实是否有出处；是否放大证据的结论强度；"
    "反例是否被正面回应。风格、措辞和结构偏好不作为 FAIL 理由。"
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
    max_chars: int | None = None,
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
        state={"task_ids": [], "max_chars": max_chars},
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
    await realtime.notify_run_changed(workspace_id, run.id, topic_id=run.topic_id)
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


async def get_run(session: AsyncSession, *, workspace_id: UUID, run_id: UUID) -> EditorialRun:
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
    if run.status == EditorialRunStatus.CANCELLED:
        decision = control.Decision("wait", "作品已中断，可以重新开始", run.stage)
    else:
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
    if run.status == EditorialRunStatus.CANCELLED:
        raise ApiError(409, "RUN_CANCELLED", "作品已中断，请重新开始一条作品")

    state = await _state(session, run)
    decision = control.decide(state)
    if decision.action == "consult_editor":
        decision = await _consult(session, run, state)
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
    await realtime.notify_run_changed(workspace_id, run.id, topic_id=run.topic_id)
    return run, decision, task_id


async def auto_advance(run_id: UUID) -> bool:
    """任务成功后的自动推进。只动 RUNNING 的 run，其他状态一律不碰。

    由 worker 在任务收尾之后调用，所以它自己开一个 WorkerSession，不能复用
    执行任务的连接 —— 那条连接上刚刚 finalize 过，状态是否可见不该赌。

    返回是否真的推进了。调用方**不能**因为这个返回 False 就把任务判失败：
    自动推进是旁路，不是任务的一部分。
    """
    async with WorkerSession() as session:
        run = await session.get(EditorialRun, run_id)
        if run is None or run.status != EditorialRunStatus.RUNNING:
            return False
        await advance(
            session,
            workspace_id=run.workspace_id,
            user_id=run.created_by,
            run_id=run.id,
        )
        return True


async def recover_completed_stages(*, limit: int = 20) -> int:
    """补偿「任务已成功、但自动推进没发生」的 RUNNING 流程。

    自动推进原本只在任务成功回调里触发；worker 滚动重启、进程被杀或一次瞬时
    异常都可能让回调丢失。补偿查询先只取少量 RUNNING 流程，再把其中的 UUID
    批量查 tasks 主键，避免把整个 tasks 表按文本 Join；正常路径最多两次索引查询。
    """
    async with WorkerSession() as session:
        rows = (
            await session.execute(
                select(EditorialRun.id, EditorialRun.state)
                .where(
                    EditorialRun.status == EditorialRunStatus.RUNNING,
                    EditorialRun.state["last_task_id"].astext.is_not(None),
                )
                .order_by(EditorialRun.updated_at.asc())
                .limit(max(1, limit) * 10)
            )
        ).all()
        if not rows:
            return 0

        wanted: list[tuple[UUID, UUID]] = []
        for run_id, state in rows:
            try:
                task_id = UUID(str((state or {}).get("last_task_id") or ""))
            except (TypeError, ValueError):
                continue
            wanted.append((run_id, task_id))
        if not wanted:
            return 0

        succeeded = set(
            (
                await session.execute(
                    select(Task.id).where(
                        Task.id.in_([task_id for _, task_id in wanted]),
                        Task.status == "SUCCEEDED",
                    )
                )
            )
            .scalars()
            .all()
        )

    run_ids = [run_id for run_id, task_id in wanted if task_id in succeeded][: max(1, limit)]
    recovered = 0
    for run_id in run_ids:
        try:
            if await auto_advance(run_id):
                recovered += 1
                log.info("editorial.completed_stage_recovered", run_id=str(run_id))
        except Exception as exc:  # noqa: BLE001 - 单条补偿失败不能阻塞整个 worker
            log.warning(
                "editorial.completed_stage_recovery_failed",
                run_id=str(run_id),
                error=str(exc)[:300],
            )
    return recovered


async def _consult(
    session: AsyncSession, run: EditorialRun, state: EditorialState
) -> control.Decision:
    """edge 上问一次 Managing Editor，并把咨询次数写进 ``run.state``。

    先把次数加上再调用：失败的咨询也花了钱，必须计入上限，否则一个坏模型
    可以让同一个 run 无限重试。
    """
    allowed = _consult_options(state.gate)
    data = dict(run.state or {})
    count = int(data.get("consult_count") or 0) + 1
    data["consult_count"] = count
    run.state = data

    from xing.agents import managing_editor

    verdict = await managing_editor.consult(
        workspace_id=run.workspace_id,
        editorial_run_id=run.id,
        stage=run.stage,
        gate=state.gate,
        attempt=run.attempt,
        max_rounds=run.max_rounds,
        allowed=allowed,
    )
    data = dict(run.state or {})
    data["consult_action"] = verdict.action
    data["consult_reason"] = verdict.reason
    data["consult_degraded"] = verdict.degraded
    run.state = data

    return control.Decision(
        verdict.action,  # type: ignore[arg-type]
        f"由编辑判断：{verdict.reason}",
        run.stage,
    )


def _consult_options(gate: GateResult) -> tuple[str, ...]:
    """edge 的候选动作。与 ``control.decide`` 的保守分支保持一致。"""
    if gate.name == "G6":
        return ("revise", "ask_human")
    if gate.name == "G3":
        return ("research_more", "ask_human")
    return ("ask_human",)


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
            if not decision.note:
                return control.Decision("ask_human", "修订轮次用尽", run.stage), None
            # 人工驳回要追加一轮：轮次预算是给自动修订的，人的指令不该被它
            # 挡在门外。每次驳回只追加一轮，不会无限循环。
            run.max_rounds = run.attempt + 1
            log.info(
                "editorial.human_reject_extends_rounds",
                run_id=str(run.id),
                attempt=run.attempt,
                max_rounds=run.max_rounds,
            )
        run.attempt += 1
        run.stage = "revise"
        run.status = EditorialRunStatus.RUNNING
        # 机检没过的修订必须带着「哪里没过」进 prompt；人工驳回时则原样带上
        # 人写的理由 —— 后者比任何机检摘要都更接近用户真正想要的修改。
        note = decision.note
        if not note and decision.stage in ("draft", "revise"):
            note = (
                f"接地机检未通过：{decision.reason}。"
                "请为每个事实性判断补上对应编号的引用；没有证据支撑的段落，"
                "删掉或改写成明确的观点。"
            )
        task_id = await _enqueue_stage(session, run, "revise", user_id, note=note)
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

    # 人工结论只在「等人」时才读：RUNNING 中的稿子不该被上一次的签字顶掉。
    human_approved: bool | None = None
    human_comment: str | None = None
    if run.stage == "human" or run.status == EditorialRunStatus.WAITING_HUMAN:
        human_approved, human_comment = await _human_verdict(session, run)
    return EditorialState(
        run_id=run.id,
        origin=run.origin,
        stage=run.stage,
        attempt=run.attempt,
        max_rounds=run.max_rounds,
        gate=gate,
        task=_to_view(task) if task else None,
        human_approved=human_approved,
        human_comment=human_comment,
        consult_count=int((run.state or {}).get("consult_count") or 0),
        editor_enabled=settings.managing_editor_enabled,
    )


def _to_view(task: Task) -> TaskView:
    return TaskView(
        id=task.id,
        task_type=task.task_type,
        status=task.status,
        error=dict(task.error or {}) if task.error else None,
        output=dict(task.output or {}) if task.output else {},
    )


async def _latest_task(session: AsyncSession, run: EditorialRun, task_type: str) -> Task | None:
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
        # 只缺反例：规则既不该直接判「补一轮研究」，也不该判「找人」。
        edge=[item.code for item in findings] == ["NO_COUNTER"],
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
    blocking: list[GateFinding] = []
    warnings: list[GateFinding] = []
    if not data:
        blocking.append(GateFinding("NO_GROUNDING", "BLOCKING", "缺少接地机检结果"))
    else:
        if data.get("citation_range_ok") is False:
            blocking.append(
                GateFinding("CITATION_RANGE", "BLOCKING", "引用了不存在的编号")
            )
        if int(data.get("evidence_count") or 0) == 0:
            blocking.append(
                GateFinding("NO_EVIDENCE", "BLOCKING", "没有可引用的调研证据")
            )
        if int(data.get("anchors") or 0) == 0:
            warnings.append(
                GateFinding("ZERO_ANCHORS", "WARN", "正文没有引用锚点，建议补充")
            )
        if float(data.get("bandwidth") or 0.0) < MIN_BANDWIDTH:
            warnings.append(
                GateFinding(
                    "LOW_BANDWIDTH",
                    "WARN",
                    f"证据带宽 {float(data.get('bandwidth') or 0.0):.1%} 低于 {MIN_BANDWIDTH:.0%}",
                )
            )
    if blocking:
        return GateResult(
            name="G6",
            passed=False,
            blocking=True,
            repairable=True,
            repair_action="revise",
            summary=f"接地未过关：{'；'.join(item.detail for item in blocking)}",
            findings=tuple([*blocking, *warnings]),
        )
    # 锚点/带宽不足不再拦住流程：保留为警告，交给评审与人工判断。
    return GateResult(
        name="G6",
        passed=True,
        blocking=False,
        summary=(
            f"接地检查通过（锚点 {data.get('anchors')}）"
            if not warnings
            else f"接地检查通过，但有 {len(warnings)} 条建议"
        ),
        findings=tuple(warnings),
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


async def _human_verdict(
    session: AsyncSession, run: EditorialRun
) -> tuple[bool | None, str | None]:
    """最近一次成稿审批的结论与理由。

    只按 content_id 取最新一条，不要求 run 处于 human 阶段 —— 人工结论是
    外部事实，控制面应该无条件看见它。
    """
    content_id = await _content_id(session, run)
    if content_id is None:
        return None, None
    row = (
        await session.execute(
            select(Approval.status, Approval.comment)
            .where(
                Approval.content_id == content_id,
                Approval.workspace_id == run.workspace_id,
                Approval.stage == ApprovalStage.CONTENT,
            )
            .order_by(Approval.created_at.desc())
            .limit(1)
        )
    ).first()
    if row is None:
        return None, None
    status, comment = row
    if status == ApprovalStatus.APPROVED:
        return True, comment
    if status == ApprovalStatus.REJECTED:
        return False, comment
    return None, None


# ------------------------------------------------------------------ 排产


async def _source_lead(session: AsyncSession, topic: Topic) -> dict[str, Any] | None:
    """事件型选题的原始线索。写作必须知道「为什么现在写」。"""
    if topic.seed_event_id is None:
        return None
    event = await session.scalar(
        select(ExternalEvent).where(
            ExternalEvent.id == topic.seed_event_id,
            ExternalEvent.workspace_id == topic.workspace_id,
        )
    )
    if event is None:
        return None
    return {
        "id": str(event.id),
        "title": event.title,
        "summary": event.summary,
        "url": event.url,
        "source_type": event.source_type,
        "source_published_at": event.source_published_at.isoformat()
        if event.source_published_at
        else None,
    }


async def _enqueue_stage(
    session: AsyncSession,
    run: EditorialRun,
    stage: str,
    user_id: UUID,
    *,
    note: str = "",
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
        lead = await _source_lead(session, topic)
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
                "source_lead": lead,
                "actor_id": str(user_id),
                "max_chars": (run.state or {}).get("max_chars"),
                "editorial_run_id": str(run.id),
            },
            created_by=user_id,
        )
        return task

    if stage == "review":
        content_id = await _content_id(session, run)
        if content_id is None:
            return None
        # 成稿后同步排一条标题任务：与评审并行，不进入门禁状态机。
        # 之前只有 deepener 的旧直链会排 generate_titles，而带 editorial_run_id
        # 的流程把排产交给了控制面 —— 控制面只排了评审，成稿因此永远没有
        # 标题候选，页面只能退回「原标题」。
        title_task_id = await _ensure_title_task(session, run, content_id, user_id)
        task = await _ensure_task(
            session,
            run,
            task_type="review_content",
            dedup_key=dedup,
            assigned="reviewer",
            input={
                "content_id": str(content_id),
                "topic_id": str(run.topic_id) if run.topic_id else None,
                "title_task_id": str(title_task_id) if title_task_id else None,
                "focus": REVIEW_FOCUS,
                "max_chars": (run.state or {}).get("max_chars"),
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
        instruction = "；".join(part for part in (note, _instruction_from(review)) if part)
        # 只改「受影响段落」时，篇幅/结构类问题是改不动的：删段落不属于
        # 「改写受影响段落」。所以这类理由必须放开成全文重写，否则两轮修订
        # 之后字数还是原样，最终只能落到人工。
        structural = any(
            key in instruction for key in ("篇幅", "字数", "结构", "重写", "太长", "太短")
        )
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
                "max_chars": (run.state or {}).get("max_chars"),
                "affected_only": not structural,
                "auto_revision": True,
                "editorial_run_id": str(run.id),
            },
            created_by=user_id,
        )
        # 只排修订，不排复审：复审要等 G6 重新通过之后由控制面推进。
        # 曾经这里顺手把 review 也建出来（依赖修订任务），结果是两条状态链
        # 并行——G6 没过，复审照样跑；G6 过了，又会被 run_stage 再建一条。
        return rewrite

    return None


async def _ensure_title_task(
    session: AsyncSession,
    run: EditorialRun,
    content_id: UUID,
    user_id: UUID,
) -> UUID | None:
    """排一条标题任务（若本 run 本轮的标题任务已存在则复用）。

    刻意不带 ``editorial_run_id``：标题任务只是评审/终审要看的包装材料，
    不是门禁阶段。带上它会在标题跑完后触发 auto_advance，把仍在评审中的
    run 再推一次。``_remember`` 仍会记下 id，成本与任务列表都能看见它。
    """
    version_number = await session.scalar(
        select(Content.current_version_number).where(
            Content.id == content_id,
            Content.workspace_id == run.workspace_id,
        )
    )
    return await _ensure_task(
        session,
        run,
        task_type="generate_titles",
        dedup_key=f"run:{run.id}:titles:{run.attempt}",
        assigned="title_editor",
        input={
            "content_id": str(content_id),
            "version_number": int(version_number or 1),
            "actor_id": str(user_id),
        },
        created_by=user_id,
    )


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


async def resolve_content_id(session: AsyncSession, run: EditorialRun) -> UUID | None:
    """Resolve the run's content, falling back to its topic's newest content.

    ``editorial_runs.content_id`` 目前只在以 content 为入口时才有值；
    从 topic 进入的作品在 draft 完成后不会回填。聚合层必须走这个兜底，
    否则正文明明存在，作品详情却显示「还没有正文」。
    """
    return await _content_id(session, run)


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
        (await session.execute(select(Task).where(Task.id.in_(ids)).order_by(Task.created_at)))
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
