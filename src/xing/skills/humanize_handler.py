"""Worker handler: run style.humanize and persist a new content version."""

from __future__ import annotations

from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import select

from xing.db.worker import WorkerSession
from xing.models.content import Content, ContentVersion
from xing.services import content_service
from xing.skills.runtime import run_skill
from xing.skills.tool_gateway import call_tool
from xing.worker.context import TaskContext
from xing.worker.handlers import handler

log = structlog.get_logger(__name__)

AGENT_NAME = "style.humanize"


def _uuid(value: Any, field: str) -> UUID | None:
    if value is None:
        return None
    try:
        return UUID(str(value))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} 不是合法 UUID") from exc


async def _snapshot(task: TaskContext, content_id: UUID) -> dict[str, Any]:
    async with WorkerSession() as session:
        content = await session.scalar(
            select(Content).where(
                Content.id == content_id,
                Content.workspace_id == task.workspace_id,
                Content.deleted_at.is_(None),
            )
        )
        if content is None:
            raise ValueError("内容不存在或不属于当前工作区")
        version = await session.scalar(
            select(ContentVersion)
            .where(
                ContentVersion.content_id == content.id,
                ContentVersion.workspace_id == task.workspace_id,
            )
            .order_by(ContentVersion.version_number.desc())
            .limit(1)
        )
        if version is None:
            raise ValueError("内容还没有正文版本")
        return {
            "title": content.title,
            "body": version.body,
            "version_number": int(version.version_number),
            "created_by": content.created_by,
        }


@handler("humanize_content")
async def humanize_content(task: TaskContext) -> dict[str, Any]:
    """Generate a naturalized draft through style.humanize and save it as a new version."""
    content_id = _uuid(task.input.get("content_id"), "content_id")
    if content_id is None:
        raise ValueError("humanize_content 需要 input.content_id")

    before = await _snapshot(task, content_id)
    instruction = str(task.input.get("instruction") or "").strip()
    skill_input: dict[str, Any] = {"source_asset_id": str(content_id)}
    if instruction:
        skill_input["instruction"] = instruction

    result = await run_skill(
        workspace_id=task.workspace_id,
        skill_key="style.humanize",
        input_data=skill_input,
        task_id=task.id,
        goal=f"去 AI 味改写: {content_id}",
        attempt=task.attempt,
    )
    output = result.output
    body = str(output.get("body") or "").strip()
    title = str(output.get("title") or before["title"]).strip()[:300]
    if not body:
        raise ValueError("style.humanize 返回了空正文")

    actor_id = task.created_by or before["created_by"]
    if actor_id is None:
        raise ValueError("humanize_content 找不到操作者")
    unchanged = body == str(before["body"]).strip() and title == before["title"]
    fact_check: dict[str, Any] | None = None
    version_number = int(before["version_number"])

    if not unchanged:
        # Compare only the revised prose. ``changes`` and ``self_check`` may
        # mention numbers in explanations and should not be treated as content.
        try:
            fact_check = await call_tool(
                workspace_id=task.workspace_id,
                run_id=result.run_id,
                skill_run_id=result.id,
                tool_key="fact.check",
                payload={
                    "source_asset_id": str(content_id),
                    "output": {"title": title, "body": body},
                },
                allowlist=("fact.check",),
            )
        except Exception as exc:  # noqa: BLE001 - technical failure is recorded as unchecked
            fact_check = {
                "checked": False,
                "error": {"code": type(exc).__name__, "message": str(exc)[:1000]},
            }

        async with WorkerSession() as session:
            updated = await content_service.add_version(
                session,
                workspace_id=task.workspace_id,
                content_id=content_id,
                user_id=actor_id,
                body=body,
                title=title,
                change_summary="去 AI 味改写：style.humanize",
                extra_metadata={
                    "task_id": str(task.id),
                    "run_id": str(result.run_id),
                    "agent": AGENT_NAME,
                    "skill_key": "style.humanize",
                    "skill_run_id": str(result.id),
                    "base_version": int(before["version_number"]),
                    "changed_by_role": "machine",
                    "changes": output.get("changes", []),
                    "self_check": output.get("self_check", {}),
                    "fact_check": fact_check,
                },
            )
        version_number = int(updated.current_version_number)

    log.info(
        "style.humanize.completed",
        content_id=str(content_id),
        version_number=version_number,
        changed=not unchanged,
        skill_run_id=str(result.id),
    )
    return {
        "content_id": str(content_id),
        "version_number": version_number,
        "changed": not unchanged,
        "skill_run_id": str(result.id),
        "fact_check": fact_check,
    }


__all__ = ["AGENT_NAME", "humanize_content"]