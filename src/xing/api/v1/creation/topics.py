"""选题接口。recommend 是这一层唯一的「算法型」接口。

注意路由顺序：/recommend 必须声明在 /{topic_id} 之前，
否则 FastAPI 会把 "recommend" 当作 UUID 解析，返回 422。
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Response

from xing.api.deps import CurrentUserId, TopicWrite, WorkspaceDb
from xing.core.errors import ApiError
from xing.schemas.chain import ChainRetry, ChainStatus
from xing.schemas.decision import DecisionOut
from xing.schemas.knowledge import (
    TopicKnowledgeCreate,
    TopicKnowledgeOut,
    TopicKnowledgeRelation,
    TopicKnowledgeState,
    TopicKnowledgeUpdate,
)
from xing.schemas.narrative import NarrativeChooseIn, NarrativePlan
from xing.schemas.topic import (
    TopicOut,
    TopicReadiness,
    TopicRecommendation,
    TopicReject,
    TopicSelect,
    TopicStatus,
)
from xing.services import (
    chain_service,
    decision_service,
    narrative_service,
    topic_knowledge_service,
    topic_service,
)

router = APIRouter(prefix="/workspaces/{workspace_id}/topics", tags=["topics"])


@router.post(
    "/recommend",
    response_model=list[TopicRecommendation],
    summary="推荐选题",
    description="把近期未被覆盖的事件转为候选，按战略相关性/新鲜度/素材完备度打分排序。幂等。",
)
async def recommend_topics(
    workspace_id: UUID,
    session: WorkspaceDb,
    _: TopicWrite,
    limit: Annotated[int, Query(ge=1, le=50)] = 10,
    lookback_days: Annotated[int, Query(ge=1, le=90)] = 14,
) -> list[TopicRecommendation]:
    return await topic_service.recommend(
        session, workspace_id=workspace_id, limit=limit, lookback_days=lookback_days
    )


@router.get("", response_model=list[TopicOut], summary="选题列表")
async def list_topics(
    workspace_id: UUID,
    session: WorkspaceDb,
    status: TopicStatus | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[TopicOut]:
    return await topic_service.list_topics(
        session, workspace_id=workspace_id, status=status, limit=limit
    )


@router.get("/{topic_id}", response_model=TopicOut, summary="选题详情")
async def get_topic(workspace_id: UUID, topic_id: UUID, session: WorkspaceDb) -> TopicOut:
    return await topic_service.get_topic(session, workspace_id=workspace_id, topic_id=topic_id)


@router.get(
    "/{topic_id}/knowledge",
    response_model=list[TopicKnowledgeOut],
    summary="选题的证据清单",
    description=(
        "列出挂在这个选题上的知识，按关系（支持 / 反方 / 背景 / 来源）与状态过滤。"
        "被否掉的默认也返回，前端要能看见「哪些被排除过」。"
    ),
)
async def list_topic_knowledge(
    workspace_id: UUID,
    topic_id: UUID,
    session: WorkspaceDb,
    state: TopicKnowledgeState | None = None,
    relation: TopicKnowledgeRelation | None = None,
    include_rejected: bool = True,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> list[TopicKnowledgeOut]:
    return await topic_knowledge_service.list_links(
        session,
        workspace_id=workspace_id,
        topic_id=topic_id,
        state=state,
        relation=relation,
        include_rejected=include_rejected,
        limit=limit,
    )


@router.post(
    "/{topic_id}/knowledge",
    response_model=TopicKnowledgeOut,
    status_code=201,
    summary="把知识挂到选题上",
    description="人显式建立的关系直接是 CONFIRMED，并记一次 ACCEPTED 事件。",
)
async def link_topic_knowledge(
    workspace_id: UUID,
    topic_id: UUID,
    payload: TopicKnowledgeCreate,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: TopicWrite,
) -> TopicKnowledgeOut:
    # 人显式建立的连接一次事务走完：关系、状态、事件要么一起成立，要么一起回滚。
    await topic_knowledge_service.link(
        session,
        workspace_id=workspace_id,
        topic_id=topic_id,
        payload=payload,
        created_by=user_id,
        commit=False,
    )
    return await topic_knowledge_service.set_state(
        session,
        workspace_id=workspace_id,
        topic_id=topic_id,
        item_id=payload.item_id,
        payload=TopicKnowledgeUpdate(
            relation=payload.relation, state="CONFIRMED", note=payload.note
        ),
        user_id=user_id,
    )


@router.patch(
    "/{topic_id}/knowledge/{item_id}",
    response_model=TopicKnowledgeOut,
    summary="确认或否掉一条选题知识",
    description=(
        "只能由人调用。CONFIRMED 记 ACCEPTED、REJECTED 记 REJECTED；"
        "同一状态重复提交不会重复记事件。"
    ),
)
async def update_topic_knowledge(
    workspace_id: UUID,
    topic_id: UUID,
    item_id: UUID,
    payload: TopicKnowledgeUpdate,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: TopicWrite,
) -> TopicKnowledgeOut:
    return await topic_knowledge_service.set_state(
        session,
        workspace_id=workspace_id,
        topic_id=topic_id,
        item_id=item_id,
        payload=payload,
        user_id=user_id,
    )


@router.delete(
    "/{topic_id}/knowledge/{item_id}",
    status_code=204,
    summary="从选题移除一条知识",
    description="删除关系前先记一次 REJECTED 事件：删除本身就是判断。",
)
async def unlink_topic_knowledge(
    workspace_id: UUID,
    topic_id: UUID,
    item_id: UUID,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: TopicWrite,
    relation: TopicKnowledgeRelation = "SUPPORTS",
) -> Response:
    await topic_knowledge_service.unlink(
        session,
        workspace_id=workspace_id,
        topic_id=topic_id,
        item_id=item_id,
        relation=relation,
        user_id=user_id,
    )
    return Response(status_code=204)


@router.get(
    "/{topic_id}/readiness",
    response_model=TopicReadiness,
    summary="能不能选定、还差什么",
    description=(
        "只回答决策问题：can_select 为假时 reason/code 说明拦在哪，"
        "missing 列出缺的东西（opinion / brief / thesis / evidence）。"
        "与 /chain 分开：那个回答「走到哪」，这个回答「能不能点」。"
    ),
)
async def get_readiness(workspace_id: UUID, topic_id: UUID, session: WorkspaceDb) -> TopicReadiness:
    return await topic_service.readiness(session, workspace_id=workspace_id, topic_id=topic_id)


@router.get("/{topic_id}/chain", response_model=ChainStatus, summary="链路状态（七环）")
async def get_chain(workspace_id: UUID, topic_id: UUID, session: WorkspaceDb) -> ChainStatus:
    """把七环的进度合成一个答案。

    前端原来靠「拉 20 条任务再按 task_type + input.topic_id 找」来猜，任务一多就漏；
    现在只问这一个端点。``can_select`` 是闸门的展示面，真正的拒绝在 ``select``。
    """
    return await chain_service.get_status(session, workspace_id=workspace_id, topic_id=topic_id)


@router.post(
    "/{topic_id}/chain/retry",
    response_model=ChainStatus,
    summary="重跑失败环节",
    description="只允许重跑深入/写作/审核。expand 会换掉整批候选，opinion/score 重跑没有意义。",
)
async def retry_chain_step(
    workspace_id: UUID,
    topic_id: UUID,
    payload: ChainRetry,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: TopicWrite,
) -> ChainStatus:
    return await chain_service.retry_step(
        session,
        workspace_id=workspace_id,
        topic_id=topic_id,
        step=payload.step,
        user_id=user_id,
    )


@router.post("/{topic_id}/select", response_model=TopicOut, summary="选定选题")
async def select_topic(
    workspace_id: UUID,
    topic_id: UUID,
    payload: TopicSelect,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: TopicWrite,
) -> TopicOut:
    """选定会同时写一条 TOPIC_SELECTION 决策，绑定到当前生效战略版本。"""
    topic, _decision_id = await topic_service.select_topic(
        session,
        workspace_id=workspace_id,
        topic_id=topic_id,
        user_id=user_id,
        selected_option=payload.selected_option,
        rationale=payload.rationale,
        enqueue_chain=payload.enqueue_chain,
    )
    return topic


@router.post("/{topic_id}/reject", response_model=TopicOut, summary="拒绝选题")
async def reject_topic(
    workspace_id: UUID,
    topic_id: UUID,
    payload: TopicReject,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: TopicWrite,
) -> TopicOut:
    return await topic_service.reject_topic(
        session,
        workspace_id=workspace_id,
        topic_id=topic_id,
        user_id=user_id,
        reason=payload.reason,
    )


@router.get(
    "/{topic_id}/decision",
    response_model=DecisionOut | None,
    summary="最近一次选题判断",
    description="返回通过/放弃的决策、理由与轨迹；还没有判断时返回 null。",
)
async def topic_decision(
    workspace_id: UUID, topic_id: UUID, session: WorkspaceDb
) -> DecisionOut | None:
    return await decision_service.latest_topic_decision(
        session, workspace_id=workspace_id, topic_id=topic_id
    )


@router.delete("/{topic_id}", status_code=204, summary="删除选题")
async def delete_topic(
    workspace_id: UUID,
    topic_id: UUID,
    session: WorkspaceDb,
    _: TopicWrite,
) -> Response:
    await topic_service.delete_topic(session, workspace_id=workspace_id, topic_id=topic_id)
    return Response(status_code=204)


@router.get(
    "/{topic_id}/narrative",
    response_model=NarrativePlan,
    summary="叙事骨架（v3）",
    description="这条选题的 2–3 个叙事骨架与当前选中的那个；还没规划过时为空列表。",
)
async def get_topic_narrative(
    workspace_id: UUID, topic_id: UUID, session: WorkspaceDb
) -> NarrativePlan:
    return await narrative_service.get_plan(
        session, workspace_id=workspace_id, topic_id=topic_id
    )


@router.post(
    "/{topic_id}/narrative/plan",
    response_model=NarrativePlan,
    summary="重新生成叙事骨架",
    description=(
        "调一次模型，产出 2–3 个 opening_type 互不相同的叙事骨架，"
        "写回 topics.brief.narrative。"
    ),
)
async def plan_topic_narrative(
    workspace_id: UUID, topic_id: UUID, session: WorkspaceDb, _: TopicWrite
) -> NarrativePlan:
    plan = await narrative_service.plan_narrative(
        session, workspace_id=workspace_id, topic_id=topic_id
    )
    if plan is None:
        raise ApiError(502, "NARRATIVE_PLAN_FAILED", "叙事规划失败，可稍后重试")
    return plan


@router.post(
    "/{topic_id}/narrative/choose",
    response_model=NarrativePlan,
    summary="选定一个叙事骨架",
    description="写作时按选中的骨架组织段落。",
)
async def choose_topic_narrative(
    workspace_id: UUID,
    topic_id: UUID,
    payload: NarrativeChooseIn,
    session: WorkspaceDb,
    _: TopicWrite,
) -> NarrativePlan:
    return await narrative_service.choose_skeleton(
        session,
        workspace_id=workspace_id,
        topic_id=topic_id,
        skeleton_id=payload.skeleton_id,
    )
