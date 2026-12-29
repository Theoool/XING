"""Worker handler: run style.humanize and persist a new content version."""

from __future__ import annotations

from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import select

from xing.db.worker import WorkerSession
from xing.models.content import Content, ContentVersion
from xing.recipes.runtime import run_recipe
from xing.recipes.tool_gateway import call_tool
from xing.services import content_service, voice_service
from xing.style.slop import scan as scan_slop
from xing.worker.context import TaskContext
from xing.worker.handlers import handler

log = structlog.get_logger(__name__)

AGENT_NAME = "style.humanize"

#: 改写稿的 AI 腔评分仍 >= 这个值（MEDIUM / HIGH）时，再请模型重写一次。
#: flash 级模型有时把「重写」做成「改几个词」，程序复查一次比信任自评可靠。
RETRY_SCORE_THRESHOLD = 12
#: 一次去 AI 味最多跑两轮，避免把用户等待拖成分钟级。
MAX_ATTEMPTS = 2
#: Recipe input_schema 对 instruction 的长度上限（见 0083_style_humanize）。
INSTRUCTION_MAX_CHARS = 1000
#: Recipe input_schema 对 voice 的长度上限（见 0102_recipe_prompt_v2）。
VOICE_MAX_CHARS = 6000


def _retry_instruction(instruction: str, scan_result: dict[str, Any]) -> str:
    """给第二轮改写补一句可执行的反馈：还差多少分、命中了哪些模式。

    指令总长要压回 ``INSTRUCTION_MAX_CHARS`` 以内，否则会被 input_schema 拒绝；
    放不下时先截用户原话，而不是截掉反馈——后者才是这轮重试的原因。
    """
    patterns = [
        str(hit.get("pattern")) for hit in scan_result.get("hits") or [] if hit.get("pattern")
    ]
    hint = (
        f"【复查重写】上一轮改写后，程序仍检测到 AI 腔（score={scan_result.get('score')}"
        + (f"；命中：{'、'.join(patterns)}" if patterns else "")
        + "）。这一次请逐段用你自己的话重写：换说法、换语序、拆句合句，不要保留原句"
        "（专有名词、数字、引文除外），把命中的模式全部去掉，删掉升华式结尾。"
    )
    base = instruction.strip()
    room = INSTRUCTION_MAX_CHARS - len(hint) - 1
    if base and room >= 40:
        return base[:room].rstrip() + "\n" + hint
    if base:
        return base[:INSTRUCTION_MAX_CHARS]
    return hint[:INSTRUCTION_MAX_CHARS]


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
        voice = await voice_service.style_pack(
            session,
            workspace_id=task.workspace_id,
            content_type=content.content_type,
            budget=1800,
        )
        return {
            "title": content.title,
            "body": version.body,
            "version_number": int(version.version_number),
            "created_by": content.created_by,
            "voice": (voice or "")[:VOICE_MAX_CHARS],
        }


@handler("humanize_content")
async def humanize_content(task: TaskContext) -> dict[str, Any]:
    """Generate a naturalized draft through style.humanize and save it as a new version."""
    content_id = _uuid(task.input.get("content_id"), "content_id")
    if content_id is None:
        raise ValueError("humanize_content 需要 input.content_id")

    async with WorkerSession() as session:
        reused_row = (
            await session.execute(
                select(ContentVersion).where(
                    ContentVersion.workspace_id == task.workspace_id,
                    ContentVersion.content_id == content_id,
                    ContentVersion.source_task_id == task.id,
                )
            )
        ).scalar_one_or_none()
    if reused_row is not None:
        meta = reused_row.extra_metadata or {}
        return {
            "content_id": str(content_id),
            "version_number": int(reused_row.version_number),
            "changed": True,
            "recipe_run_id": str(meta.get("recipe_run_id") or ""),
            "fact_check": meta.get("fact_check"),
            "slop_before": meta.get("slop_before"),
            "slop_after": meta.get("slop_after"),
            "attempts": meta.get("humanize_attempts"),
            "reused": True,
        }

    before = await _snapshot(task, content_id)
    instruction = str(task.input.get("instruction") or "").strip()
    recipe_input: dict[str, Any] = {"source_asset_id": str(content_id)}
    if instruction:
        recipe_input["instruction"] = instruction
    voice = str(before.get("voice") or "").strip()
    if voice:
        # 作者声音：与正文写作读同一份档案；模型按它重写，而不是按扫描分去躲词。
        recipe_input["voice"] = voice

    before_score = int(scan_slop(str(before["body"]))["score"])
    result = await run_recipe(
        workspace_id=task.workspace_id,
        task_type=task.task_type,
        created_by=task.created_by,
        recipe_key="style.humanize",
        input_data=recipe_input,
        task_id=task.id,
        goal=f"去 AI 味改写: {content_id}",
        attempt=task.attempt,
    )
    output = result.output
    body = str(output.get("body") or "").strip()
    title = str(output.get("title") or before["title"]).strip()[:300]
    if not body:
        raise ValueError("style.humanize 返回了空正文")

    # 确定性复查：扫描结果还留在 MEDIUM/HIGH，说明这一轮没有真的把 AI 腔改掉
    # （常见于只换了个别词）。带上一轮命中的反馈再试一轮，只有确实更低分才采用。
    after_scan = scan_slop(body)
    attempts = 1
    if (
        MAX_ATTEMPTS > 1
        and before_score >= RETRY_SCORE_THRESHOLD
        and int(after_scan["score"]) >= RETRY_SCORE_THRESHOLD
    ):
        attempts = 2
        try:
            retry_instruction = _retry_instruction(instruction, after_scan)
            retry_input: dict[str, Any] = {
                "source_asset_id": str(content_id),
                "instruction": retry_instruction,
            }
            if voice:
                retry_input["voice"] = voice
            retry = await run_recipe(
                workspace_id=task.workspace_id,
                task_type=task.task_type,
                created_by=task.created_by,
                recipe_key="style.humanize",
                input_data=retry_input,
                task_id=task.id,
                goal=f"去 AI 味复查重写: {content_id}",
                # agent_runs (task_id, attempt) 唯一：复查是同一次任务执行里的第二次 run，
                # 用 attempt + 1 占一个独立槽位，避免与首轮 run 撞约束。
                attempt=task.attempt + 1,
            )
        except Exception as exc:  # noqa: BLE001 - 第一轮结果已经可用，复查失败不该让任务失败
            log.warning(
                "style.humanize.retry_failed",
                content_id=str(content_id),
                error=str(exc)[:300],
            )
            retry = None
        if retry is not None:
            retry_body = str(retry.output.get("body") or "").strip()
            retry_scan = scan_slop(retry_body) if retry_body else None
            if retry_scan is not None and int(retry_scan["score"]) < int(after_scan["score"]):
                result = retry
                output = retry.output
                body = retry_body
                title = str(output.get("title") or before["title"]).strip()[:300]
                after_scan = retry_scan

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
                recipe_run_id=result.id,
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
                source_task_id=task.id,
                extra_metadata={
                    "task_id": str(task.id),
                    "run_id": str(result.run_id),
                    "agent": AGENT_NAME,
                    "recipe_key": "style.humanize",
                    "recipe_run_id": str(result.id),
                    "base_version": int(before["version_number"]),
                    "changed_by_role": "machine",
                    "changes": output.get("changes", []),
                    "self_check": output.get("self_check", {}),
                    "fact_check": fact_check,
                    "slop_before": before_score,
                    "slop_after": int(after_scan["score"]),
                    "humanize_attempts": attempts,
                },
            )
        version_number = int(updated.current_version_number)

    log.info(
        "style.humanize.completed",
        content_id=str(content_id),
        version_number=version_number,
        changed=not unchanged,
        recipe_run_id=str(result.id),
    )
    return {
        "content_id": str(content_id),
        "version_number": version_number,
        "changed": not unchanged,
        "recipe_run_id": str(result.id),
        "fact_check": fact_check,
        "slop_before": before_score,
        "slop_after": int(after_scan["score"]),
        "attempts": attempts,
    }


__all__ = ["AGENT_NAME", "MAX_ATTEMPTS", "RETRY_SCORE_THRESHOLD", "humanize_content"]
