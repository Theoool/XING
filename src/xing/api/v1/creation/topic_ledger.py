"""选题决策账本接口：受众问题 + 选题卡 + 组合体检。

路由挂在 ``/workspaces/{workspace_id}/topic-ledger`` 下：

* ``/questions`` —— 需求侧：受众在问什么（同问句重复录入只累加 frequency）；
* ``/cards`` —— 选题卡：三路来源（DEMAND / ASSET / TRIGGER）共用的决策对象，
  状态机在 ``xing.topics.ledger``，``SELECTED`` 只能经 ``/cards/{id}/promote`` 进入；
* ``/health`` —— 组合平衡体检：只报数、只提示，不做硬配额。
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from xing.api.deps import CurrentUserId, TopicWrite, WorkspaceDb
from xing.schemas.topic_gap import TopicGapOut
from xing.schemas.topic_ledger import (
    AudienceQuestionCreate,
    AudienceQuestionOut,
    AudienceQuestionUpdate,
    CardOrigin,
    CardStatusLiteral,
    LedgerHealthOut,
    QuestionOwnerLiteral,
    QuestionStatusLiteral,
    TopicCardCreate,
    TopicCardOut,
    TopicCardPromoteOut,
    TopicCardUpdate,
)
from xing.services import topic_gap_service, topic_ledger_service

router = APIRouter(prefix="/workspaces/{workspace_id}/topic-ledger", tags=["topic-ledger"])


# ------------------------------------------------------------------ 受众问题


@router.get("/questions", response_model=list[AudienceQuestionOut], summary="受众问题列表")
async def list_questions(
    workspace_id: UUID,
    session: WorkspaceDb,
    status: QuestionStatusLiteral | None = None,
    owner: QuestionOwnerLiteral | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> list[AudienceQuestionOut]:
    return await topic_ledger_service.list_questions(
        session, workspace_id=workspace_id, status=status, owner=owner, limit=limit
    )


@router.post(
    "/questions",
    response_model=AudienceQuestionOut,
    status_code=201,
    summary="录一条受众问题",
    description="同一个问题（归一化后）再录一次只累加 frequency，不新开一行。",
)
async def add_question(
    workspace_id: UUID,
    payload: AudienceQuestionCreate,
    session: WorkspaceDb,
    _: TopicWrite,
) -> AudienceQuestionOut:
    return await topic_ledger_service.add_question(
        session, workspace_id=workspace_id, payload=payload
    )


@router.patch(
    "/questions/{question_id}",
    response_model=AudienceQuestionOut,
    summary="改受众问题状态（OPEN / ANSWERED / ARCHIVED）",
)
async def update_question(
    workspace_id: UUID,
    question_id: UUID,
    payload: AudienceQuestionUpdate,
    session: WorkspaceDb,
    _: TopicWrite,
) -> AudienceQuestionOut:
    return await topic_ledger_service.set_question_status(
        session, workspace_id=workspace_id, question_id=question_id, status=payload.status
    )


# ------------------------------------------------------------------ 选题卡


@router.get("/cards", response_model=list[TopicCardOut], summary="选题卡列表")
async def list_cards(
    workspace_id: UUID,
    session: WorkspaceDb,
    status: CardStatusLiteral | None = None,
    origin: CardOrigin | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> list[TopicCardOut]:
    return await topic_ledger_service.list_cards(
        session,
        workspace_id=workspace_id,
        status=status,
        origin=origin,
        limit=limit,
    )


@router.post(
    "/cards",
    response_model=TopicCardOut,
    status_code=201,
    summary="建一张选题卡",
    description=(
        "origin=DEMAND 必须挂 question_id；按 (workspace, dedupe_key) 幂等，"
        "同键重放返回已存在的卡。expires_at 省略时 TRIGGER 默认 +72h，其余不过期。"
    ),
)
async def create_card(
    workspace_id: UUID,
    payload: TopicCardCreate,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: TopicWrite,
) -> TopicCardOut:
    return await topic_ledger_service.create_card(
        session, workspace_id=workspace_id, payload=payload, created_by=user_id
    )


@router.get("/cards/{card_id}", response_model=TopicCardOut, summary="选题卡详情")
async def get_card(
    workspace_id: UUID, card_id: UUID, session: WorkspaceDb
) -> TopicCardOut:
    return await topic_ledger_service.get_card(
        session, workspace_id=workspace_id, card_id=card_id
    )


@router.patch(
    "/cards/{card_id}",
    response_model=TopicCardOut,
    summary="选题卡状态流转",
    description=(
        "允许：SUGGESTED ↔ SHORTLISTED、→ SPIKED（必须带 reason）、→ EXPIRED、"
        "EXPIRED → SUGGESTED。SELECTED 只能走 /promote。"
    ),
)
async def update_card(
    workspace_id: UUID,
    card_id: UUID,
    payload: TopicCardUpdate,
    session: WorkspaceDb,
    _: TopicWrite,
) -> TopicCardOut:
    return await topic_ledger_service.transition_card(
        session,
        workspace_id=workspace_id,
        card_id=card_id,
        target=payload.status,
        reason=payload.reason,
    )


@router.post(
    "/cards/{card_id}/promote",
    response_model=TopicCardPromoteOut,
    summary="选定一张卡并推进选题七环",
    description=(
        "把卡置为 SELECTED，并创建一个 expand_topics 任务（seed_type=direction，"
        "方向文本 = 标题 + 判断 + 受众）。幂等：重复调用返回同一个任务。"
    ),
)
async def promote_card(
    workspace_id: UUID,
    card_id: UUID,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: TopicWrite,
) -> TopicCardPromoteOut:
    return await topic_ledger_service.promote_card(
        session, workspace_id=workspace_id, card_id=card_id, user_id=user_id
    )


# ------------------------------------------------------------------ 内容缺口


@router.get(
    "/gaps",
    response_model=TopicGapOut,
    summary="内容缺口：竞品在问、我还没答",
    description=(
        "竞品评论抽出的受众问题（source_ref.owner=competitor，仍 OPEN）对照我的覆盖集"
        "（自己的号 / 手动录入的问题，以及所有 ANSWERED 的问题）；相似度（字符二元组 Jaccard）"
        "低于阈值的算缺口，按被问次数降序。"
    ),
)
async def list_topic_gaps(
    workspace_id: UUID,
    session: WorkspaceDb,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    min_frequency: Annotated[int, Query(ge=1, le=100)] = 1,
) -> TopicGapOut:
    return await topic_gap_service.list_gaps(
        session, workspace_id=workspace_id, limit=limit, min_frequency=min_frequency
    )


# ------------------------------------------------------------------ 体检


@router.get("/health", response_model=LedgerHealthOut, summary="选题账本组合体检")
async def ledger_health(
    workspace_id: UUID,
    session: WorkspaceDb,
    window_days: Annotated[int, Query(ge=1, le=365)] = 30,
) -> LedgerHealthOut:
    return await topic_ledger_service.ledger_health(
        session, workspace_id=workspace_id, window_days=window_days
    )
