"""知识模板（KnowledgeTemplate）的 CRUD 服务。

从 ``knowledge_service`` 拆出的模板读写：列表、创建、更新、删除与使用计数。
``knowledge_service`` 仍以原名再导出，API 调用方不需要改。
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.errors import ApiError
from xing.models.knowledge import KnowledgeTemplate
from xing.schemas.knowledge import (
    KnowledgeTemplateCreate,
    KnowledgeTemplateOut,
    KnowledgeTemplateUpdate,
)


async def list_templates(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    kind: str | None = None,
    status: str | None = None,
    limit: int = 50,
) -> list[KnowledgeTemplateOut]:
    stmt = select(KnowledgeTemplate).where(KnowledgeTemplate.workspace_id == workspace_id)
    if kind is not None:
        stmt = stmt.where(KnowledgeTemplate.template_kind == kind)
    if status is not None:
        stmt = stmt.where(KnowledgeTemplate.status == status)
    rows = (
        await session.execute(
            stmt.order_by(
                KnowledgeTemplate.use_count.desc(), KnowledgeTemplate.created_at.desc()
            ).limit(limit)
        )
    ).scalars()
    return [KnowledgeTemplateOut.model_validate(row) for row in rows]


async def create_template(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    payload: KnowledgeTemplateCreate,
    user_id: UUID,
) -> KnowledgeTemplateOut:
    row = KnowledgeTemplate(
        workspace_id=workspace_id,
        name=payload.name.strip(),
        template_kind=payload.template_kind,
        skeleton=payload.skeleton,
        variables=payload.variables,
        example_content_id=payload.example_content_id,
        created_by=user_id,
    )
    try:
        async with session.begin_nested():
            session.add(row)
            await session.flush()
    except IntegrityError as exc:
        raise ApiError(409, "TEMPLATE_NAME_TAKEN", "同名模板已存在") from exc
    await session.refresh(row)
    return KnowledgeTemplateOut.model_validate(row)


async def update_template(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    template_id: UUID,
    payload: KnowledgeTemplateUpdate,
) -> KnowledgeTemplateOut:
    row = await session.get(KnowledgeTemplate, template_id)
    if row is None or row.workspace_id != workspace_id:
        raise ApiError(404, "TEMPLATE_NOT_FOUND", "没有这个模板")

    changes = payload.model_dump(exclude_unset=True)
    for field, value in changes.items():
        # example_content_id 允许显式传 null（取消关联）；其他字段为 null 时跳过。
        if value is None and field != "example_content_id":
            continue
        setattr(row, field, value)
    await session.flush()
    await session.refresh(row)
    return KnowledgeTemplateOut.model_validate(row)


async def delete_template(
    session: AsyncSession, *, workspace_id: UUID, template_id: UUID
) -> None:
    row = await session.get(KnowledgeTemplate, template_id)
    if row is None or row.workspace_id != workspace_id:
        raise ApiError(404, "TEMPLATE_NOT_FOUND", "没有这个模板")
    await session.delete(row)
    await session.flush()


async def use_template(
    session: AsyncSession, *, workspace_id: UUID, template_id: UUID
) -> KnowledgeTemplateOut:
    row = await session.get(KnowledgeTemplate, template_id)
    if row is None or row.workspace_id != workspace_id:
        raise ApiError(404, "TEMPLATE_NOT_FOUND", "没有这个模板")
    row.use_count += 1
    await session.flush()
    await session.refresh(row)
    return KnowledgeTemplateOut.model_validate(row)
