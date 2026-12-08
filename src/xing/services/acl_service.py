"""Resource ACL service: visibility, grants and effective capabilities."""

from __future__ import annotations

from typing import Any, cast
from uuid import UUID

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import lazyload

from xing.core.errors import ApiError
from xing.models.acl import ResourceAcl
from xing.models.content import Content
from xing.models.core import User, WorkspaceMember
from xing.models.taxonomy import ContentCollection
from xing.schemas.acl import (
    PermissionGrantIn,
    PermissionGrantOut,
    PermissionsOut,
    PermissionsUpdate,
    ResourceCapability,
)

_ROLE_LABEL = {"OWNER": "所有者", "ADMIN": "管理员", "EDITOR": "编辑", "VIEWER": "只读"}


async def _capability(session: AsyncSession, function: str, resource_id: UUID) -> bool:
    return bool(await session.scalar(select(getattr(func.app, function)(resource_id))))


async def can_read_content(session: AsyncSession, content_id: UUID) -> bool:
    return await _capability(session, "can_read_content", content_id)


async def can_write_content(session: AsyncSession, content_id: UUID) -> bool:
    return await _capability(session, "can_write_content", content_id)


async def can_manage_content(session: AsyncSession, content_id: UUID) -> bool:
    return await _capability(session, "can_manage_content", content_id)


async def can_read_collection(session: AsyncSession, collection_id: UUID) -> bool:
    return await _capability(session, "can_read_collection", collection_id)


async def can_manage_collection(session: AsyncSession, collection_id: UUID) -> bool:
    return await _capability(session, "can_manage_collection", collection_id)


def require(flag: bool, *, action: str, resource: str) -> None:
    if not flag:
        raise ApiError(403, "RESOURCE_FORBIDDEN", f"没有权限{action}这个{resource}")


def require_read(flag: bool) -> None:
    if not flag:
        # 不暴露资源是否存在：与跨租户同一条语义。
        raise ApiError(404, "RESOURCE_NOT_FOUND", "资源不存在或无权访问")


async def _effective(
    session: AsyncSession, *, kind: str, resource_id: UUID
) -> list[ResourceCapability]:
    caps: list[ResourceCapability] = []
    prefix = "content" if kind == "CONTENT" else "collection"
    if await _capability(session, f"can_read_{prefix}", resource_id):
        caps.append("READ")
    if kind == "CONTENT" and await can_write_content(session, resource_id):
        caps.append("WRITE")
    if kind == "CONTENT" and await can_manage_content(session, resource_id):
        caps.append("MANAGE")
    if kind == "COLLECTION" and await can_manage_collection(session, resource_id):
        caps.extend(["WRITE", "MANAGE"])
    return caps


async def _grant_rows(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    kind: str,
    resource_id: UUID,
) -> list[PermissionGrantOut]:
    rows = (
        await session.execute(
            select(ResourceAcl).where(
                ResourceAcl.workspace_id == workspace_id,
                ResourceAcl.resource_type == kind,
                ResourceAcl.resource_id == resource_id,
            )
        )
    ).scalars().all()
    user_ids = {row.subject_user_id for row in rows if row.subject_user_id}
    names: dict[UUID, str] = {}
    if user_ids:
        names = dict(
            (
                await session.execute(
                    select(User.id, User.display_name).where(User.id.in_(user_ids))
                )
            ).all()
        )
    return [
        PermissionGrantOut(
            id=row.id,
            subject_type=cast("Any", row.subject_type),
            user_id=row.subject_user_id,
            role=row.subject_role,
            capability=cast("Any", row.capability),
            display_name=(
                names.get(row.subject_user_id)
                if row.subject_user_id
                else _ROLE_LABEL.get(row.subject_role or "", row.subject_role)
            ),
        )
        for row in rows
    ]


def _normalize_grants(grants: list[PermissionGrantIn]) -> list[PermissionGrantIn]:
    seen: set[tuple[str, str, str]] = set()
    clean: list[PermissionGrantIn] = []
    for grant in grants:
        if grant.subject_type == "USER":
            if grant.user_id is None or grant.role is not None:
                raise ApiError(422, "ACL_SUBJECT_INVALID", "USER 授权必须且只能提供 user_id")
            key = ("USER", str(grant.user_id), grant.capability)
        else:
            if grant.role is None or grant.user_id is not None:
                raise ApiError(422, "ACL_SUBJECT_INVALID", "ROLE 授权必须且只能提供 role")
            key = ("ROLE", grant.role, grant.capability)
        if key in seen:
            raise ApiError(422, "ACL_DUPLICATE_GRANT", "同一主体和权限不能重复授权")
        seen.add(key)
        clean.append(grant)
    return clean


async def _validate_subjects(
    session: AsyncSession, *, workspace_id: UUID, grants: list[PermissionGrantIn]
) -> None:
    for grant in grants:
        if grant.subject_type != "USER":
            continue
        exists = await session.scalar(
            select(WorkspaceMember.user_id).where(
                WorkspaceMember.workspace_id == workspace_id,
                WorkspaceMember.user_id == grant.user_id,
            )
        )
        if exists is None:
            raise ApiError(422, "ACL_SUBJECT_NOT_MEMBER", "只能授权给工作区成员")


async def _replace_grants(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    kind: str,
    resource_id: UUID,
    actor_id: UUID,
    grants: list[PermissionGrantIn],
) -> None:
    await session.execute(
        delete(ResourceAcl).where(
            ResourceAcl.workspace_id == workspace_id,
            ResourceAcl.resource_type == kind,
            ResourceAcl.resource_id == resource_id,
        )
    )
    session.add_all(
        [
            ResourceAcl(
                workspace_id=workspace_id,
                resource_type=kind,
                resource_id=resource_id,
                subject_type=grant.subject_type,
                subject_user_id=grant.user_id,
                subject_role=grant.role,
                capability=grant.capability,
                created_by=actor_id,
            )
            for grant in grants
        ]
    )


async def get_content_permissions(
    session: AsyncSession, *, workspace_id: UUID, content_id: UUID
) -> PermissionsOut:
    content = await session.scalar(
        select(Content).where(Content.id == content_id, Content.workspace_id == workspace_id)
    )
    if content is None:
        raise ApiError(404, "ASSET_NOT_FOUND", "资产不存在")
    require_read(await can_read_content(session, content_id))
    return PermissionsOut(
        resource_type="CONTENT",
        resource_id=content_id,
        visibility=cast("Any", content.visibility),
        effective_capabilities=await _effective(
            session, kind="CONTENT", resource_id=content_id
        ),
        grants=await _grant_rows(
            session, workspace_id=workspace_id, kind="CONTENT", resource_id=content_id
        ),
    )


async def set_content_permissions(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    content_id: UUID,
    actor_id: UUID,
    payload: PermissionsUpdate,
) -> PermissionsOut:
    content = (
        await session.execute(
            select(Content)
            .options(lazyload(Content.current_version))
            .where(Content.id == content_id, Content.workspace_id == workspace_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if content is None:
        raise ApiError(404, "ASSET_NOT_FOUND", "资产不存在")
    require(await can_manage_content(session, content_id), action="管理权限", resource="资产")
    grants = _normalize_grants(payload.grants)
    await _validate_subjects(session, workspace_id=workspace_id, grants=grants)
    if payload.visibility == "SHARED" and not grants:
        raise ApiError(422, "ACL_GRANTS_REQUIRED", "共享资源至少需要一条授权")
    if payload.visibility != "SHARED":
        grants = []
    await _replace_grants(
        session,
        workspace_id=workspace_id,
        kind="CONTENT",
        resource_id=content_id,
        actor_id=actor_id,
        grants=grants,
    )
    content.visibility = payload.visibility
    await session.commit()
    return await get_content_permissions(
        session, workspace_id=workspace_id, content_id=content_id
    )


async def get_collection_permissions(
    session: AsyncSession, *, workspace_id: UUID, collection_id: UUID
) -> PermissionsOut:
    collection = await session.scalar(
        select(ContentCollection).where(
            ContentCollection.id == collection_id,
            ContentCollection.workspace_id == workspace_id,
        )
    )
    if collection is None:
        raise ApiError(404, "COLLECTION_NOT_FOUND", "集合不存在")
    require_read(await can_read_collection(session, collection_id))
    return PermissionsOut(
        resource_type="COLLECTION",
        resource_id=collection_id,
        visibility=cast("Any", collection.visibility),
        effective_capabilities=await _effective(
            session, kind="COLLECTION", resource_id=collection_id
        ),
        grants=await _grant_rows(
            session, workspace_id=workspace_id, kind="COLLECTION", resource_id=collection_id
        ),
    )


async def set_collection_permissions(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    collection_id: UUID,
    actor_id: UUID,
    payload: PermissionsUpdate,
) -> PermissionsOut:
    collection = (
        await session.execute(
            select(ContentCollection)
            .where(
                ContentCollection.id == collection_id,
                ContentCollection.workspace_id == workspace_id,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if collection is None:
        raise ApiError(404, "COLLECTION_NOT_FOUND", "集合不存在")
    require(await can_manage_collection(session, collection_id), action="管理权限", resource="集合")
    grants = _normalize_grants(payload.grants)
    await _validate_subjects(session, workspace_id=workspace_id, grants=grants)
    if payload.visibility == "SHARED" and not grants:
        raise ApiError(422, "ACL_GRANTS_REQUIRED", "共享集合至少需要一条授权")
    if payload.visibility != "SHARED":
        grants = []
    await _replace_grants(
        session,
        workspace_id=workspace_id,
        kind="COLLECTION",
        resource_id=collection_id,
        actor_id=actor_id,
        grants=grants,
    )
    collection.visibility = payload.visibility
    await session.commit()
    return await get_collection_permissions(
        session, workspace_id=workspace_id, collection_id=collection_id
    )


__all__ = [
    "can_manage_collection",
    "can_manage_content",
    "can_read_collection",
    "can_read_content",
    "can_write_content",
    "get_collection_permissions",
    "get_content_permissions",
    "require",
    "require_read",
    "set_collection_permissions",
    "set_content_permissions",
]
