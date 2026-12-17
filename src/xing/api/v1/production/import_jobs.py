"""统一批量导入批次接口。

路径：``/workspaces/{workspace_id}/import-jobs``。

- 多 URL、多文件、ZIP 由内容写权限控制；
- OPML 与 RSS 条目批量导入属于 RSS 域，由事件写权限控制；
- 批次读取对所有 workspace 成员开放；取消/重试接受内容写或事件写任一权限。
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile

from xing.api.deps import (
    ContentWrite,
    CurrentUserId,
    EventWrite,
    WorkspaceContext,
    WorkspaceCtx,
    WorkspaceDb,
)
from xing.core.authz import Perm, has_permission
from xing.core.errors import ApiError
from xing.knowledge.parser import MAX_BYTES
from xing.schemas.asset import AssetKind, AssetType, AssetVisibility
from xing.schemas.import_job import (
    MAX_BATCH_FILES,
    ImportBatchOptions,
    ImportJobDetailOut,
    ImportJobKind,
    ImportJobOut,
    ImportJobStatus,
    ImportRssItemsCreate,
    ImportUrlBatchCreate,
)
from xing.services import import_service

router = APIRouter(
    prefix="/workspaces/{workspace_id}/import-jobs", tags=["import-jobs"]
)


async def _require_import_write(ctx: WorkspaceCtx) -> WorkspaceContext:
    if not (
        has_permission(ctx.role, Perm.CONTENT_WRITE)
        or has_permission(ctx.role, Perm.EVENT_WRITE)
    ):
        raise ApiError(
            403,
            "FORBIDDEN",
            f"当前角色（{ctx.role}）没有批量导入权限",
            details={"role": ctx.role},
        )
    return ctx


ImportWrite = Annotated[WorkspaceContext, Depends(_require_import_write)]


@router.post(
    "/urls",
    response_model=ImportJobDetailOut,
    status_code=201,
    summary="批量导入 URL",
)
async def create_url_batch(
    workspace_id: UUID,
    payload: ImportUrlBatchCreate,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: ContentWrite,
) -> ImportJobDetailOut:
    return await import_service.create_url_batch(
        session,
        workspace_id=workspace_id,
        user_id=user_id,
        payload=payload,
    )


@router.post(
    "/files",
    response_model=ImportJobDetailOut,
    status_code=201,
    summary="批量导入文件",
)
async def create_file_batch(
    workspace_id: UUID,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: ContentWrite,
    files: Annotated[list[UploadFile], File()],
    collection_id: Annotated[UUID | None, Form()] = None,
    parent_asset_id: Annotated[UUID | None, Form()] = None,
    visibility: Annotated[AssetVisibility, Form()] = "WORKSPACE",
    language: Annotated[str, Form(min_length=2, max_length=16)] = "zh",
    asset_type: Annotated[AssetType, Form()] = "ARTICLE",
    asset_kind: Annotated[AssetKind, Form()] = "SOURCE",
) -> ImportJobDetailOut:
    if len(files) > MAX_BATCH_FILES:
        raise ApiError(
            422, "TOO_MANY_FILES", f"一次最多导入 {MAX_BATCH_FILES} 个文件"
        )
    payloads: list[tuple[str, str, bytes]] = []
    total = 0
    for upload in files:
        data = await upload.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise ApiError(
                413,
                "FILE_TOO_LARGE",
                f"文件 {upload.filename or 'upload.bin'} 超过 "
                f"{MAX_BYTES // 1024 // 1024}MB",
            )
        total += len(data)
        if total > import_service.MAX_BATCH_TOTAL_BYTES:
            raise ApiError(
                413,
                "FILES_TOO_LARGE",
                f"本批文件总大小超过 "
                f"{import_service.MAX_BATCH_TOTAL_BYTES // 1024 // 1024}MB",
            )
        payloads.append(
            (
                upload.filename or "upload.bin",
                upload.content_type or "application/octet-stream",
                data,
            )
        )
    options = ImportBatchOptions(
        collection_id=collection_id,
        parent_asset_id=parent_asset_id,
        visibility=visibility,
        language=language,
        asset_type=asset_type,
        asset_kind=asset_kind,
    )
    return await import_service.create_file_batch(
        session,
        workspace_id=workspace_id,
        user_id=user_id,
        files=payloads,
        options=options,
    )


@router.post(
    "/zip",
    response_model=ImportJobDetailOut,
    status_code=201,
    summary="导入 ZIP 压缩包",
)
async def create_zip_batch(
    workspace_id: UUID,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: ContentWrite,
    file: Annotated[UploadFile, File()],
    collection_id: Annotated[UUID | None, Form()] = None,
    parent_asset_id: Annotated[UUID | None, Form()] = None,
    visibility: Annotated[AssetVisibility, Form()] = "WORKSPACE",
    language: Annotated[str, Form(min_length=2, max_length=16)] = "zh",
    asset_type: Annotated[AssetType, Form()] = "ARTICLE",
    asset_kind: Annotated[AssetKind, Form()] = "SOURCE",
) -> ImportJobDetailOut:
    data = await file.read(import_service.MAX_ZIP_FILE_BYTES + 1)
    if len(data) > import_service.MAX_ZIP_FILE_BYTES:
        raise ApiError(
            413,
            "FILE_TOO_LARGE",
            f"ZIP 文件超过 {import_service.MAX_ZIP_FILE_BYTES // 1024 // 1024}MB",
        )
    options = ImportBatchOptions(
        collection_id=collection_id,
        parent_asset_id=parent_asset_id,
        visibility=visibility,
        language=language,
        asset_type=asset_type,
        asset_kind=asset_kind,
    )
    return await import_service.create_zip_batch(
        session,
        workspace_id=workspace_id,
        user_id=user_id,
        filename=file.filename or "import.zip",
        data=data,
        options=options,
    )


@router.post(
    "/opml",
    response_model=ImportJobDetailOut,
    status_code=201,
    summary="导入 OPML 订阅列表",
)
async def create_opml_job(
    workspace_id: UUID,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: EventWrite,
    file: Annotated[UploadFile, File()],
) -> ImportJobDetailOut:
    data = await file.read(import_service.MAX_OPML_BYTES + 1)
    if len(data) > import_service.MAX_OPML_BYTES:
        raise ApiError(
            413,
            "FILE_TOO_LARGE",
            f"OPML 文件超过 {import_service.MAX_OPML_BYTES // 1024 // 1024}MB",
        )
    return await import_service.create_opml_job(
        session,
        workspace_id=workspace_id,
        user_id=user_id,
        filename=file.filename or "subscriptions.opml",
        data=data,
    )


@router.post(
    "/rss-items",
    response_model=ImportJobDetailOut,
    status_code=201,
    summary="批量导入 RSS 条目",
)
async def create_rss_items_job(
    workspace_id: UUID,
    payload: ImportRssItemsCreate,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: EventWrite,
) -> ImportJobDetailOut:
    return await import_service.create_rss_items_job(
        session,
        workspace_id=workspace_id,
        user_id=user_id,
        payload=payload,
    )


@router.get("", response_model=list[ImportJobOut], summary="导入批次列表")
async def list_import_jobs(
    workspace_id: UUID,
    session: WorkspaceDb,
    kind: ImportJobKind | None = None,
    status: ImportJobStatus | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[ImportJobOut]:
    return await import_service.list_jobs(
        session,
        workspace_id=workspace_id,
        kind=kind,
        status=status,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/{job_id}", response_model=ImportJobDetailOut, summary="导入批次详情"
)
async def get_import_job(
    workspace_id: UUID,
    job_id: UUID,
    session: WorkspaceDb,
) -> ImportJobDetailOut:
    return await import_service.get_job(
        session, workspace_id=workspace_id, job_id=job_id
    )


@router.post(
    "/{job_id}/cancel",
    response_model=ImportJobDetailOut,
    summary="取消导入批次",
)
async def cancel_import_job(
    workspace_id: UUID,
    job_id: UUID,
    session: WorkspaceDb,
    _: ImportWrite,
) -> ImportJobDetailOut:
    return await import_service.cancel_job(
        session, workspace_id=workspace_id, job_id=job_id
    )


@router.post(
    "/{job_id}/retry-failed",
    response_model=ImportJobDetailOut,
    summary="重试失败条目",
)
async def retry_failed_import_items(
    workspace_id: UUID,
    job_id: UUID,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: ImportWrite,
) -> ImportJobDetailOut:
    return await import_service.retry_failed_items(
        session,
        workspace_id=workspace_id,
        user_id=user_id,
        job_id=job_id,
    )
