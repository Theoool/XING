"""Cohesive slice of creative_service: assets."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.models.content import Content, ContentVersion
from xing.models.creative import (
    CreativeIdea,
    CreativeSession,
    CreativeSignal,
    IdeaStatus,
)
from xing.models.knowledge import KnowledgeItem
from xing.models.topic import Topic
from xing.schemas.creative import (
    AssetCandidateOut,
    AssetPipelineOut,
)
from xing.services.creative.ideas import _is_uuid
from xing.services.creative.scope import _audience_from_strategy, _strategy_config


def _default_goal(config: dict[str, Any]) -> str:
    positioning = config.get("positioning")
    if isinstance(positioning, str) and positioning.strip():
        return f"从已有资产里找到能继续写的选题：{positioning.strip()[:120]}"
    account = config.get("account")
    if isinstance(account, dict):
        genre = account.get("genre")
        if isinstance(genre, str) and genre.strip():
            return f"从已有资产里找到能继续写的{genre.strip()}选题"
    return "从已有资产里找到能继续写、且有原文证据支撑的选题"


async def asset_pipeline_stats(session: AsyncSession, *, workspace_id: UUID) -> AssetPipelineOut:
    """资产派生链路的体检数据。

    ``asset_signals / asset_ideas`` 只统计 ASSET / HYBRID 会话；TOPIC 调研产出的
    信号和创意不属于资产派生，混进来会让用户误以为旧文已经被用上了。
    """
    live_assets = select(Content.id).where(
        Content.workspace_id == workspace_id,
        Content.status != "ARCHIVED",
        Content.deleted_at.is_(None),
    )
    assets_total = int(
        await session.scalar(select(func.count()).select_from(live_assets.subquery())) or 0
    )
    assets_with_body = int(
        await session.scalar(
            select(func.count(func.distinct(Content.id)))
            .select_from(Content)
            .join(
                ContentVersion,
                (ContentVersion.content_id == Content.id)
                & (ContentVersion.version_number == Content.current_version_number),
            )
            .where(
                Content.workspace_id == workspace_id,
                Content.status != "ARCHIVED",
                Content.deleted_at.is_(None),
            )
        )
        or 0
    )

    atom_rows = (
        await session.execute(
            select(KnowledgeItem.source_asset_id, func.count())
            .join(Content, Content.id == KnowledgeItem.source_asset_id)
            .where(
                KnowledgeItem.workspace_id == workspace_id,
                KnowledgeItem.source_asset_id.isnot(None),
                Content.deleted_at.is_(None),
                Content.status != "ARCHIVED",
            )
            .group_by(KnowledgeItem.source_asset_id)
        )
    ).all()
    assets_with_atoms = len({row[0] for row in atom_rows if row[1]})
    atoms_total = sum(int(row[1]) for row in atom_rows)

    atom_ids = select(KnowledgeItem.source_asset_id).where(
        KnowledgeItem.workspace_id == workspace_id,
        KnowledgeItem.source_asset_id.isnot(None),
    )
    missing_condition = (
        Content.workspace_id == workspace_id,
        Content.status != "ARCHIVED",
        Content.deleted_at.is_(None),
        Content.id.not_in(atom_ids),
    )
    missing_atom_count = int(
        await session.scalar(select(func.count()).select_from(Content).where(*missing_condition))
        or 0
    )
    missing_rows = (
        (
            await session.execute(
                select(Content.id)
                .where(*missing_condition)
                .order_by(Content.updated_at.desc())
                .limit(200)
            )
        )
        .scalars()
        .all()
    )
    missing_ids = [str(value) for value in missing_rows]

    asset_session_ids = select(CreativeSession.id).where(
        CreativeSession.workspace_id == workspace_id,
        CreativeSession.research_mode.in_(("ASSET", "HYBRID")),
    )
    asset_sessions = int(
        await session.scalar(select(func.count()).select_from(asset_session_ids.subquery())) or 0
    )
    asset_signals = int(
        await session.scalar(
            select(func.count())
            .select_from(CreativeSignal)
            .where(
                CreativeSignal.workspace_id == workspace_id,
                CreativeSignal.session_id.in_(asset_session_ids),
            )
        )
        or 0
    )
    asset_ideas = int(
        await session.scalar(
            select(func.count())
            .select_from(CreativeIdea)
            .where(
                CreativeIdea.workspace_id == workspace_id,
                CreativeIdea.status.in_((IdeaStatus.PROPOSED, IdeaStatus.SELECTED)),
                CreativeIdea.session_id.in_(asset_session_ids),
            )
        )
        or 0
    )
    latest = (
        await session.execute(
            select(CreativeSession.id, CreativeSession.status)
            .where(
                CreativeSession.workspace_id == workspace_id,
                CreativeSession.research_mode.in_(("ASSET", "HYBRID")),
            )
            .order_by(CreativeSession.created_at.desc())
            .limit(1)
        )
    ).first()

    config = await _strategy_config(session, workspace_id)
    audience = _audience_from_strategy(config) or None
    return AssetPipelineOut(
        assets_total=assets_total,
        assets_with_body=assets_with_body,
        assets_with_atoms=assets_with_atoms,
        atoms_total=atoms_total,
        missing_atom_count=missing_atom_count,
        missing_atom_asset_ids=missing_ids,
        asset_sessions=asset_sessions,
        asset_signals=asset_signals,
        asset_ideas=asset_ideas,
        latest_session_id=latest[0] if latest else None,
        latest_session_status=latest[1] if latest else None,
        default_audience=audience,
        default_goal=_default_goal(config),
    )


async def list_asset_candidates(
    session: AsyncSession, *, workspace_id: UUID, limit: int = 20
) -> list[AssetCandidateOut]:
    """把创意聚合成发现页可读的“资产派生候选”。

    只读 creative_ideas / creative_signals / topics，不新建生产任务。
    """
    ideas = (
        (
            await session.execute(
                select(CreativeIdea)
                .join(CreativeSession, CreativeSession.id == CreativeIdea.session_id)
                .where(
                    CreativeIdea.workspace_id == workspace_id,
                    CreativeIdea.status.in_((IdeaStatus.PROPOSED, IdeaStatus.SELECTED)),
                    # TOPIC 调研的创意属于选题线，不能算作资产派生。
                    CreativeSession.research_mode.in_(("ASSET", "HYBRID")),
                )
                .order_by(CreativeIdea.fit_score.desc(), CreativeIdea.created_at.desc())
                .limit(max(limit * 4, 40))
            )
        )
        .scalars()
        .all()
    )
    if not ideas:
        return []

    content_ids: set[UUID] = set()
    for idea in ideas:
        for raw in idea.source_asset_ids or []:
            try:
                content_ids.add(UUID(str(raw)))
            except (TypeError, ValueError):
                continue
    titles: dict[UUID, str] = {}
    if content_ids:
        titles = {
            row.id: row.title
            for row in (
                await session.execute(
                    select(Content).where(Content.id.in_(content_ids), Content.deleted_at.is_(None))
                )
            ).scalars()
        }

    promoted = {
        str(idea_id): topic_id
        for topic_id, idea_id in (
            await session.execute(
                select(Topic.id, Topic.brief["idea_id"].as_string()).where(
                    Topic.workspace_id == workspace_id,
                    Topic.brief.isnot(None),
                )
            )
        ).all()
        if idea_id
    }

    rows: list[AssetCandidateOut] = []
    for idea in ideas:
        basis = idea.basis if isinstance(idea.basis, dict) else {}
        signal_types = [str(item) for item in (basis.get("types") or [])]
        sources = [
            {"id": str(raw), "title": titles[UUID(str(raw))]}
            for raw in (idea.source_asset_ids or [])
            if _is_uuid(raw) and UUID(str(raw)) in titles
        ]
        # 来源资产全部已删除的创意不能继续当作「你的旧文派生」。
        if not sources:
            continue
        score = round(
            0.45 * idea.fit_score
            + 0.25 * idea.novelty_score
            + 0.15 * (100 - idea.risk_score)
            + 0.15 * (100 - idea.effort_score),
            2,
        )
        rows.append(
            AssetCandidateOut(
                id=idea.id,
                session_id=idea.session_id,
                title=idea.title,
                one_liner=idea.one_liner,
                thesis=idea.thesis,
                angle=idea.angle,
                why_now=idea.why_now,
                audience=idea.audience,
                fit_score=idea.fit_score,
                novelty_score=idea.novelty_score,
                risk_score=idea.risk_score,
                effort_score=idea.effort_score,
                score=score,
                signal_types=signal_types,
                evidence_count=len(idea.evidence_refs or []),
                source_assets=sources,
                status=idea.status,
                promoted_topic_id=promoted.get(str(idea.id)),
            )
        )
    rows.sort(key=lambda item: item.score, reverse=True)
    return rows[:limit]
