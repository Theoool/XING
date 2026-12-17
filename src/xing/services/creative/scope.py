"""Cohesive slice of creative_service: scope."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.errors import ApiError
from xing.models.content import Content
from xing.models.creative import (
    CreativeSession,
    CreativeSignal,
    ScopeMode,
)
from xing.models.strategy import Strategy, StrategyStatus, StrategyVersion
from xing.models.taxonomy import ContentAssetTag, ContentCollectionItem
from xing.models.topic import Topic
from xing.schemas.creative import (
    MAX_SCOPE_ASSETS,
    ScopeIn,
    ScopePreviewOut,
    SessionOut,
)


async def resolve_scope(session: AsyncSession, *, workspace_id: UUID, scope: ScopeIn) -> list[UUID]:
    """把范围声明解析成内容 id 列表。超过上限直接报错，不静默截断。"""
    if scope.mode == ScopeMode.TOPIC:
        return []
    if scope.mode == ScopeMode.COLLECTION:
        if not scope.ids:
            raise ApiError(400, "SCOPE_IDS_REQUIRED", "按集合选择时至少要给一个集合")
        member_ids = select(ContentCollectionItem.content_id).where(
            ContentCollectionItem.workspace_id == workspace_id,
            ContentCollectionItem.collection_id.in_(scope.ids),
        )
        rows = (
            (
                await session.execute(
                    select(Content.id)
                    .where(
                        Content.workspace_id == workspace_id,
                        Content.status != "ARCHIVED",
                        Content.deleted_at.is_(None),
                        or_(
                            Content.collection_id.in_(scope.ids),
                            Content.id.in_(member_ids),
                        ),
                    )
                    .distinct()
                )
            )
            .scalars()
            .all()
        )
        asset_ids = list(rows)
    elif scope.mode == ScopeMode.ALL:
        rows = (
            (
                await session.execute(
                    select(Content.id).where(
                        Content.workspace_id == workspace_id,
                        Content.status != "ARCHIVED",
                        Content.deleted_at.is_(None),
                    )
                )
            )
            .scalars()
            .all()
        )
        asset_ids = list(rows)
    elif scope.mode == ScopeMode.TAG:
        if not scope.ids:
            raise ApiError(400, "SCOPE_IDS_REQUIRED", "按标签选择时至少要给一个标签")
        rows = (
            (
                await session.execute(
                    select(Content.id)
                    .join(ContentAssetTag, ContentAssetTag.content_id == Content.id)
                    .where(
                        Content.workspace_id == workspace_id,
                        Content.status != "ARCHIVED",
                        Content.deleted_at.is_(None),
                        ContentAssetTag.tag_id.in_(scope.ids),
                    )
                    .distinct()
                )
            )
            .scalars()
            .all()
        )
        asset_ids = list(rows)
    else:  # ASSET
        if not scope.ids:
            raise ApiError(400, "SCOPE_IDS_REQUIRED", "按单篇选择时至少要给一篇")
        rows = (
            (
                await session.execute(
                    select(Content.id).where(
                        Content.workspace_id == workspace_id,
                        Content.id.in_(scope.ids),
                        Content.deleted_at.is_(None),
                    )
                )
            )
            .scalars()
            .all()
        )
        found = set(rows)
        missing = [str(item) for item in scope.ids if item not in found]
        if missing:
            raise ApiError(
                404,
                "CONTENT_NOT_FOUND",
                "有内容不存在或不属于当前工作区",
                details={"missing": missing},
            )
        # 保持用户给定的顺序：界面上的勾选顺序就是他心里的排序
        asset_ids = [item for item in scope.ids if item in found]

    if len(asset_ids) > MAX_SCOPE_ASSETS:
        raise ApiError(
            422,
            "SCOPE_TOO_LARGE",
            f"选了 {len(asset_ids)} 篇，单次会话最多 {MAX_SCOPE_ASSETS} 篇，请缩小范围",
            details={"count": len(asset_ids), "max": MAX_SCOPE_ASSETS},
        )
    return asset_ids


async def preview_scope(
    session: AsyncSession, *, workspace_id: UUID, scope: ScopeIn
) -> ScopePreviewOut:
    asset_ids = await resolve_scope(session, workspace_id=workspace_id, scope=scope)
    return ScopePreviewOut(asset_ids=asset_ids, count=len(asset_ids))


async def _signal_counts(session: AsyncSession, session_ids: list[UUID]) -> dict[UUID, int]:
    if not session_ids:
        return {}
    rows = (
        await session.execute(
            select(CreativeSignal.session_id, func.count())
            .where(CreativeSignal.session_id.in_(session_ids))
            .group_by(CreativeSignal.session_id)
        )
    ).all()
    return {row[0]: int(row[1]) for row in rows}


def _to_out(row: CreativeSession, signal_count: int) -> SessionOut:
    return SessionOut(
        id=row.id,
        goal=row.goal,
        audience=row.audience,
        format=row.format,
        status=row.status,
        source_scope=row.source_scope,
        topic_id=row.topic_id,
        research_mode=row.research_mode,
        resolved_count=len(row.resolved_asset_ids or []),
        signal_count=signal_count,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


async def _strategy_config(session: AsyncSession, workspace_id: UUID) -> dict[str, Any]:
    """当前生效战略的配置快照；没有就返回空字典。

    创意链路本来就不依赖战略（没有战略也能出题），所以这里不抛错 ——
    它只用来补齐受众与语气，缺了就退回中性兜底。
    """
    row = (
        await session.execute(
            select(StrategyVersion.strategy_config)
            .join(Strategy, Strategy.id == StrategyVersion.strategy_id)
            .where(
                Strategy.workspace_id == workspace_id,
                Strategy.status == StrategyStatus.ACTIVE,
                StrategyVersion.version_number == Strategy.current_version_number,
            )
            .limit(1)
        )
    ).first()
    return dict(row[0] or {}) if row is not None else {}


def _audience_from_strategy(config: dict[str, Any]) -> str:
    """从战略里取一个受众描述。

    取 ``strategy_config_for_system.target_audience`` 优先：那是喂给模型的那一份，
    与提示词里实际生效的措辞一致；完整版的 ``audience`` 往往是长段分析，不适合
    直接写进创意提示词。
    """
    compact = config.get("strategy_config_for_system")
    if isinstance(compact, dict):
        target = compact.get("target_audience")
        if isinstance(target, str) and target.strip():
            return target.strip()
    return ""


async def _resolve_audience(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    payload_audience: str | None,
    topic: Topic | None,
) -> str:
    """按「载荷 → 选题简报 → 生效战略」解析受众，取不到就拒绝。

    写死默认值的代价在这里体现得最清楚：有了默认值，这三条来源都可以不成立，
    而系统照样能跑，只是跑出来的东西是写给别人的。宁可在创建时失败一次，
    也不要产出一条方向错的创意链 —— 后面每一步都在放大这个错误。
    """
    explicit = (payload_audience or "").strip()
    if explicit:
        return explicit

    if topic is not None and isinstance(topic.brief, dict):
        from_topic = topic.brief.get("audience")
        if isinstance(from_topic, str) and from_topic.strip():
            return from_topic.strip()

    from_strategy = _audience_from_strategy(await _strategy_config(session, workspace_id))
    if from_strategy:
        return from_strategy

    raise ApiError(
        422,
        "SESSION_AUDIENCE_REQUIRED",
        "这条会话还没有受众：选题简报里没有，战略里也没有，请在创建时填写",
    )
