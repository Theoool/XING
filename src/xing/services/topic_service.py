"""选题服务（ORM 版）。

recommend 是规则版匹配线索接口，这一版不含 LLM：
    近期未被覆盖的事件 -> 生成候选选题 -> 按 IP/战略/资产相关性打分 -> 排序

打分逻辑仍是纯函数（``_score``）：它是接 AI 之前唯一可解释的东西，
坏掉时必须能单独测出来。

推荐是幂等的：重复调用不重复建选题，只重算分数并返回同一批结果。
「不重复建」依赖 ``topics_one_per_primary_event`` 这个部分唯一索引 +
``ON CONFLICT DO NOTHING``，并发调用时后到的那个静默跳过。
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import Interval, Uuid, func, literal, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from xing.core.errors import ApiError
from xing.hotlist import event_momentum
from xing.models.decision import Decision, DecisionStatus, DecisionTrace, DecisionType, TraceType
from xing.models.event import LEAD_SOURCE_TYPES, ExternalEvent
from xing.models.strategy import Strategy, StrategyStatus
from xing.models.task import Task
from xing.models.topic import Topic, TopicStatus
from xing.schemas.task import TaskCreate
from xing.schemas.topic import TopicOut, TopicReadiness, TopicRecommendation
from xing.services import activity_service, lead_relevance, lead_service, topic_gate
from xing.services.task_service import create_task

# 时效性权重：社交平台上的东西半衰期更短，权重给高
_SOURCE_WEIGHT = {
    "SOCIAL": 1.0,
    "NEWS": 0.9,
    "SEARCH": 0.85,
    "RSS": 0.7,
    "API": 0.7,
    "MANUAL": 0.5,
    "OTHER": 0.5,
}


def _as_float(value: Any) -> float | None:
    """numeric 列在驱动层是 Decimal，写进 jsonb 前必须转成 float。"""
    return None if value is None else float(value)


async def _active_strategy(session: AsyncSession, workspace_id: UUID) -> Strategy:
    """当前生效战略（带当前版本快照）。"""
    strategy = (
        await session.execute(
            select(Strategy).where(
                Strategy.workspace_id == workspace_id,
                Strategy.status == StrategyStatus.ACTIVE,
            )
        )
    ).scalar_one_or_none()

    if strategy is None:
        raise ApiError(
            409,
            "NO_ACTIVE_STRATEGY",
            "没有生效中的战略，无法评估选题相关性；请先创建并激活一条战略",
        )
    return strategy


async def recommend(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    limit: int = 10,
    lookback_days: int = 14,
) -> list[TopicRecommendation]:
    await _active_strategy(session, workspace_id)

    # 1) 把近期还没被任何选题覆盖的事件转成候选。
    #    集合插入 + ON CONFLICT DO NOTHING：并发调用时后到的那个不会插重复行，
    #    也不会报错（靠 topics_one_per_primary_event 这个部分唯一索引）。
    covered = (
        select(1)
        .where(
            Topic.workspace_id == ExternalEvent.workspace_id,
            Topic.primary_event_id == ExternalEvent.id,
        )
        .exists()
    )
    cutoff = func.now() - literal(timedelta(days=lookback_days), Interval)

    await session.execute(
        pg_insert(Topic)
        .from_select(
            ["workspace_id", "primary_event_id", "title", "description", "status"],
            select(
                ExternalEvent.workspace_id,
                ExternalEvent.id,
                # 标题截断到 500：上游标题可能很长，topics.title 没有长度限制，
                # 但 500 是数据库之外的第二道闸，避免异常输入把列表页撑爆
                func.left(ExternalEvent.title, 500),
                ExternalEvent.summary,
                literal(TopicStatus.CANDIDATE),
            ).where(
                ExternalEvent.workspace_id == workspace_id,
                # 研究检索结果（SEARCH）是证据，不是待调研线索。
                ExternalEvent.source_type.in_(LEAD_SOURCE_TYPES),
                func.coalesce(ExternalEvent.source_published_at, ExternalEvent.discovered_at)
                >= cutoff,
                ~covered,
            ),
        )
        .on_conflict_do_nothing()
    )

    # 2) 重新给所有候选打分。每次都重算，权重调整后结果立刻反映出来。
    topics = (
        (
            await session.execute(
                select(Topic)
                .options(joinedload(Topic.primary_event))
                .where(
                    Topic.workspace_id == workspace_id,
                    Topic.status == TopicStatus.CANDIDATE,
                )
                .order_by(Topic.discovered_at.desc())
                .limit(200)
            )
        )
        .scalars()
        .unique()
        .all()
    )

    ctx = await lead_relevance.load_context(
        session,
        workspace_id=workspace_id,
        corpus=[f"{topic.title} {topic.description or ''}" for topic in topics],
    )
    await lead_relevance.prepare_semantic(
        session,
        ctx,
        [topic.primary_event for topic in topics if topic.primary_event is not None],
    )
    # 势头：热榜来源用快照名次/热度，其余用同故事多源覆盖加速度；统一由 lead_service 归并口径。
    motion = await lead_service.story_momentum_map(session, workspace_id, hours=48)

    now = datetime.now(UTC)
    updates: list[dict[str, Any]] = []
    results: list[TopicRecommendation] = []

    for topic in topics:
        event = topic.primary_event
        occurred_at = None
        if event is not None:
            occurred_at = event.source_published_at or event.discovered_at

        score = lead_relevance.score_lead(
            ctx=ctx,
            title=topic.title,
            summary=event.summary if event is not None else topic.description,
            source_type=event.source_type if event is not None else None,
            source_kind=event.source_kind if event is not None else None,
            occurred_at=occurred_at,
            url=event.url if event is not None else None,
            now=now,
            semantic=lead_relevance.semantic_match(ctx, event) if event is not None else None,
        )
        momentum = motion.get(event.id) if event is not None else None
        trend_score = event_momentum.blend_trend(score.freshness, momentum)
        scores = {
            "trend_score": trend_score,
            "relevance_score": score.match_score,
            "potential_score": score.material,
        }
        updates.append({**scores, "id": topic.id})
        results.append(
            TopicRecommendation(
                id=topic.id,
                seed_task_id=topic.seed_task_id,
                seed_event_id=topic.seed_event_id,
                primary_event_id=topic.primary_event_id,
                title=topic.title,
                description=topic.description,
                status=topic.status,
                trend_score=scores["trend_score"],
                relevance_score=scores["relevance_score"],
                potential_score=scores["potential_score"],
                risk_score=_as_float(topic.risk_score),
                discovered_at=topic.discovered_at,
                selected_at=topic.selected_at,
                overall_score=score.match_score,
                profile_match_score=score.profile_match,
                strategy_match_score=score.strategy_match,
                asset_match_score=score.asset_match,
                style_match_score=score.style_match,
                match_reasons=score.reasons,
                context_missing=score.context_missing,
            )
        )

    if updates:
        # ORM 的「按主键批量 UPDATE」：一次 executemany，不是 200 条单发 UPDATE。
        # synchronize_session=False 是必须的 —— 会话里已加载的 Topic 对象不会
        # 因为这条语句而更新，反正下面返回的是重新构造的响应对象。
        await session.execute(
            update(Topic).execution_options(synchronize_session=False),
            updates,
        )

    await session.commit()

    results.sort(key=lambda item: item.overall_score, reverse=True)
    return results[:limit]


async def list_topics(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    status: str | None,
    limit: int,
) -> list[TopicOut]:
    stmt = (
        select(Topic)
        .where(Topic.workspace_id == workspace_id)
        .order_by(Topic.discovered_at.desc())
        .limit(limit)
    )
    if status:
        stmt = stmt.where(Topic.status == status)

    topics = (await session.execute(stmt)).scalars().all()
    return [TopicOut.model_validate(topic) for topic in topics]


async def get_topic(session: AsyncSession, *, workspace_id: UUID, topic_id: UUID) -> TopicOut:
    topic = (
        await session.execute(
            select(Topic)
            .where(Topic.id == topic_id, Topic.workspace_id == workspace_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()

    if topic is None:
        raise ApiError(404, "TOPIC_NOT_FOUND", "选题不存在")
    return TopicOut.model_validate(topic)


async def readiness(session: AsyncSession, *, workspace_id: UUID, topic_id: UUID) -> TopicReadiness:
    """这条选题「还差什么」—— 一个只读的、能直接驱动界面的答案。

    为什么不复用 ``/chain``：七环回答的是「走到哪」，它必须读任务表、算相位；
    而选定闸门只取决于三件事（状态、舆论结论、简报完整度）。把两者分开之后，
    「补做调研」能精确说出来补的是证据还是立场，而不是笼统地说「不能选」。

    判定本体在 ``topic_gate``，这里只负责取数：和 ``select_topic`` 的 409、
    ``/chain`` 的 ``can_select`` 共用同一份实现。
    """
    topic = (
        await session.execute(
            select(Topic).where(Topic.id == topic_id, Topic.workspace_id == workspace_id)
        )
    ).scalar_one_or_none()
    if topic is None:
        raise ApiError(404, "TOPIC_NOT_FOUND", "选题不存在")

    opinion_failed = False
    if topic.seed_task_id is not None:
        opinion_status = (
            await session.execute(
                select(Task.status).where(
                    Task.workspace_id == workspace_id,
                    Task.dedup_key == f"{topic.seed_task_id}:opinion",
                )
            )
        ).scalar_one_or_none()
        opinion_failed = opinion_status in ("FAILED", "CANCELLED")

    facts = topic_gate.brief_facts(topic.brief)
    reason = topic_gate.hard_block(
        status=topic.status, verdict=facts.verdict, opinion_failed=opinion_failed
    )
    gaps = topic_gate.soft_gaps(facts)
    missing = topic_gate.missing_items(reason=reason, gaps=gaps)

    return TopicReadiness(
        topic_id=topic_id,
        status=topic.status,
        can_select=reason is None,
        reason=reason,
        reason_detail=topic_gate.detail(reason),
        missing=missing,
        missing_details=[d for d in (topic_gate.gap_detail(m) for m in missing) if d],
        verdict=facts.verdict,
        stage=facts.stage,
        thesis=facts.thesis,
        stance_count=facts.stance_count,
        evidence_count=facts.evidence_count,
    )


async def _resolve_strategy_version(
    session: AsyncSession, workspace_id: UUID, *, required: bool = True
) -> UUID | None:
    """决策必须绑定到某一版战略，版本由服务端解析，不接受客户端传。

    ``app.current_strategy_version`` 是数据库函数：它按 ``current_version_number``
    把「战略」解析成「具体某一版」。客户端只能表达「基于当前战略」，
    不能表达「基于 v1」—— 否则审计链可以被伪造。
    """
    version_id = (
        await session.execute(
            select(func.app.current_strategy_version(Strategy.id, type_=Uuid())).where(
                Strategy.workspace_id == workspace_id,
                Strategy.status == StrategyStatus.ACTIVE,
            )
        )
    ).scalar()

    if version_id is None and required:
        raise ApiError(
            409,
            "NO_ACTIVE_STRATEGY",
            "没有生效中的战略（或其当前版本不存在），无法记录决策",
        )
    return version_id


async def select_topic(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    topic_id: UUID,
    user_id: UUID,
    selected_option: str | None,
    rationale: str | None,
    enqueue_chain: bool = True,
) -> tuple[TopicOut, UUID]:
    topic = await _lock_selectable_topic(session, workspace_id, topic_id)
    version_id = await _resolve_strategy_version(session, workspace_id)
    assert version_id is not None
    _require_opinion(topic)

    topic.status = TopicStatus.SELECTED
    topic.selected_at = func.now()

    decision = Decision(
        workspace_id=workspace_id,
        strategy_version_id=version_id,
        topic_id=topic_id,
        decision_type=DecisionType.TOPIC_SELECTION,
        status=DecisionStatus.APPROVED,
        selected_option=selected_option or topic.title,
        rationale=rationale,
        score=topic.relevance_score,
        decided_by=user_id,
        decided_at=func.now(),
    )
    session.add(decision)
    await session.flush()

    # 记下当时凭什么选它。这一步是决策可审计的全部价值所在。
    session.add(
        DecisionTrace(
            workspace_id=workspace_id,
            decision_id=decision.id,
            trace_type=TraceType.EVIDENCE,
            source_type="TOPIC",
            source_id=topic_id,
            # numeric 列回来是 Decimal，JSON 序列化不了，统一转 float
            data={
                "trend_score": _as_float(topic.trend_score),
                "relevance_score": _as_float(topic.relevance_score),
                "potential_score": _as_float(topic.potential_score),
                "risk_score": _as_float(topic.risk_score),
            },
        )
    )
    await activity_service.record(
        session,
        workspace_id=workspace_id,
        actor_id=user_id,
        source="TOPIC",
        event_type="topic.selected",
        importance=4,
        entity_type="topic",
        entity_id=topic_id,
        payload={
            "decision_id": str(decision.id),
            "title": topic.title,
            "rationale": rationale,
            "selected_option": decision.selected_option,
            "status": TopicStatus.SELECTED,
        },
        dedupe_key=f"topic.selected:{decision.id}",
    )
    await session.commit()

    # 选定之后链条自己往下走：排一个深入任务（检索 → 证据 → 完整 brief →
    # 写 + 审）。dedup_key 建在 topic 上，所以重复点「选定」、或者这次请求
    # 在响应阶段失败后重试，都不会长出第二条生产线。
    #
    # 放在 commit 之后而不是同一事务里，是因为 ``create_task`` 自己会提交
    # （它要拿触发器推进后的 status）。代价是「选定成功但排产失败」这个极窄
    # 的窗口 —— 此时再点一次选定会报 TOPIC_NOT_SELECTABLE。
    # 补偿路径在链路状态里：``get_status`` 过了空窗仍看不到 deepen 任务，会把
    # 那一步标成 FAILED（``DEEPEN_NOT_ENQUEUED``）并允许重跑，重跑即补排。
    # 相比让决策记录与任务创建共享一个事务、却因为嵌套提交而半途失效，
    # 这个代价更小也更容易解释。
    if enqueue_chain:
        await create_task(
            session,
            workspace_id=workspace_id,
            created_by=user_id,
            payload=TaskCreate(
                task_type="deepen_topic",
                input={"topic_id": str(topic_id), "actor_id": str(user_id)},
                assigned_agent="deepener",
                dedup_key=f"{topic_id}:deepen",
            ),
        )

    return (
        await get_topic(session, workspace_id=workspace_id, topic_id=topic_id),
        decision.id,
    )


async def reject_topic(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    topic_id: UUID,
    user_id: UUID,
    reason: str | None,
) -> TopicOut:
    topic = await _lock_selectable_topic(session, workspace_id, topic_id)
    # 拒绝不需要战略依据：没有 ACTIVE 战略时也允许放弃，并把战略版本留空。
    version_id = await _resolve_strategy_version(session, workspace_id, required=False)

    topic.status = TopicStatus.REJECTED
    facts = topic_gate.brief_facts(topic.brief)

    decision = Decision(
        workspace_id=workspace_id,
        strategy_version_id=version_id,
        topic_id=topic_id,
        decision_type=DecisionType.TOPIC_SELECTION,
        status=DecisionStatus.REJECTED,
        rationale=reason,
        decided_by=user_id,
        decided_at=func.now(),
    )
    session.add(decision)
    await session.flush()

    # 放弃也要留下可复核的证据：为什么放弃、当时的判断材料与分数。
    session.add(
        DecisionTrace(
            workspace_id=workspace_id,
            decision_id=decision.id,
            trace_type=TraceType.RULE,
            source_type="TOPIC",
            source_id=topic_id,
            data={
                "reason": reason,
                "stage": facts.stage,
                "thesis": facts.thesis,
                "verdict": facts.verdict,
                "stance_count": facts.stance_count,
                "evidence_count": facts.evidence_count,
                "seed_event_id": str(topic.seed_event_id) if topic.seed_event_id else None,
                "trend_score": _as_float(topic.trend_score),
                "relevance_score": _as_float(topic.relevance_score),
                "potential_score": _as_float(topic.potential_score),
                "risk_score": _as_float(topic.risk_score),
            },
        )
    )

    await activity_service.record(
        session,
        workspace_id=workspace_id,
        actor_id=user_id,
        source="TOPIC",
        event_type="topic.rejected",
        importance=4,
        entity_type="topic",
        entity_id=topic_id,
        payload={
            "decision_id": str(decision.id),
            "title": topic.title,
            "reason": reason,
            "status": TopicStatus.REJECTED,
        },
        dedupe_key=f"topic.rejected:{decision.id}",
    )
    await session.commit()

    return await get_topic(session, workspace_id=workspace_id, topic_id=topic_id)


def _require_opinion(topic: Topic) -> None:
    """选定前必须已经过舆论检测。

    这是这条链唯一的「人 + 机器」双重闸门：检测任务和选定是两个独立请求，
    中间有 8~15 秒的窗口。过去在这个窗口里点选定，``check_opinion`` 只捞
    ``CANDIDATE/RECOMMENDED``，已 ``SELECTED`` 的题会被静默排除 ——
    闸门被绕过，决策却写下来了。所以拒绝放在这里，而不是只靠界面禁用按钮。

    兼容旧数据：没有 ``brief.opinion`` 的选题一律视为「未检测」，
    需要重跑一次展开（``expand_topics`` 幂等，会补上检测任务）。
    """
    verdict = topic_gate.verdict_of(topic.brief)
    reason = topic_gate.hard_block(status=topic.status, verdict=verdict)
    if reason is None:
        return
    raise ApiError(
        409,
        reason,
        topic_gate.detail(reason) or "这条选题还没准备好，不能选定",
    )


async def _lock_selectable_topic(
    session: AsyncSession, workspace_id: UUID, topic_id: UUID
) -> Topic:
    topic = (
        await session.execute(
            select(Topic)
            .where(Topic.id == topic_id, Topic.workspace_id == workspace_id)
            .with_for_update()
        )
    ).scalar_one_or_none()

    if topic is None:
        raise ApiError(404, "TOPIC_NOT_FOUND", "选题不存在")
    if topic.status not in TopicStatus.SELECTABLE:
        raise ApiError(
            409,
            "TOPIC_NOT_SELECTABLE",
            f"选题当前状态为 {topic.status}，不能再次决策",
        )
    return topic


async def delete_topic(session: AsyncSession, *, workspace_id: UUID, topic_id: UUID) -> None:
    """删掉一个选题。

    只允许删未选定的：``SELECTED`` / ``USED`` 的选题背后已经有一篇稿子在
    写或已发布，删掉它会切断「这篇稿子为什么被写」这条线索。要清理这类
    选题应当先处理对应资产。

    删除不影响资产与决策记录 —— 它们的 ``topic_id`` 是 SET NULL，行还在，
    只是不再指向一个已不存在的选题。
    """
    topic = await session.scalar(
        select(Topic).where(Topic.id == topic_id, Topic.workspace_id == workspace_id)
    )
    if topic is None:
        raise ApiError(404, "TOPIC_NOT_FOUND", "选题不存在")
    if topic.status in (TopicStatus.SELECTED, TopicStatus.USED):
        raise ApiError(
            409,
            "TOPIC_IN_USE",
            "这篇选题已经选定并在写作中，不能直接删除；先处理它对应的资产",
        )
    await session.delete(topic)
    await session.commit()
