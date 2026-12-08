"""Title stage: five candidates, each with an explicit promise.

The title is generated from the finished body, not from the brief. A title that
cannot be fulfilled by the body is worse than a boring title: it buys one open
and loses the reader. The reviewer checks that promise in a separate dimension.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import select

from xing.agents import runtime, schemas
from xing.core.config import settings
from xing.core.errors import NonRetryableError
from xing.db.worker import WorkerSession
from xing.models.content import Content, ContentVersion
from xing.models.runtime import LlmPurpose
from xing.services import voice_service
from xing.worker.context import TaskContext
from xing.worker.handlers import handler

log = structlog.get_logger(__name__)

AGENT_NAME = "title_editor"
MAX_BODY_CHARS = 6000

SYSTEM_PROMPT = """你是微信公众号的标题编辑。给定一篇已经写完的正文，产出 5 个备选标题。

要求：
1. 5 个标题必须分别落在五种风格：
   OPINION（观点）、NUMBER（数字）、CONTRAST（反差）、QUESTION（问题）、HOWTO（方法）。
2. 每个标题 8~30 个汉字，不要用「震惊」「必看」这类空泛词。
3. 每个标题必须写 promise：读者点开后期待看到什么。promise 必须能在正文里找到对应内容。
4. 写 risk：这个标题最容易在哪个地方过度承诺。
5. 推荐一个最能被正文兑现、同时最有打开欲望的标题，给 recommended_index（从 0 开始）。
6. summary：100~120 个汉字，概括正文的核心判断；不要重复标题，不要写「本文」。
7. cover_copy：20~40 个汉字，用于封面/分享卡片；一句判断或一个反差，不要写成标题的复制。

只输出一个 JSON 对象：
{"titles": [{"title": "...", "style": "OPINION",
 "promise": "...", "risk": "..."}], "recommended_index": 0,
 "summary": "...", "cover_copy": "..."}
不要输出解释、不要 Markdown 代码块。"""


@handler("generate_titles")
async def generate_titles(task: TaskContext) -> dict[str, Any]:
    upstream = task.input.get("upstream_task_id")
    try:
        upstream_id = UUID(str(upstream))
    except (TypeError, ValueError) as exc:
        raise NonRetryableError(
            "generate_titles 需要 upstream_task_id", code="MISSING_UPSTREAM"
        ) from exc

    content, body = await _load_content(task, upstream_id)
    original_title = content.title

    if settings.llm_provider == "stub":
        return _fallback(content.id, original_title, reason="stub_provider")

    run_id = await runtime.start_run(
        runtime.RunSpec(
            workspace_id=task.workspace_id,
            agent_name=AGENT_NAME,
            goal=f"为《{original_title}》生成标题",
            task_id=task.id,
            attempt=task.attempt,
            max_cost=Decimal("0.2"),
        )
    )
    try:
        step_no = await runtime.begin_step(run_id)
        result = await runtime.call_structured(
            run_id,
            purpose=LlmPurpose.GENERATE,
            step_no=step_no,
            system=SYSTEM_PROMPT,
            prompt=_prompt(
                original_title,
                body,
                str(task.input.get("brief") or ""),
                await _title_style(task, str(content.content_type)),
            ),
            schema=schemas.TitleCandidates,
            shape=schemas.TITLE_SHAPE,
            max_output_tokens=900,
        )
        titles = _normalize(result)
        if not titles:
            raise ValueError("标题候选为空")
        recommended_index = min(result.recommended_index, len(titles) - 1)
        recommended = titles[recommended_index]
        summary = result.summary.strip()[:120] or body[:120]
        cover_copy = result.cover_copy.strip()[:80]

        await _set_packaging(
            content.id, task.workspace_id, recommended.title, summary
        )
        output = {
            "content_id": str(content.id),
            "original_title": original_title,
            "recommended_index": recommended_index,
            "recommended_title": recommended.title,
            "titles": [item.model_dump(mode="json") for item in titles],
            "summary": summary,
            "cover_copy": cover_copy,
            "degraded": False,
            "run_id": str(run_id),
        }
        await runtime.finish_run(run_id, output=output)
        log.info(
            "agent.titles_generated",
            task_id=str(task.id),
            content_id=str(content.id),
            count=len(titles),
            recommended=recommended.title,
        )
        return output
    except Exception as exc:  # noqa: BLE001 - title failure must not block review
        log.warning("agent.titles_failed", content_id=str(content.id), error=str(exc))
        await runtime.close_run_safely(run_id, exc)
        return _fallback(content.id, original_title, reason="generation_failed")


async def _load_content(
    task: TaskContext, upstream_task_id: UUID
) -> tuple[Content, str]:
    async with WorkerSession() as session:
        content = await session.scalar(
            select(Content).where(
                Content.workspace_id == task.workspace_id,
                Content.source_task_id == upstream_task_id,
                Content.deleted_at.is_(None),
            )
        )
        if content is None:
            raise NonRetryableError(
                "找不到写作任务对应的内容", code="CONTENT_NOT_FOUND"
            )
        body = await session.scalar(
            select(ContentVersion.body).where(
                ContentVersion.content_id == content.id,
                ContentVersion.version_number == content.current_version_number,
            )
        )
        if body is None:
            raise NonRetryableError("内容没有正文版本", code="MISSING_BODY")
    return content, body


async def _set_packaging(
    content_id: UUID, workspace_id: UUID, title: str, summary: str
) -> None:
    async with WorkerSession() as session:
        content = await session.get(Content, content_id)
        if content is None or content.workspace_id != workspace_id:
            return
        content.title = title[:120]
        if summary:
            content.summary = summary[:300]
        content.updated_at = datetime.now(UTC)
        await session.commit()


def _normalize(result: schemas.TitleCandidates) -> list[schemas.TitleCandidate]:
    seen: set[str] = set()
    titles: list[schemas.TitleCandidate] = []
    for item in result.titles:
        title = item.title.strip()
        if not (4 <= len(title) <= 64) or title in seen:
            continue
        seen.add(title)
        titles.append(item.model_copy(update={"title": title}))
    return titles


def _fallback(content_id: UUID, original_title: str, *, reason: str) -> dict[str, Any]:
    return {
        "content_id": str(content_id),
        "original_title": original_title,
        "recommended_index": 0,
        "recommended_title": original_title,
        "titles": [
            {
                "title": original_title,
                "style": "OPINION",
                "promise": "原标题",
                "risk": "",
            }
        ],
        "summary": "",
        "cover_copy": "",
        "degraded": True,
        "reason": reason,
    }


async def _title_style(task: TaskContext, content_type: str) -> str:
    """标题档案。取不到就空串，不阻断标题生成。"""
    try:
        async with WorkerSession() as session:
            return (
                await voice_service.title_section(
                    session,
                    workspace_id=task.workspace_id,
                    content_type=content_type,
                )
                or ""
            )
    except Exception as exc:  # noqa: BLE001 —— 标题偏好是增强，不是前置条件
        log.warning(
            "agent.title_style_unavailable",
            task_id=str(task.id),
            error=str(exc)[:200],
        )
        return ""


def _prompt(title: str, body: str, brief: str, style: str = "") -> str:
    body = body[:MAX_BODY_CHARS]
    chunks: list[str] = []
    if style:
        chunks.append(style)
    chunks.append(f"原标题：{title}")
    chunks.append(f"写作简报：{brief[:1500]}")
    chunks.append(f"正文（可能截断）：\n{body}")
    chunks.append(
        "请基于正文实际写了什么来出标题、摘要和封面文案。"
        "正文没有的内容，不要写进 promise 或 summary。"
    )
    return "\n\n".join(chunks)


__all__ = ["generate_titles"]
