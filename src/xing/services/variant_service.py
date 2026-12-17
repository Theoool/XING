"""Variant-group operations and Recipe-driven variant enqueueing."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.errors import ApiError
from xing.models.content import Content
from xing.recipes.schema import SchemaError, validate
from xing.schemas.asset import AssetOut, VariantGenerate, VariantGroupOut
from xing.schemas.conversation import TaskRef
from xing.schemas.task import TaskCreate
from xing.services import acl_service, asset_service, recipe_service, task_service


def _recipe_params(payload: VariantGenerate) -> dict[str, Any]:
    params = dict(payload.params or {})
    if "source_asset_id" in params:
        raise ApiError(422, "VARIANT_PARAMS_INVALID", "source_asset_id 由服务端设置")
    if payload.instruction is not None:
        params["instruction"] = payload.instruction
    if payload.audience is not None:
        params["audience"] = payload.audience
    params["target_format"] = payload.asset_type
    return params


async def enqueue_variant(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    content_id: UUID,
    user_id: UUID,
    payload: VariantGenerate,
) -> TaskRef:
    await asset_service.get_asset(session, workspace_id=workspace_id, content_id=content_id)
    recipe = await recipe_service.get_recipe(
        session, workspace_id=workspace_id, key=payload.recipe_key
    )
    params = _recipe_params(payload)
    try:
        validate({"source_asset_id": str(content_id), **params}, recipe.version.input_schema)
    except SchemaError as exc:
        raise ApiError(
            422,
            "VARIANT_PARAMS_INVALID",
            f"变体参数不符合配方表单：{exc}",
            details={"path": exc.path, "message": exc.message},
        ) from exc
    task = await task_service.create_task(
        session,
        workspace_id=workspace_id,

        created_by=user_id,
        payload=TaskCreate(
            task_type="write_variant",
            priority=10,
            input={
                "source_asset_id": str(content_id),
                "user_id": str(user_id),
                "asset_type": payload.asset_type,
                "recipe_key": payload.recipe_key,
                "params": params,
                "collection_id": str(payload.collection_id) if payload.collection_id else None,
            },
        ),
    )
    return TaskRef(task_id=task.id, dedup_key=task.dedup_key)


async def detach_variant(
    session: AsyncSession, *, workspace_id: UUID, content_id: UUID
) -> AssetOut:
    content = await session.scalar(
        select(Content).where(
            Content.id == content_id,
            Content.workspace_id == workspace_id,
            Content.deleted_at.is_(None),
        )
    )
    if content is None:
        raise ApiError(404, "ASSET_NOT_FOUND", "资产不存在")
    acl_service.require(
        await acl_service.can_write_content(session, content_id),
        action="修改",
        resource="资产",
    )
    if content.variant_group_id is None:
        if content.detached_at is not None:
            return await asset_service.get_asset(
                session, workspace_id=workspace_id, content_id=content_id
            )
        raise ApiError(409, "NOT_A_VARIANT", "这篇资产不在任何变体组里")
    content.variant_group_id = None
    content.detached_at = datetime.now(UTC)
    await session.commit()
    await session.refresh(content)
    return AssetOut.model_validate(content)


async def get_variant_group(
    session: AsyncSession, *, workspace_id: UUID, content_id: UUID
) -> VariantGroupOut:
    content = await session.scalar(
        select(Content).where(
            Content.id == content_id,
            Content.workspace_id == workspace_id,
            Content.deleted_at.is_(None),
        )
    )
    if content is None:
        raise ApiError(404, "ASSET_NOT_FOUND", "资产不存在")
    group_id = content.variant_group_id or content.id
    rows = (
        await session.execute(
            select(Content)
            .where(
                Content.workspace_id == workspace_id,
                Content.deleted_at.is_(None),
                or_(Content.id == group_id, Content.variant_group_id == group_id),
            )
            .order_by(Content.created_at.asc())
        )
    ).scalars().all()
    root = next((row for row in rows if row.id == group_id), content)
    members = [AssetOut.model_validate(row) for row in rows if row.id != root.id]
    return VariantGroupOut(root=AssetOut.model_validate(root), members=members)


__all__ = ["detach_variant", "enqueue_variant", "get_variant_group"]
