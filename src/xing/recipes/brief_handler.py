"""Worker handler: source-grounded article brief -> BRIEF content asset."""

from __future__ import annotations

from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import select

from xing.db.worker import WorkerSession
from xing.models.asset import AssetEvent
from xing.models.content import Content, ContentStatus, ContentVersion
from xing.recipes.runtime import run_recipe
from xing.schemas.brief import BriefDoc
from xing.worker.context import TaskContext
from xing.worker.handlers import handler

log = structlog.get_logger(__name__)


def _brief_markdown(brief: BriefDoc) -> str:
    lines = [
        f"# {brief.working_title}",
        "",
        f"> {brief.hook}",
        "",
        "## 核心判断",
        "",
        brief.thesis,
        "",
    ]
    lines.extend(["## 结构", ""])
    for index, section in enumerate(brief.outline, start=1):
        lines.extend(
            [
                f"### {index}. {section.heading}",
                "",
                section.purpose,
                "",
                *[f"- {point}" for point in section.key_points],
                "",
            ]
        )
    if brief.evidence_gaps:
        lines.extend(["## 材料缺口", "", *[f"- {gap}" for gap in brief.evidence_gaps], ""])
    return "\n".join(lines).strip() + "\n"


@handler("write_article_brief")
async def write_article_brief(task: TaskContext) -> dict[str, Any]:
    raw_user = task.input.get("user_id")
    raw_sources = task.input.get("source_asset_ids")
    if not raw_user or not isinstance(raw_sources, list) or not raw_sources:
        raise ValueError("write_article_brief 需要 user_id 和 source_asset_ids")
    user_id = UUID(str(raw_user))
    source_ids = [str(UUID(str(item))) for item in raw_sources]

    async with WorkerSession() as session:
        existing = (
            await session.execute(
                select(Content, ContentVersion)
                .join(
                    ContentVersion,
                    (ContentVersion.content_id == Content.id)
                    & (ContentVersion.version_number == Content.current_version_number),
                )
                .where(
                    Content.workspace_id == task.workspace_id,
                    Content.source_task_id == task.id,
                    Content.deleted_at.is_(None),
                )
                .limit(1)
            )
        ).first()
        if existing is not None:
            content, version = existing
            return {
                "content_id": str(content.id),
                "recipe_run_id": str((version.extra_metadata or {}).get("recipe_run_id") or ""),
                "reused": True,
            }

    result = await run_recipe(
        workspace_id=task.workspace_id,
        task_type=task.task_type,
        created_by=task.created_by,
        recipe_key="article.brief",
        input_data={
            key: value
            for key, value in {
                "topic": task.input.get("topic"),
                "objective": task.input.get("objective"),
                "audience": task.input.get("audience"),
                "source_asset_ids": source_ids,
                "channel": task.input.get("channel"),
                "instruction": task.input.get("instruction"),
            }.items()
            if value is not None
        },
        task_id=task.id,
        goal=f"生成文章简报: {task.input.get('topic', '')[:80]}",
        attempt=task.attempt,
    )
    brief = BriefDoc.model_validate(result.output)

    async with WorkerSession() as session:
        parent = await session.scalar(
            select(Content).where(
                Content.id == UUID(source_ids[0]),
                Content.workspace_id == task.workspace_id,
                Content.deleted_at.is_(None),
            )
        )
        if parent is None:
            raise ValueError("第一个来源资产不存在或不属于当前工作区")
        child = Content(
            workspace_id=task.workspace_id,
            source_task_id=task.id,
            title=brief.working_title,
            asset_type="BRIEF",
            asset_kind="COMPOSED",
            summary=brief.thesis,
            content_type="ARTICLE",
            status=ContentStatus.DRAFT,
            visibility=parent.visibility,
            language=parent.language,
            source_type="GENERATED",
            source_ref=f"brief_from:{parent.id}",
            parent_asset_id=parent.id,
            collection_id=parent.collection_id,
            current_version_number=1,
            lock_version=0,
            created_by=user_id,
        )
        session.add(child)
        await session.flush()
        session.add(
            ContentVersion(
                workspace_id=task.workspace_id,
                content_id=child.id,
                source_task_id=task.id,
                version_number=1,
                title=brief.working_title,
                body=_brief_markdown(brief),
                change_summary="配方创作简报 article.brief",
                extra_metadata={
                    "brief": brief.model_dump(mode="json"),
                    "recipe_run_id": str(result.id),
                    "source_asset_ids": source_ids,
                    "topic": task.input.get("topic"),
                    "objective": task.input.get("objective"),
                    "audience": task.input.get("audience"),
                    "channel": task.input.get("channel"),
                },
                created_by=user_id,
            )
        )
        session.add(
            AssetEvent(
                workspace_id=task.workspace_id,
                content_id=child.id,
                event_type="BRIEF_CREATED",
                payload={
                    "source_asset_ids": source_ids,
                    "recipe_run_id": str(result.id),
                },
            )
        )
        await session.commit()
        child_id = child.id

    log.info(
        "article_brief.created",
        content_id=str(child_id),
        source_count=len(source_ids),
        recipe_run_id=str(result.id),
    )
    return {"content_id": str(child_id), "recipe_run_id": str(result.id)}
