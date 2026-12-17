"""创作会话接口。

权限沿用 ``content:write``，不新增 ``creative:*``：角色表是按域划分的，
洞察属于内容生产的一部分，单独开一个权限会让「能写稿但不能找选题」这种
没人需要的组合出现在设置页里。

挖掘是异步的（p95 <60s，PRD §11.3），所以返回 202 + task_id；信号列表在
任务完成前后都可以查，完成任务前是空数组。
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Response

from xing.api.deps import ContentWrite, CurrentUserId, WorkspaceDb
from xing.schemas.conversation import TaskRef
from xing.schemas.creative import (
    AssetCandidateOut,
    AssetPipelineOut,
    CreativeBriefOut,
    CreativeBriefUpdate,
    CreativeFeedbackOut,
    IdeaOut,
    IdeaReject,
    IdeaUpdate,
    ScopeIn,
    ScopePreviewOut,
    SessionCreate,
    SessionDetailOut,
    SessionOut,
    SignalOut,
)
from xing.schemas.topic import TopicOut
from xing.services import creative_service, topic_service

router = APIRouter(prefix="/workspaces/{workspace_id}/creative", tags=["creative"])


@router.get(
    "/asset-pipeline",
    response_model=AssetPipelineOut,
    summary="资产派生链路体检",
)
async def asset_pipeline(
    workspace_id: UUID,
    session: WorkspaceDb,
) -> AssetPipelineOut:
    return await creative_service.asset_pipeline_stats(
        session, workspace_id=workspace_id
    )


@router.post("/scope/preview", response_model=ScopePreviewOut, summary="预览资产范围")
async def preview_scope(
    workspace_id: UUID,
    payload: ScopeIn,
    session: WorkspaceDb,
) -> ScopePreviewOut:
    return await creative_service.preview_scope(
        session, workspace_id=workspace_id, scope=payload
    )


@router.post("/sessions", response_model=SessionOut, status_code=201, summary="创建创作会话")
async def create_session(
    workspace_id: UUID,
    payload: SessionCreate,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: ContentWrite,
) -> SessionOut:
    return await creative_service.create_session(
        session, workspace_id=workspace_id, user_id=user_id, payload=payload
    )


@router.get("/sessions", response_model=list[SessionOut], summary="会话列表")
async def list_sessions(
    workspace_id: UUID,
    session: WorkspaceDb,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[SessionOut]:
    return await creative_service.list_sessions(
        session, workspace_id=workspace_id, limit=limit
    )


@router.get("/sessions/{session_id}", response_model=SessionDetailOut, summary="会话详情")
async def get_session(
    workspace_id: UUID,
    session_id: UUID,
    session: WorkspaceDb,
) -> SessionDetailOut:
    return await creative_service.get_session(
        session, workspace_id=workspace_id, session_id=session_id
    )


@router.post(
    "/sessions/{session_id}/mine",
    response_model=TaskRef,
    status_code=202,
    summary="挖掘信号",
)
async def mine(
    workspace_id: UUID,
    session_id: UUID,
    session: WorkspaceDb,
    _: ContentWrite,
    force: Annotated[
        bool, Query(description="已经挖过、要整体替换现有信号时置 true")
    ] = False,
) -> TaskRef:
    return await creative_service.enqueue_mining(
        session, workspace_id=workspace_id, session_id=session_id, force=force
    )


@router.get(
    "/sessions/{session_id}/signals",
    response_model=list[SignalOut],
    summary="信号列表",
)
async def list_signals(
    workspace_id: UUID,
    session_id: UUID,
    session: WorkspaceDb,
    signal_type: Annotated[str | None, Query(description="按类型筛选")] = None,
) -> list[SignalOut]:
    return await creative_service.list_signals(
        session,
        workspace_id=workspace_id,
        session_id=session_id,
        signal_type=signal_type,
    )


@router.post(
    "/sessions/{session_id}/ideas/generate",
    response_model=TaskRef,
    status_code=202,
    summary="生成创意",
)
async def generate_ideas(
    workspace_id: UUID,
    session_id: UUID,
    session: WorkspaceDb,
    _: ContentWrite,
    force: Annotated[
        bool, Query(description="已经出过一批、要整批替换未采纳的创意时置 true")
    ] = False,
) -> TaskRef:
    return await creative_service.enqueue_generation(
        session, workspace_id=workspace_id, session_id=session_id, force=force
    )


@router.get(
    "/sessions/{session_id}/ideas",
    response_model=list[IdeaOut],
    summary="创意列表",
)
async def list_ideas(
    workspace_id: UUID,
    session_id: UUID,
    session: WorkspaceDb,
    status: Annotated[str | None, Query(description="按状态筛选，如 PROPOSED")] = None,
) -> list[IdeaOut]:
    return await creative_service.list_ideas(
        session, workspace_id=workspace_id, session_id=session_id, status=status
    )


@router.get("/ideas/{idea_id}", response_model=IdeaOut, summary="创意详情")
async def get_idea(
    workspace_id: UUID, idea_id: UUID, session: WorkspaceDb
) -> IdeaOut:
    return await creative_service.get_idea(
        session, workspace_id=workspace_id, idea_id=idea_id
    )


@router.patch("/ideas/{idea_id}", response_model=IdeaOut, summary="编辑创意")
async def update_idea(
    workspace_id: UUID,
    idea_id: UUID,
    payload: IdeaUpdate,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: ContentWrite,
) -> IdeaOut:
    return await creative_service.update_idea(
        session,
        workspace_id=workspace_id,
        idea_id=idea_id,
        payload=payload,
        user_id=user_id,
    )


@router.post("/ideas/{idea_id}/select", response_model=IdeaOut, summary="采纳创意")
async def select_idea(
    workspace_id: UUID,
    idea_id: UUID,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: ContentWrite,
) -> IdeaOut:
    return await creative_service.select_idea(
        session, workspace_id=workspace_id, idea_id=idea_id, user_id=user_id
    )


@router.post("/ideas/{idea_id}/reject", response_model=IdeaOut, summary="拒绝创意")
async def reject_idea(
    workspace_id: UUID,
    idea_id: UUID,
    payload: IdeaReject,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: ContentWrite,
) -> IdeaOut:
    return await creative_service.reject_idea(
        session,
        workspace_id=workspace_id,
        idea_id=idea_id,
        payload=payload,
        user_id=user_id,
    )


@router.post(
    "/ideas/{idea_id}/brief",
    response_model=CreativeBriefOut,
    status_code=201,
    summary="从创意生成简报并排初稿",
)
async def create_brief(
    workspace_id: UUID,
    idea_id: UUID,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: ContentWrite,
    content_type: Annotated[str, Query(description="ARTICLE/VIDEO_SCRIPT 等")] = "ARTICLE",
) -> CreativeBriefOut:
    return await creative_service.create_brief(
        session,
        workspace_id=workspace_id,
        idea_id=idea_id,
        user_id=user_id,
        content_type=content_type,
    )


@router.get(
    "/ideas/{idea_id}/brief",
    response_model=CreativeBriefOut,
    summary="创意简报",
)
async def get_brief(
    workspace_id: UUID, idea_id: UUID, session: WorkspaceDb
) -> CreativeBriefOut:
    return await creative_service.get_brief(
        session, workspace_id=workspace_id, idea_id=idea_id
    )


@router.patch(
    "/ideas/{idea_id}/brief",
    response_model=CreativeBriefOut,
    summary="修改简报（留一个新版本）",
)
async def update_brief(
    workspace_id: UUID,
    idea_id: UUID,
    payload: CreativeBriefUpdate,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: ContentWrite,
) -> CreativeBriefOut:
    return await creative_service.update_brief(
        session,
        workspace_id=workspace_id,
        idea_id=idea_id,
        user_id=user_id,
        payload=payload,
    )



@router.get(
    "/ideas/{idea_id}/feedback",
    response_model=list[CreativeFeedbackOut],
    summary="创意评价历史",
)
async def list_feedback(
    workspace_id: UUID, idea_id: UUID, session: WorkspaceDb
) -> list[CreativeFeedbackOut]:
    return await creative_service.list_feedback(
        session, workspace_id=workspace_id, idea_id=idea_id
    )


@router.get("/asset-candidates", response_model=list[AssetCandidateOut], summary="资产派生候选")
async def list_asset_candidates(
    workspace_id: UUID,
    session: WorkspaceDb,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> list[AssetCandidateOut]:
    return await creative_service.list_asset_candidates(
        session, workspace_id=workspace_id, limit=limit
    )


@router.post(
    "/ideas/{idea_id}/promote-to-topic",
    response_model=TopicOut,
    status_code=201,
    summary="创意提升为选题",
)
async def promote_idea_to_topic(
    workspace_id: UUID,
    idea_id: UUID,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: ContentWrite,
) -> TopicOut:
    topic_id = await creative_service.promote_idea_to_topic(
        session, workspace_id=workspace_id, idea_id=idea_id
    )
    return await topic_service.get_topic(
        session, workspace_id=workspace_id, topic_id=topic_id
    )


@router.delete("/sessions/{session_id}", status_code=204, summary="删除创作会话")
async def delete_session(
    workspace_id: UUID,
    session_id: UUID,
    session: WorkspaceDb,
    _: ContentWrite,
) -> Response:
    await creative_service.delete_session(
        session, workspace_id=workspace_id, session_id=session_id
    )
    return Response(status_code=204)


@router.delete("/ideas/{idea_id}", status_code=204, summary="删除创意")
async def delete_idea(
    workspace_id: UUID,
    idea_id: UUID,
    session: WorkspaceDb,
    _: ContentWrite,
) -> Response:
    await creative_service.delete_idea(
        session, workspace_id=workspace_id, idea_id=idea_id
    )
    return Response(status_code=204)
