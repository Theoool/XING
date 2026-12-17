"""内容资产接口。

路径：``/workspaces/{workspace_id}/assets``。
它与旧 ``/contents`` 并存：旧接口继续服务写作链，新接口服务资产工作台。
"""

from __future__ import annotations

from typing import Annotated
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, File, Form, Query, Response, UploadFile

from xing.api.deps import ContentWrite, CurrentUserId, WorkspaceDb
from xing.core.errors import ApiError
from xing.knowledge.parser import MAX_BYTES
from xing.schemas.acl import PermissionsOut, PermissionsUpdate
from xing.schemas.asset import (
    AssetBriefUpdate,
    AssetCreate,
    AssetImport,
    AssetImportOut,
    AssetOut,
    AssetReady,
    AssetUpdate,
    AssetUrlImport,
    AssetVariantCreate,
    AssetVisibility,
    FactCheckOut,
    TrashedAssetOut,
    TrashEmptyOut,
    VariantGenerate,
    VariantGroupOut,
)
from xing.schemas.content import ContentVersionCreate, ContentVersionOut
from xing.schemas.conversation import TaskRef
from xing.schemas.taxonomy import AssetTagOut, AssetTagsSet
from xing.services import (
    acl_service,
    asset_service,
    export_service,
    ingest_service,
    reindex_service,
    taxonomy_service,
    trash_service,
    variant_service,
)

router = APIRouter(prefix="/workspaces/{workspace_id}/assets", tags=["assets"])


@router.post("", response_model=AssetOut, status_code=201, summary="创建资产")
async def create_asset(
    workspace_id: UUID,
    payload: AssetCreate,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: ContentWrite,
) -> AssetOut:
    return await asset_service.create_asset(
        session, workspace_id=workspace_id, user_id=user_id, payload=payload
    )


@router.get("", response_model=list[AssetOut], summary="资产列表")
async def list_assets(
    workspace_id: UUID,
    session: WorkspaceDb,
    asset_type: str | None = None,
    asset_kind: str | None = None,
    status: str | None = None,
    collection_id: UUID | None = None,
    q: str | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[AssetOut]:
    return await asset_service.list_assets(
        session,
        workspace_id=workspace_id,
        asset_type=asset_type,
        asset_kind=asset_kind,
        status=status,
        collection_id=collection_id,
        q=q,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/import",
    response_model=AssetImportOut,
    status_code=201,
    summary="导入文本并建立索引",
    description="P0 先支持粘贴文本；文件/URL 复用同一套分块与向量化链路。",
)
async def import_asset(
    workspace_id: UUID,
    payload: AssetImport,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: ContentWrite,
) -> AssetImportOut:
    return await ingest_service.import_text(
        session, workspace_id=workspace_id, user_id=user_id, payload=payload
    )


@router.post(
    "/import-url",
    response_model=AssetImportOut,
    status_code=201,
    summary="从网页导入资产",
)
async def import_url(
    workspace_id: UUID,
    payload: AssetUrlImport,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: ContentWrite,
) -> AssetImportOut:
    return await ingest_service.import_url(
        session, workspace_id=workspace_id, user_id=user_id, payload=payload
    )


@router.post(
    "/import-file",
    response_model=AssetImportOut,
    status_code=201,
    summary="上传文件并建立索引",
)
async def import_file(
    workspace_id: UUID,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: ContentWrite,
    file: Annotated[UploadFile, File()],
    title: Annotated[str | None, Form(max_length=300)] = None,
    summary: Annotated[str | None, Form(max_length=2000)] = None,
    collection_id: Annotated[UUID | None, Form()] = None,
    parent_asset_id: Annotated[UUID | None, Form()] = None,
    visibility: Annotated[AssetVisibility, Form()] = "WORKSPACE",
    language: Annotated[str, Form(min_length=2, max_length=16)] = "zh",
) -> AssetImportOut:
    data = await file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ApiError(413, "FILE_TOO_LARGE", f"文件超过 {MAX_BYTES // 1024 // 1024}MB")
    return await ingest_service.import_file(
        session,
        workspace_id=workspace_id,
        user_id=user_id,
        filename=file.filename or "upload.bin",
        mime=file.content_type or "application/octet-stream",
        data=data,
        title=title,
        summary=summary,
        collection_id=collection_id,
        parent_asset_id=parent_asset_id,
        visibility=visibility,
        language=language,
    )


@router.get("/trash", response_model=list[TrashedAssetOut], summary="回收站列表")
async def list_trash(
    workspace_id: UUID,
    session: WorkspaceDb,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[TrashedAssetOut]:
    return await trash_service.list_trash(
        session, workspace_id=workspace_id, limit=limit
    )


@router.post("/trash/empty", response_model=TrashEmptyOut, summary="清空回收站")
async def empty_trash(
    workspace_id: UUID,
    session: WorkspaceDb,
    _: ContentWrite,
    confirm: Annotated[bool, Query(description="必须显式传 true")] = False,
) -> TrashEmptyOut:
    """清空回收站。

    必须放在 ``/{asset_id}`` 之前：``trash`` 不是合法 UUID，路径参数版本
    会把它当 id 解析并返回 422，用户看到的错误与真实原因完全无关。
    """
    if not confirm:
        raise ApiError(400, "CONFIRM_REQUIRED", "清空回收站需要二次确认：传 confirm=true")
    return await trash_service.empty_trash(session, workspace_id=workspace_id)


@router.get("/export", summary="整库导出 ZIP")
async def export_workspace(
    workspace_id: UUID,
    session: WorkspaceDb,
    user_id: CurrentUserId,
) -> Response:
    filename, payload = await export_service.export_workspace_zip(
        session, workspace_id=workspace_id, user_id=user_id
    )
    return Response(
        content=payload,
        media_type="application/zip",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"
        },
    )


@router.post(
    "/{asset_id}/reindex",
    response_model=TaskRef,
    status_code=202,
    summary="只重索当前资产",
)
async def reindex_asset(
    workspace_id: UUID,
    asset_id: UUID,
    session: WorkspaceDb,
    _: ContentWrite,
) -> TaskRef:
    return await reindex_service.enqueue_reindex(
        session, workspace_id=workspace_id, content_id=asset_id
    )


@router.get("/{asset_id}", response_model=AssetOut, summary="资产详情")
async def get_asset(workspace_id: UUID, asset_id: UUID, session: WorkspaceDb) -> AssetOut:
    return await asset_service.get_asset(
        session, workspace_id=workspace_id, content_id=asset_id
    )


@router.get("/{asset_id}/export", summary="单篇导出 Markdown")
async def export_asset(
    workspace_id: UUID,
    asset_id: UUID,
    session: WorkspaceDb,
    user_id: CurrentUserId,
) -> Response:
    filename, markdown = await export_service.export_single(
        session, workspace_id=workspace_id, content_id=asset_id, user_id=user_id
    )
    return Response(
        content=markdown,
        media_type="text/markdown; charset=utf-8",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"
        },
    )


@router.get("/{asset_id}/export/wechat", summary="单篇导出公众号 HTML")
async def export_wechat_asset(
    workspace_id: UUID,
    asset_id: UUID,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    include_title: Annotated[bool, Query(alias="with_title")] = True,
    include_summary: Annotated[bool, Query(alias="with_summary")] = True,
    template: Annotated[str, Query(description="排版模板 id，见 /wechat/templates")] = "paper",
) -> Response:
    filename, html = await export_service.export_wechat_html(
        session,
        workspace_id=workspace_id,
        content_id=asset_id,
        user_id=user_id,
        include_title=include_title,
        include_summary=include_summary,
        template=template,
    )
    return Response(
        content=html,
        media_type="text/html; charset=utf-8",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"
        },
    )


@router.delete("/{asset_id}", response_model=TrashedAssetOut, summary="移入回收站")
async def trash_asset(
    workspace_id: UUID,
    asset_id: UUID,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: ContentWrite,
    confirm: Annotated[bool, Query(description="必须显式传 true")] = False,
) -> TrashedAssetOut:
    if not confirm:
        raise ApiError(400, "CONFIRM_REQUIRED", "删除需要二次确认：传 confirm=true")
    content = await trash_service.trash_asset(
        session, workspace_id=workspace_id, content_id=asset_id, user_id=user_id
    )
    return trash_service.to_trashed_out(content)


@router.delete("/{asset_id}/purge", status_code=204, summary="彻底删除（不可恢复）")
async def purge_asset(
    workspace_id: UUID,
    asset_id: UUID,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: ContentWrite,
    confirm: Annotated[bool, Query(description="必须显式传 true")] = False,
) -> Response:
    if not confirm:
        raise ApiError(400, "CONFIRM_REQUIRED", "彻底删除不可恢复：传 confirm=true")
    await trash_service.purge_asset(
        session, workspace_id=workspace_id, content_id=asset_id, user_id=user_id
    )
    return Response(status_code=204)


@router.post(
    "/{asset_id}/trash/restore",
    response_model=AssetOut,
    summary="从回收站恢复",
)
async def restore_from_trash(
    workspace_id: UUID,
    asset_id: UUID,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: ContentWrite,
) -> AssetOut:
    await trash_service.restore_asset(
        session, workspace_id=workspace_id, content_id=asset_id, user_id=user_id
    )
    return await asset_service.get_asset(
        session, workspace_id=workspace_id, content_id=asset_id
    )


@router.patch("/{asset_id}", response_model=AssetOut, summary="更新资产元数据")
async def update_asset(
    workspace_id: UUID,
    asset_id: UUID,
    payload: AssetUpdate,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: ContentWrite,
) -> AssetOut:
    return await asset_service.update_asset(
        session,
        workspace_id=workspace_id,
        content_id=asset_id,
        user_id=user_id,
        payload=payload,
    )


@router.get(
    "/{asset_id}/versions",
    response_model=list[ContentVersionOut],
    summary="资产版本历史",
)
async def list_versions(
    workspace_id: UUID, asset_id: UUID, session: WorkspaceDb
) -> list[ContentVersionOut]:
    return await asset_service.list_versions(
        session, workspace_id=workspace_id, content_id=asset_id
    )


@router.post(
    "/{asset_id}/versions",
    response_model=AssetOut,
    status_code=201,
    summary="新增资产版本",
)
async def add_version(
    workspace_id: UUID,
    asset_id: UUID,
    payload: ContentVersionCreate,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: ContentWrite,
) -> AssetOut:
    extra: dict[str, object] | None = None
    if payload.source:
        if not payload.source.startswith("human:"):
            raise ApiError(
                422,
                "BAD_VERSION_SOURCE",
                "API 新增版本的 source 只接受 human: 前缀",
            )
        extra = {"source": payload.source, "changed_by_role": "human"}

    return await asset_service.add_version(
        session,
        workspace_id=workspace_id,
        content_id=asset_id,
        user_id=user_id,
        body=payload.body,
        title=payload.title,
        change_summary=payload.change_summary,
        extra_metadata=extra,
    )


@router.post(
    "/{asset_id}/variants",
    response_model=AssetOut,
    status_code=201,
    summary="从母资产生成变体",
)
async def create_variant(
    workspace_id: UUID,
    asset_id: UUID,
    payload: AssetVariantCreate,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: ContentWrite,
) -> AssetOut:
    return await asset_service.create_variant(
        session,
        workspace_id=workspace_id,
        content_id=asset_id,
        user_id=user_id,
        payload=payload,
    )


@router.get(
    "/{asset_id}/variants", response_model=list[AssetOut], summary="资产变体列表"
)
async def list_variants(
    workspace_id: UUID, asset_id: UUID, session: WorkspaceDb
) -> list[AssetOut]:
    return await asset_service.list_variants(
        session, workspace_id=workspace_id, content_id=asset_id
    )
@router.put(
    "/{asset_id}/brief",
    response_model=AssetOut,
    summary="更新 Brief 资产（新增版本）",
)
async def update_brief(
    workspace_id: UUID,
    asset_id: UUID,
    payload: AssetBriefUpdate,
    session: WorkspaceDb,
    _: ContentWrite,
) -> AssetOut:
    return await asset_service.update_brief(
        session, workspace_id=workspace_id, content_id=asset_id, payload=payload
    )


@router.post(
    "/{asset_id}/variants/generate",
    response_model=TaskRef,
    status_code=202,
    summary="用 Skill 生成变体",
)
async def generate_variant(
    workspace_id: UUID,
    asset_id: UUID,
    payload: VariantGenerate,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: ContentWrite,
) -> TaskRef:
    return await variant_service.enqueue_variant(
        session,
        workspace_id=workspace_id,
        content_id=asset_id,
        user_id=user_id,
        payload=payload,
    )


@router.post(
    "/{asset_id}/detach", response_model=AssetOut, summary="变体脱钩"
)
async def detach_variant(
    workspace_id: UUID,
    asset_id: UUID,
    session: WorkspaceDb,
    _: ContentWrite,
) -> AssetOut:
    return await variant_service.detach_variant(
        session, workspace_id=workspace_id, content_id=asset_id
    )


@router.get(
    "/{asset_id}/variant-group",
    response_model=VariantGroupOut,
    summary="查看变体组",
)
async def get_variant_group(
    workspace_id: UUID, asset_id: UUID, session: WorkspaceDb
) -> VariantGroupOut:
    return await variant_service.get_variant_group(
        session, workspace_id=workspace_id, content_id=asset_id
    )


@router.get(
    "/{asset_id}/fact-check",
    response_model=FactCheckOut,
    summary="当前版本事实检查结果",
)
async def get_fact_check(
    workspace_id: UUID, asset_id: UUID, session: WorkspaceDb
) -> FactCheckOut:
    return await asset_service.get_fact_check(
        session, workspace_id=workspace_id, content_id=asset_id
    )


@router.get(
    "/{asset_id}/tags", response_model=list[AssetTagOut], summary="资产标签"
)
async def list_asset_tags(
    workspace_id: UUID, asset_id: UUID, session: WorkspaceDb
) -> list[AssetTagOut]:
    return await taxonomy_service.list_asset_tags(
        session, workspace_id=workspace_id, content_id=asset_id
    )


@router.put(
    "/{asset_id}/tags", response_model=list[AssetTagOut], summary="设置资产标签"
)
async def set_asset_tags(
    workspace_id: UUID,
    asset_id: UUID,
    payload: AssetTagsSet,
    session: WorkspaceDb,
    _: ContentWrite,
) -> list[AssetTagOut]:
    return await taxonomy_service.set_asset_tags(
        session,
        workspace_id=workspace_id,
        content_id=asset_id,
        tag_ids=payload.tag_ids,
    )


@router.post("/{asset_id}/ready", response_model=AssetOut, summary="标记 READY（署名）")
async def mark_ready(
    workspace_id: UUID,
    asset_id: UUID,
    payload: AssetReady,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: ContentWrite,
) -> AssetOut:
    return await asset_service.mark_ready(
        session,
        workspace_id=workspace_id,
        content_id=asset_id,
        user_id=user_id,
        note=payload.note,
    )


@router.post("/{asset_id}/restore", response_model=AssetOut, summary="恢复归档资产")
async def restore_asset(
    workspace_id: UUID,
    asset_id: UUID,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: ContentWrite,
) -> AssetOut:
    return await asset_service.restore_asset(
        session, workspace_id=workspace_id, content_id=asset_id, user_id=user_id
    )


@router.post("/{asset_id}/archive", response_model=AssetOut, summary="归档资产")
async def archive_asset(
    workspace_id: UUID,
    asset_id: UUID,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: ContentWrite,
) -> AssetOut:
    return await asset_service.archive_asset(
        session, workspace_id=workspace_id, content_id=asset_id, user_id=user_id
    )



@router.get(
    "/{asset_id}/permissions",
    response_model=PermissionsOut,
    summary="资产权限",
)
async def get_asset_permissions(
    workspace_id: UUID, asset_id: UUID, session: WorkspaceDb
) -> PermissionsOut:
    return await acl_service.get_content_permissions(
        session, workspace_id=workspace_id, content_id=asset_id
    )


@router.put(
    "/{asset_id}/permissions",
    response_model=PermissionsOut,
    summary="替换资产权限",
)
async def set_asset_permissions(
    workspace_id: UUID,
    asset_id: UUID,
    payload: PermissionsUpdate,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: ContentWrite,
) -> PermissionsOut:
    return await acl_service.set_content_permissions(
        session,
        workspace_id=workspace_id,
        content_id=asset_id,
        actor_id=user_id,
        payload=payload,
    )
