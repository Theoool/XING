"""API 模型连接管理。"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Response, status

from xing.agents.provider_presets import public_presets
from xing.api.deps import CurrentUser, UserDb, WorkspaceCtx, WorkspaceDb, WorkspaceUpdate
from xing.schemas.model_connection import (
    ModelConnectionCreate,
    ModelConnectionOut,
    ModelConnectionTestOut,
    ModelConnectionTestRequest,
    ModelConnectionUpdate,
    ProviderPresetOut,
    WorkspaceModelSettingsOut,
    WorkspaceModelSettingsUpdate,
)
from xing.services import model_connection_service

router = APIRouter(prefix="/me/model-connections", tags=["model-connections"])
workspace_router = APIRouter(
    prefix="/workspaces/{workspace_id}/model-connections", tags=["model-connections"]
)
settings_router = APIRouter(
    prefix="/workspaces/{workspace_id}/model-settings", tags=["model-connections"]
)


@router.get("/providers", response_model=list[ProviderPresetOut], summary="模型厂商预设")
async def list_providers() -> list[ProviderPresetOut]:
    return [
        ProviderPresetOut(
            key=str(item["key"]),
            label=str(item["label"]),
            base_url=str(item["base_url"]) if item["base_url"] else None,
            requires_base_url=bool(item["requires_base_url"]),
        )
        for item in public_presets()
    ]


@router.get("", response_model=list[ModelConnectionOut], summary="我的模型连接")
async def list_my_connections(user: CurrentUser, session: UserDb) -> list[ModelConnectionOut]:
    return await model_connection_service.list_connections(
        session, owner_type="USER", owner_id=user.id
    )


@router.post("", response_model=ModelConnectionOut, status_code=201, summary="新增模型连接")
async def create_my_connection(
    payload: ModelConnectionCreate, user: CurrentUser, session: UserDb
) -> ModelConnectionOut:
    return await model_connection_service.create_connection(
        session,
        owner_type="USER",
        owner_id=user.id,
        user_id=user.id,
        payload=payload,
    )


@router.patch("/{connection_id}", response_model=ModelConnectionOut, summary="修改模型连接")
async def update_my_connection(
    connection_id: UUID,
    payload: ModelConnectionUpdate,
    user: CurrentUser,
    session: UserDb,
) -> ModelConnectionOut:
    return await model_connection_service.update_connection(
        session,
        owner_type="USER",
        owner_id=user.id,
        connection_id=connection_id,
        payload=payload,
    )


@router.delete("/{connection_id}", status_code=204, summary="删除模型连接")
async def delete_my_connection(
    connection_id: UUID, user: CurrentUser, session: UserDb
) -> Response:
    await model_connection_service.delete_connection(
        session, owner_type="USER", owner_id=user.id, connection_id=connection_id
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{connection_id}/test", response_model=ModelConnectionTestOut, summary="测试连接")
async def test_my_connection(
    connection_id: UUID,
    payload: ModelConnectionTestRequest,
    user: CurrentUser,
    session: UserDb,
) -> ModelConnectionTestOut:
    return await model_connection_service.test_connection(
        session,
        owner_type="USER",
        owner_id=user.id,
        connection_id=connection_id,
        payload=payload,
    )


@router.post("/{connection_id}/default", response_model=ModelConnectionOut, summary="设为默认")
async def set_my_default(
    connection_id: UUID, user: CurrentUser, session: UserDb
) -> ModelConnectionOut:
    return await model_connection_service.set_default(
        session, owner_type="USER", owner_id=user.id, connection_id=connection_id
    )


@workspace_router.get("", response_model=list[ModelConnectionOut], summary="工作区模型连接")
async def list_workspace_connections(
    workspace_id: UUID, session: WorkspaceDb, _ctx: WorkspaceCtx
) -> list[ModelConnectionOut]:
    return await model_connection_service.list_connections(
        session, owner_type="WORKSPACE", owner_id=workspace_id
    )


@workspace_router.post(
    "", response_model=ModelConnectionOut, status_code=201, summary="新增工作区模型连接"
)
async def create_workspace_connection(
    workspace_id: UUID,
    payload: ModelConnectionCreate,
    session: WorkspaceDb,
    _perm: WorkspaceUpdate,
) -> ModelConnectionOut:
    return await model_connection_service.create_connection(
        session,
        owner_type="WORKSPACE",
        owner_id=workspace_id,
        user_id=_perm.user_id,
        payload=payload,
    )


@workspace_router.patch(
    "/{connection_id}", response_model=ModelConnectionOut, summary="修改工作区模型连接"
)
async def update_workspace_connection(
    workspace_id: UUID,
    connection_id: UUID,
    payload: ModelConnectionUpdate,
    session: WorkspaceDb,
    _perm: WorkspaceUpdate,
) -> ModelConnectionOut:
    return await model_connection_service.update_connection(
        session,
        owner_type="WORKSPACE",
        owner_id=workspace_id,
        connection_id=connection_id,
        payload=payload,
    )


@workspace_router.delete("/{connection_id}", status_code=204, summary="删除工作区模型连接")
async def delete_workspace_connection(
    workspace_id: UUID,
    connection_id: UUID,
    session: WorkspaceDb,
    _perm: WorkspaceUpdate,
) -> Response:
    await model_connection_service.delete_connection(
        session, owner_type="WORKSPACE", owner_id=workspace_id, connection_id=connection_id
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@workspace_router.post(
    "/{connection_id}/test", response_model=ModelConnectionTestOut, summary="测试工作区连接"
)
async def test_workspace_connection(
    workspace_id: UUID,
    connection_id: UUID,
    payload: ModelConnectionTestRequest,
    session: WorkspaceDb,
    _perm: WorkspaceUpdate,
) -> ModelConnectionTestOut:
    return await model_connection_service.test_connection(
        session,
        owner_type="WORKSPACE",
        owner_id=workspace_id,
        connection_id=connection_id,
        payload=payload,
    )


@workspace_router.post(
    "/{connection_id}/default", response_model=ModelConnectionOut, summary="设为工作区默认"
)
async def set_workspace_default(
    workspace_id: UUID,
    connection_id: UUID,
    session: WorkspaceDb,
    _perm: WorkspaceUpdate,
) -> ModelConnectionOut:
    return await model_connection_service.set_default(
        session, owner_type="WORKSPACE", owner_id=workspace_id, connection_id=connection_id
    )


@settings_router.get("", response_model=WorkspaceModelSettingsOut, summary="工作区模型设置")
async def get_workspace_model_settings(
    workspace_id: UUID, session: WorkspaceDb, _ctx: WorkspaceCtx
) -> WorkspaceModelSettingsOut:
    return await model_connection_service.get_workspace_settings(
        session, workspace_id=workspace_id
    )


@settings_router.put("", response_model=WorkspaceModelSettingsOut, summary="更新工作区向量模型")
async def update_workspace_model_settings(
    workspace_id: UUID,
    payload: WorkspaceModelSettingsUpdate,
    session: WorkspaceDb,
    _perm: WorkspaceUpdate,
) -> WorkspaceModelSettingsOut:
    return await model_connection_service.update_workspace_settings(
        session, workspace_id=workspace_id, user_id=_perm.user_id, payload=payload
    )


__all__ = ["router", "settings_router", "workspace_router"]
