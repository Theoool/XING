"""IP Profile 接口。

没有「PUT 整条 Profile」：档案是版本化对象，改字段只能新增一版。所以这里
只有 ``PATCH``（增量）和 ``POST /versions``（整体替换成一份新快照），
两者都必须带 ``change_summary`` —— 半年后要能回答「为什么那时的定位是 A」。

``DELETE`` 只出现在支柱上，而且它不删行，只把状态打成 ``ARCHIVED``。
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Response, status

from xing.api.deps import CurrentUserId, ProfileWrite, WorkspaceDb
from xing.schemas.conversation import TaskRef
from xing.schemas.insight import OpinionAnalysisOut
from xing.schemas.profile import (
    OpinionPointOut,
    PillarCreate,
    PillarOut,
    PillarUpdate,
    ProfileCreate,
    ProfileDeriveRequest,
    ProfileDetailOut,
    ProfileOut,
    ProfilePatch,
    ProfileVersionCreate,
    ProfileVersionListOut,
    StyleProfileOut,
)
from xing.services import insight_service, ip_insight_service, ip_profile_service

router = APIRouter(prefix="/workspaces/{workspace_id}", tags=["ip-profiles"])


@router.post(
    "/ip-profiles",
    response_model=ProfileOut,
    status_code=201,
    summary="建立 IP 档案",
)
async def create_profile(
    workspace_id: UUID,
    payload: ProfileCreate,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _perm: ProfileWrite,
) -> ProfileOut:
    """一个工作区一条。第二条返回 409 而不是覆盖 —— 覆盖会悄悄丢掉历史。"""
    return await ip_profile_service.create_profile(
        session, workspace_id=workspace_id, user_id=user_id, payload=payload
    )


@router.get(
    "/ip-profiles/current",
    response_model=ProfileDetailOut,
    summary="当前 IP 档案（含在用支柱）",
)
async def get_current_profile(workspace_id: UUID, session: WorkspaceDb) -> ProfileDetailOut:
    profile = await ip_profile_service.get_current(session, workspace_id=workspace_id)
    pillars = await ip_profile_service.list_pillars(
        session, workspace_id=workspace_id, profile_id=profile.id
    )
    # 两个查询合成一个响应：界面只有一个加载点，不会先画「还没有支柱」再跳成对的。
    return ProfileDetailOut(**profile.model_dump(), pillars=pillars)


@router.post(
    "/ip-profiles/derive",
    response_model=ProfileOut,
    summary="从资产反推 IP 草稿",
)
async def derive_profile(
    workspace_id: UUID,
    payload: ProfileDeriveRequest,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _perm: ProfileWrite,
) -> ProfileOut:
    return await ip_insight_service.derive_profile(
        session, workspace_id=workspace_id, user_id=user_id, payload=payload
    )


@router.post(
    "/ip-profiles/style-profile",
    response_model=StyleProfileOut,
    summary="生成写作风格档案",
)
async def style_profile(
    workspace_id: UUID,
    payload: ProfileDeriveRequest,
    session: WorkspaceDb,
    _perm: ProfileWrite,
) -> StyleProfileOut:
    return await ip_insight_service.style_profile(
        session, workspace_id=workspace_id, requested=payload.asset_ids
    )


@router.post(
    "/ip-profiles/derive-evidence",
    response_model=TaskRef,
    status_code=202,
    summary="从资产反推带字段证据的画像",
)
async def derive_profile_evidence(
    workspace_id: UUID,
    payload: ProfileDeriveRequest,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _perm: ProfileWrite,
) -> TaskRef:
    return await insight_service.enqueue_profile_evidence(
        session, workspace_id=workspace_id, user_id=user_id, payload=payload
    )


@router.post(
    "/ip-profiles/opinion-analysis",
    response_model=TaskRef,
    status_code=202,
    summary="生成观点聚类与变化分析",
)
async def analyze_opinion_map(
    workspace_id: UUID,
    payload: ProfileDeriveRequest,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _perm: ProfileWrite,
) -> TaskRef:
    return await insight_service.enqueue_opinion_analysis(
        session, workspace_id=workspace_id, user_id=user_id, payload=payload
    )


@router.get(
    "/ip-profiles/opinion-analysis",
    response_model=OpinionAnalysisOut,
    summary="最新观点聚类与变化分析",
)
async def latest_opinion_analysis(
    workspace_id: UUID, session: WorkspaceDb
) -> OpinionAnalysisOut:
    return await insight_service.latest_opinion_analysis(
        session, workspace_id=workspace_id
    )


@router.get(
    "/ip-profiles/opinion-map",
    response_model=list[OpinionPointOut],
    summary="观点地图",
)
async def opinion_map(
    workspace_id: UUID,
    session: WorkspaceDb,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[OpinionPointOut]:
    return await ip_insight_service.opinion_map(
        session, workspace_id=workspace_id, limit=limit
    )


@router.patch(
    "/ip-profiles/{profile_id}",
    response_model=ProfileOut,
    summary="增量修改（生成新版本）",
)
async def patch_profile(
    workspace_id: UUID,
    profile_id: UUID,
    payload: ProfilePatch,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _perm: ProfileWrite,
) -> ProfileOut:
    """只传要改的字段。服务端在行锁内把它合并进当前快照，写成一版新的。"""
    return await ip_profile_service.patch_profile(
        session,
        workspace_id=workspace_id,
        profile_id=profile_id,
        user_id=user_id,
        payload=payload,
    )


@router.get(
    "/ip-profiles/{profile_id}/versions",
    response_model=list[ProfileVersionListOut],
    summary="档案版本历史",
)
async def list_profile_versions(
    workspace_id: UUID,
    profile_id: UUID,
    session: WorkspaceDb,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[ProfileVersionListOut]:
    """只读。要「回滚」只能把旧快照当底稿再提交一次，历史本身不动。"""
    return await ip_profile_service.list_versions(
        session, workspace_id=workspace_id, profile_id=profile_id, limit=limit
    )


@router.post(
    "/ip-profiles/{profile_id}/versions",
    response_model=ProfileOut,
    status_code=201,
    summary="新增档案版本（整体替换）",
)
async def add_profile_version(
    workspace_id: UUID,
    profile_id: UUID,
    payload: ProfileVersionCreate,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _perm: ProfileWrite,
) -> ProfileOut:
    return await ip_profile_service.add_version(
        session,
        workspace_id=workspace_id,
        profile_id=profile_id,
        user_id=user_id,
        payload=payload,
    )


# ---------------- 内容支柱 ----------------


@router.get(
    "/ip-profiles/{profile_id}/pillars",
    response_model=list[PillarOut],
    summary="内容支柱列表",
)
async def list_pillars(
    workspace_id: UUID,
    profile_id: UUID,
    session: WorkspaceDb,
    include_archived: Annotated[bool, Query()] = False,
) -> list[PillarOut]:
    return await ip_profile_service.list_pillars(
        session,
        workspace_id=workspace_id,
        profile_id=profile_id,
        include_archived=include_archived,
    )


@router.post(
    "/ip-profiles/{profile_id}/pillars",
    response_model=PillarOut,
    status_code=201,
    summary="新增内容支柱",
)
async def add_pillar(
    workspace_id: UUID,
    profile_id: UUID,
    payload: PillarCreate,
    session: WorkspaceDb,
    _perm: ProfileWrite,
) -> PillarOut:
    return await ip_profile_service.add_pillar(
        session, workspace_id=workspace_id, profile_id=profile_id, payload=payload
    )


@router.patch(
    "/ip-profiles/{profile_id}/pillars/{pillar_id}",
    response_model=PillarOut,
    summary="修改内容支柱",
)
async def update_pillar(
    workspace_id: UUID,
    profile_id: UUID,
    pillar_id: UUID,
    payload: PillarUpdate,
    session: WorkspaceDb,
    _perm: ProfileWrite,
) -> PillarOut:
    return await ip_profile_service.update_pillar(
        session,
        workspace_id=workspace_id,
        profile_id=profile_id,
        pillar_id=pillar_id,
        payload=payload,
    )


@router.delete(
    "/ip-profiles/{profile_id}/pillars/{pillar_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="归档内容支柱（不删行）",
)
async def archive_pillar(
    workspace_id: UUID,
    profile_id: UUID,
    pillar_id: UUID,
    session: WorkspaceDb,
    _perm: ProfileWrite,
) -> Response:
    """语义是「不再推荐这个方向」，不是「从没存在过」。

    历史选题的 ``fit_reason`` 存的是支柱名字，删行会让那些引用指向虚空；
    而支柱又不是版本化对象，没有别的地方能查到它曾经叫什么。
    """
    await ip_profile_service.archive_pillar(
        session, workspace_id=workspace_id, profile_id=profile_id, pillar_id=pillar_id
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
