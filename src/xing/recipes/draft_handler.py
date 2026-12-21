"""Worker handler: BRIEF asset + evidence -> ARTICLE draft asset."""

from __future__ import annotations

import re
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import select

from xing.content import segments as segment_tools
from xing.db.worker import WorkerSession
from xing.models.asset import AssetEvent
from xing.models.content import Content, ContentStatus, ContentVersion
from xing.recipes.runtime import run_recipe
from xing.recipes.tool_gateway import call_tool
from xing.recipes.variant_handler import _collect_quotes
from xing.worker.context import TaskContext
from xing.worker.handlers import handler

log = structlog.get_logger(__name__)


def _compact(text: str) -> str:
    return re.sub(r"\s+", "", text or "")


@handler("write_article_draft")
async def write_article_draft(task: TaskContext) -> dict[str, Any]:
    raw_user = task.input.get("user_id")
    raw_brief = task.input.get("brief_asset_id")
    if not raw_user or not raw_brief:
        raise ValueError("write_article_draft 需要 user_id 和 brief_asset_id")
    user_id = UUID(str(raw_user))
    brief_id = UUID(str(raw_brief))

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
        recipe_key="article.draft",
        input_data={
            key: value
            for key, value in {
                "brief_asset_id": str(brief_id),
                "instruction": task.input.get("instruction"),
                "target_chars": task.input.get("target_chars"),
            }.items()
            if value is not None
        },
        task_id=task.id,
        goal=f"生成文章初稿: {brief_id}",
        attempt=task.attempt,
    )
    output = result.output
    title = str(output["title"])[:300]
    body = str(output["body"])
    facts_used = output.get("facts_used", [])
    if not isinstance(facts_used, list) or not facts_used:
        raise ValueError("初稿没有引用任何来源事实")

    async with WorkerSession() as session:
        brief = await session.scalar(
            select(Content).where(
                Content.id == brief_id,
                Content.workspace_id == task.workspace_id,
                Content.deleted_at.is_(None),
            )
        )
        if brief is None:
            raise ValueError("简报资产不存在或不属于当前工作区")

    evidence = await call_tool(
        workspace_id=task.workspace_id,
        run_id=result.run_id,
        recipe_run_id=result.id,
        tool_key="brief.evidence",
        payload={"brief_asset_id": str(brief_id)},
        allowlist=("brief.evidence",),
    )
    source_text = _compact(
        "\n".join(
            [
                str(source.get("body", ""))
                + "\n"
                + "\n".join(str(atom.get("quote", "")) for atom in source.get("atoms", []))
                for source in evidence.get("sources", [])
            ]
        )
    )
    bad_quotes = [
        str(item.get("quote", ""))
        for item in facts_used
        if not isinstance(item, dict)
        or not str(item.get("quote", "")).strip()
        or _compact(str(item.get("quote", ""))) not in source_text
    ]
    if bad_quotes:
        raise ValueError(f"初稿引文不能回指来源: {bad_quotes[:3]}")
    fact_quotes = {
        _compact(str(item.get("quote", "")))
        for item in facts_used
        if isinstance(item, dict) and str(item.get("quote", "")).strip()
    }
    unknown_quotes = [
        f"{path}={quote!r}"
        for path, quote in _collect_quotes(output)
        if not quote.strip() or _compact(quote) not in fact_quotes
    ]
    if unknown_quotes:
        raise ValueError(f"初稿嵌套引文不在 facts_used 中: {unknown_quotes[:3]}")

    async with WorkerSession() as session:
        parent_version = await session.scalar(
            select(ContentVersion)
            .where(
                ContentVersion.content_id == brief.id,
                ContentVersion.workspace_id == task.workspace_id,
            )
            .order_by(ContentVersion.version_number.desc())
            .limit(1)
        )
        if parent_version is None:
            raise ValueError("简报资产没有正文版本")
        source_ids = (parent_version.extra_metadata or {}).get("source_asset_ids", [])
        child = Content(
            workspace_id=task.workspace_id,
            source_task_id=task.id,
            title=title,
            asset_type="ARTICLE",
            asset_kind="COMPOSED",
            summary=output.get("self_check", {}).get("summary"),
            content_type="ARTICLE",
            status=ContentStatus.DRAFT,
            visibility=brief.visibility,
            language=brief.language,
            source_type="GENERATED",
            source_ref=f"draft_from:{brief.id}",
            parent_asset_id=brief.id,
            collection_id=brief.collection_id,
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
                title=title,
                body=body,
                change_summary="配方初稿 article.draft",
                extra_metadata={
                    "brief_asset_id": str(brief.id),
                    "recipe_run_id": str(result.id),
                    "source_asset_ids": source_ids,
                    "facts_used": facts_used,
                    "self_check": output.get("self_check", {}),
                    "target_chars": task.input.get("target_chars"),
                    "segments": [
                        {
                            "index": segment.index,
                            "kind": segment.kind,
                            "hash": segment.hash,
                            "text": segment.text,
                        }
                        for segment in segment_tools.split(body)
                    ],
                },
                created_by=user_id,
            )
        )
        session.add(
            AssetEvent(
                workspace_id=task.workspace_id,
                content_id=child.id,
                event_type="DRAFT_CREATED",
                payload={
                    "brief_asset_id": str(brief.id),
                    "source_asset_ids": source_ids,
                    "recipe_run_id": str(result.id),
                },
            )
        )
        await session.commit()
        child_id = child.id

    log.info(
        "article_draft.created",
        content_id=str(child_id),
        brief_asset_id=str(brief_id),
        recipe_run_id=str(result.id),
    )
    return {"content_id": str(child_id), "recipe_run_id": str(result.id)}
