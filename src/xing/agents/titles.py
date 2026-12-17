"""Title stage: five candidates, each with an explicit promise.

The title is generated from the finished body, not from the brief. A title that
cannot be fulfilled by the body is worse than a boring title: it buys one open
and loses the reader. The reviewer checks that promise in a separate dimension.
"""

from __future__ import annotations

import re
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
MAX_SUMMARY_CHARS = 160
_MARKUP = re.compile(r"[#>*_`~-]+")

SYSTEM_PROMPT = """你是微信公众号的标题编辑。给定一篇已经写完的正文，产出 5 个备选标题。
要求：
1. titles 必须恰好 5 个，分别落在五种风格，每种恰好一个：
   OPINION（观点）、NUMBER（数字）、CONTRAST（反差）、QUESTION（问题）、HOWTO（方法）。
2. 每个标题 8~30 个汉字，不要用「震惊」「必看」这类空泛词。
3. 每个标题必须写 promise：读者点开后期待看到什么。promise 必须能在正文里找到对应内容，不能为空。
4. 写 risk：这个标题最容易在哪个地方过度承诺。
5. 推荐一个最能被正文兑现、同时最有打开欲望的标题，给 recommended_index
   （从 0 开始，必须是 0~4 的整数）。
6. summary：100~120 个汉字，概括正文的核心判断；不要重复标题，不要写「本文」。
7. cover_copy：20~40 个汉字，用于封面/分享卡片；一句判断或一个反差，不要写成标题的复制，不能为空。

只输出一个 JSON 对象，不要输出解释、不要 Markdown 代码块：
{"titles": [{"title": "...", "style": "OPINION",
 "promise": "...", "risk": "..."}], "recommended_index": 0,
 "summary": "...", "cover_copy": "..."}"""


@handler("generate_titles")
async def generate_titles(task: TaskContext) -> dict[str, Any]:
    content_id = _uuid_or_none(task.input.get("content_id"))
    upstream_id = _uuid_or_none(task.input.get("upstream_task_id"))
    if content_id is None and upstream_id is None:
        raise NonRetryableError(
            "generate_titles 需要 content_id 或 upstream_task_id", code="MISSING_UPSTREAM"
        )

    content, body = await _load_content(task, content_id=content_id, upstream_task_id=upstream_id)
    original_title = content.title
    version_number = int(content.current_version_number)

    if settings.llm_provider == "stub":
        return _fallback(
            content.id,
            original_title,
            reason="stub_provider",
            body=body,
            existing_summary=content.summary or "",
        )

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
            max_output_tokens=1200,
        )
        titles, recommended_index = _normalize(result)
        if not titles:
            raise ValueError("标题候选为空")
        recommended = titles[recommended_index]
        summary = _clean_summary(result.summary, body)
        cover_copy = _clean_cover_copy(result.cover_copy, recommended.title)

        await _set_packaging(
            content.id,
            task.workspace_id,
            recommended.title,
            summary,
            expected_version=version_number,
        )
        output = {
            "content_id": str(content.id),
            "version_number": version_number,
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
        return _fallback(
            content.id,
            original_title,
            reason="generation_failed",
            body=body,
            existing_summary=content.summary,
        )


def _uuid_or_none(raw: Any) -> UUID | None:
    if not raw:
        return None
    try:
        return UUID(str(raw))
    except (TypeError, ValueError):
        return None


async def _load_content(
    task: TaskContext,
    *,
    content_id: UUID | None,
    upstream_task_id: UUID | None,
) -> tuple[Content, str]:
    async with WorkerSession() as session:
        content: Content | None = None
        if content_id is not None:
            content = await session.scalar(
                select(Content).where(
                    Content.id == content_id,
                    Content.workspace_id == task.workspace_id,
                    Content.deleted_at.is_(None),
                )
            )
        if content is None and upstream_task_id is not None:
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
    content_id: UUID,
    workspace_id: UUID,
    title: str,
    summary: str,
    *,
    expected_version: int | None = None,
) -> None:
    async with WorkerSession() as session:
        content = await session.get(Content, content_id)
        if content is None or content.workspace_id != workspace_id:
            return
        if expected_version is not None and content.current_version_number != expected_version:
            # 生成期间正文已经换了版本：这组标题是对旧版正文的承诺，写回去会张冠李戴。
            log.info(
                "agent.titles_discarded_stale",
                content_id=str(content_id),
                expected_version=expected_version,
                current_version=content.current_version_number,
            )
            return
        content.title = title[:120]
        if summary:
            content.summary = summary[:300]
        content.updated_at = datetime.now(UTC)
        await session.commit()


def _normalize(
    result: schemas.TitleCandidates,
) -> tuple[list[schemas.TitleCandidate], int]:
    """清洗候选并保持推荐下标指向同一个候选。

    旧实现先过滤再 ``min(recommended_index, len-1)``：只要推荐项前面有一条
    被过滤掉，推荐下标就整体错位，页面标了「推荐」的其实是另一个标题。
    """
    seen: set[str] = set()
    titles: list[schemas.TitleCandidate] = []
    index_map: dict[int, int] = {}
    for original_index, item in enumerate(result.titles):
        title = " ".join(item.title.split())
        if not (2 <= len(title) <= 64) or title in seen:
            continue
        seen.add(title)
        index_map[original_index] = len(titles)
        titles.append(
            item.model_copy(
                update={
                    "title": title,
                    "promise": item.promise.strip(),
                    "risk": item.risk.strip(),
                }
            )
        )
    if not titles:
        return [], 0

    requested = max(0, min(int(result.recommended_index), len(result.titles) - 1))
    if requested in index_map:
        recommended_index = index_map[requested]
    else:
        later = sorted(idx for orig, idx in index_map.items() if orig >= requested)
        recommended_index = later[0] if later else 0
    return titles, recommended_index


def _clean_summary(raw: str, body: str) -> str:
    text = " ".join((raw or "").split())[:MAX_SUMMARY_CHARS]
    if text:
        return text
    plain = " ".join(_MARKUP.sub(" ", body or "").split())
    return plain[:MAX_SUMMARY_CHARS]


def _clean_cover_copy(raw: str, recommended_title: str) -> str:
    text = " ".join((raw or "").split())[:80]
    if text:
        return text
    return " ".join((recommended_title or "").split())[:40]


def _fallback(
    content_id: UUID,
    original_title: str,
    *,
    reason: str,
    body: str = "",
    existing_summary: str | None = "",
) -> dict[str, Any]:
    summary = " ".join((existing_summary or "").split())[:MAX_SUMMARY_CHARS]
    if not summary:
        plain = " ".join(_MARKUP.sub(" ", body or "").split())
        summary = plain[:MAX_SUMMARY_CHARS]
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
        "summary": summary,
        "cover_copy": " ".join((original_title or "").split())[:40],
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
