"""B 泳道产线单发图的 worker handler（C1）。

每个 handler 只做三件事：调用既有取数/落库 helper 准备输入 → ``invoke_graph``
→ 复用既有业务 helper 落结果。节点本身不碰 DB；G1 收口后这些
图的 handler 直接注册，不再走配置开关。
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from xing.content.evidence import load_citable_evidence
from xing.context import builder as context_builder
from xing.core.errors import NonRetryableError
from xing.db.worker import WorkerSession, bind_worker_tenant
from xing.editorial.compiler import compile_review_pack
from xing.graphs.briefer import AGENT_NAME as BRIEFER_AGENT
from xing.graphs.briefer import GRAPH as BRIEFER_GRAPH
from xing.graphs.researcher import AGENT_NAME as RESEARCHER_AGENT
from xing.graphs.researcher import GRAPH as RESEARCHER_GRAPH
from xing.graphs.reviewer import AGENT_NAME as REVIEWER_AGENT
from xing.graphs.reviewer import GRAPH as REVIEWER_GRAPH
from xing.graphs.runtime import invoke_graph
from xing.graphs.titles import AGENT_NAME as TITLES_AGENT
from xing.graphs.titles import GRAPH as TITLES_GRAPH
from xing.models.content import Content, ContentVersion
from xing.models.conversation import ASSISTANT, BRIEF, Conversation, ConversationMessage
from xing.models.event import ExternalEvent, SourceType
from xing.prompts import compose
from xing.schemas.brief import BriefDoc
from xing.schemas.research import ResearchResult
from xing.schemas.review import ReviewVerdict
from xing.schemas.titles import TitleCandidate, TitleCandidates
from xing.services import voice_service
from xing.worker import graph_review_support as legacy_reviewer
from xing.worker.context import TaskContext
from xing.worker.handlers import graph_handler

log = structlog.get_logger(__name__)


@graph_handler("generate_titles")
async def handle_generate_titles(task: TaskContext) -> dict[str, Any]:
    content_id = _titles_uuid_or_none(task.input.get("content_id"))
    upstream_id = _titles_uuid_or_none(task.input.get("upstream_task_id"))
    if content_id is None and upstream_id is None:
        raise NonRetryableError(
            "generate_titles 需要 content_id 或 upstream_task_id", code="MISSING_UPSTREAM"
        )
    content, body = await _titles_load_content(
        task, content_id=content_id, upstream_task_id=upstream_id
    )
    original_title = content.title
    version_number = int(content.current_version_number)
    style = await _titles_title_style(task, str(content.content_type))
    try:
        out = await invoke_graph(
            TITLES_GRAPH,
            task,
            agent_name=TITLES_AGENT,
            input={
                "title": original_title,
                "body": body,
                "brief": str(task.input.get("brief") or ""),
                "style": style,
            },
            goal=f"为《{original_title}》生成标题",
            max_steps=2,
            max_cost=Decimal("0.2"),
        )
        result = TitleCandidates.model_validate(out["candidates"])
        titles, recommended_index = _titles_normalize(result)  # type: ignore[arg-type]
        if not titles:
            raise ValueError("标题候选为空")
        recommended = titles[recommended_index]
        summary = _titles_clean_summary(result.summary, body)
        cover_copy = _titles_clean_cover_copy(result.cover_copy, recommended.title)
        await _titles_set_packaging(
            content.id,
            task.workspace_id,
            recommended.title,
            summary,
            expected_version=version_number,
        )
        return {
            "content_id": str(content.id),
            "version_number": version_number,
            "original_title": original_title,
            "recommended_index": recommended_index,
            "recommended_title": recommended.title,
            "titles": [item.model_dump(mode="json") for item in titles],
            "summary": summary,
            "cover_copy": cover_copy,
            "degraded": False,
            "run_id": str(out["run_id"]),
        }
    except Exception as exc:  # noqa: BLE001 - title failure must not block review
        log.warning("graph.titles_failed", content_id=str(content.id), error=str(exc)[:200])
        return _titles_fallback(
            content.id,
            original_title,
            reason="generation_failed",
            body=body,
            existing_summary=content.summary,
        )


@graph_handler("generate_brief")
async def handle_generate_brief(task: TaskContext) -> dict[str, Any]:
    conversation_id = _briefer_uuid(task.input.get("conversation_id"))
    if conversation_id is None:
        raise NonRetryableError("generate_brief 需要 input.conversation_id", code="MISSING_BRIEF")
    goal = str(task.input.get("goal") or "").strip()
    if not goal:
        raise NonRetryableError("generate_brief 需要 input.goal", code="MISSING_GOAL")
    reused = await _briefer_find_existing(task)
    if reused is not None:
        message_id, brief = reused
        return {
            "conversation_id": str(conversation_id),
            "message_id": str(message_id),
            "brief": brief.model_dump(mode="json"),
            "reused": True,
        }
    content_type = str(task.input.get("content_type") or "ARTICLE")
    instruction = str(task.input.get("instruction") or "").strip() or None
    conversation = await _briefer_load_conversation(task, conversation_id)
    evidence = await load_citable_evidence(
        workspace_id=task.workspace_id, topic_id=conversation.topic_id
    )
    context = await _briefer_load_context(
        task,
        goal=goal,
        topic_id=conversation.topic_id,
        cited_event_ids=[item.event_id for item in evidence],
    )
    _, composed = compose.compose_brief(
        goal=goal,
        content_type=content_type,
        context=context,
        instruction=instruction,
        evidence=evidence,
    )
    out = await invoke_graph(
        BRIEFER_GRAPH,
        task,
        agent_name=BRIEFER_AGENT,
        input={
            "goal": goal,
            "content_type": content_type,
            "instruction": instruction or "",
            "context": composed,
            "evidence": "（已包含在背景材料中）",
        },
        goal=goal,
        max_steps=2,
        max_cost=_briefer_decimal(task.input.get("max_cost"), "0.6"),
    )
    brief = BriefDoc.model_validate(out["brief"])
    run_id = UUID(str(out["run_id"]))
    message_id = await _briefer_save_brief(
        task, conversation_id=conversation_id, brief=brief, run_id=run_id
    )
    return {
        "conversation_id": str(conversation_id),
        "message_id": str(message_id),
        "brief": brief.model_dump(mode="json"),
        "run_id": str(run_id),
    }


@graph_handler("research_topic")
async def handle_research_topic(task: TaskContext) -> dict[str, Any]:
    brief = str(task.input.get("brief") or "").strip()
    if not brief:
        raise NonRetryableError("research_topic 需要 input.brief", code="MISSING_BRIEF")
    out = await invoke_graph(
        RESEARCHER_GRAPH,
        task,
        agent_name=RESEARCHER_AGENT,
        input={"brief": brief},
        goal=brief,
        max_steps=2,
        max_cost=_researcher_decimal(task.input.get("max_cost"), "0.3"),
    )
    result = ResearchResult.model_validate(out["result"])
    run_id = UUID(str(out["run_id"]))
    event_id = await _researcher_upsert_event(task, result, run_id)
    return {
        "event_id": str(event_id),
        "summary": result.summary,
        "keywords": result.keywords,
        "run_id": str(run_id),
    }


@graph_handler("review_content")
async def handle_review_content(task: TaskContext) -> dict[str, Any]:
    content_id = await legacy_reviewer._resolve_content_id(task)
    snapshot = await legacy_reviewer._load_content(task, content_id)
    pack = await compile_review_pack(
        workspace_id=task.workspace_id,
        title=snapshot.title,
        content_type=snapshot.content_type,
        body=snapshot.body,
        meta=snapshot.meta,
        topic_id=snapshot.topic_id,
        research_task_id=legacy_reviewer._uuid_or_none(task.input.get("research_task_id")),
        focus=str(task.input.get("focus") or ""),
        title_candidates=await legacy_reviewer._load_title_candidates(task, snapshot.id),
        checks=legacy_reviewer._check_view(snapshot.meta),
    )
    out = await invoke_graph(
        REVIEWER_GRAPH,
        task,
        agent_name=REVIEWER_AGENT,
        input={"pack": legacy_reviewer._build_prompt(pack)},
        goal=f"审核内容：{snapshot.title}"[:2000],
        max_steps=2,
        max_cost=legacy_reviewer._decimal(task.input.get("max_cost"), "0.2"),
    )
    verdict = ReviewVerdict.model_validate(out["verdict"])
    verdict = legacy_reviewer._title_gate(verdict)
    verdict = legacy_reviewer._length_gate(verdict, snapshot)
    style_report = await legacy_reviewer._style_gate(task, snapshot)
    verdict = legacy_reviewer._style_note(verdict, style_report)
    approval_id = await legacy_reviewer._request_approval(task, content_id=snapshot.id)
    return {
        "content_id": str(snapshot.id),
        "approval_id": str(approval_id),
        "verdict": verdict.verdict,
        "score": verdict.score,
        "issues": verdict.issues,
        "title_promise_ok": verdict.title_promise_ok,
        "title_promise_note": verdict.title_promise_note,
        "style": style_report,
        "chars": len("".join(snapshot.body.split())),
        "run_id": str(out["run_id"]),
    }


# ---------------------------------------------------------------- researcher 落库
# 旧 ``agents/researcher.py`` 已删；这两段是它仍在被图 handler 使用的部分（原样搬过来）。

RESEARCHER_AGENT_NAME = "researcher"


async def _researcher_upsert_event(task: TaskContext, result: ResearchResult, run_id: UUID) -> UUID:
    """把一条调研结论写进 ``external_events``（``external_id = task:{id}``，重跑幂等）。"""
    external_id = f"task:{task.id}"
    with bind_worker_tenant(workspace_id=task.workspace_id, user_id=task.created_by):
        async with WorkerSession() as session:
            inserted = await session.scalar(
                pg_insert(ExternalEvent)
                .values(
                    workspace_id=task.workspace_id,
                    source_type=SourceType.OTHER,
                    external_id=external_id,
                    title=_researcher_title(task, result),
                    summary=result.summary,
                    raw_payload={
                        "agent": RESEARCHER_AGENT_NAME,
                        "run_id": str(run_id),
                        "brief": str(task.input.get("brief") or ""),
                        "keywords": result.keywords,
                        "source_notes": result.source_notes,
                    },
                )
                .on_conflict_do_nothing(
                    index_elements=["workspace_id", "source_type", "external_id"]
                )
                .returning(ExternalEvent.id)
            )
            if inserted is not None:
                await session.flush()
                return inserted

            existing = await session.scalar(
                select(ExternalEvent.id).where(
                    ExternalEvent.workspace_id == task.workspace_id,
                    ExternalEvent.source_type == SourceType.OTHER,
                    ExternalEvent.external_id == external_id,
                )
            )
            await session.flush()
            if existing is None:
                # 冲突了却查不到：只可能是同事务内被删或跨租户撞键，两种都不该继续。
                raise NonRetryableError(
                    f"调研记录插入失败且查不到既有行: {external_id}", code="EVENT_UPSERT_FAILED"
                )
            return existing


def _researcher_title(task: TaskContext, result: ResearchResult) -> str:
    raw = str(task.input.get("title") or task.input.get("brief") or "").strip()
    keyword = result.keywords[0] if result.keywords else ""
    return (raw or keyword or f"调研 {task.id}")[:200]


def _researcher_decimal(raw: Any, default: str) -> Decimal:
    return Decimal(str(raw)) if raw is not None else Decimal(default)


# ---------------------------------------------------------------- titles helpers
# 旧 ``agents/titles.py`` 已删；以下原样搬过来（图 handler 仍需它们）。

TITLES_MAX_SUMMARY_CHARS = 160
_TITLES_MARKUP = re.compile(r"[#>*_`~-]+")


def _titles_uuid_or_none(raw: Any) -> UUID | None:
    if not raw:
        return None
    try:
        return UUID(str(raw))
    except (TypeError, ValueError):
        return None


async def _titles_load_content(
    task: TaskContext,
    *,
    content_id: UUID | None,
    upstream_task_id: UUID | None,
) -> tuple[Content, str]:
    with bind_worker_tenant(workspace_id=task.workspace_id, user_id=task.created_by):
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
                raise NonRetryableError("找不到写作任务对应的内容", code="CONTENT_NOT_FOUND")
            body = await session.scalar(
                select(ContentVersion.body).where(
                    ContentVersion.content_id == content.id,
                    ContentVersion.version_number == content.current_version_number,
                )
            )
            if body is None:
                raise NonRetryableError("内容没有正文版本", code="MISSING_BODY")
    return content, body


async def _titles_set_packaging(
    content_id: UUID,
    workspace_id: UUID,
    title: str,
    summary: str,
    *,
    expected_version: int | None = None,
) -> None:
    with bind_worker_tenant(workspace_id=workspace_id):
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
            await session.flush()


def _titles_normalize(result: TitleCandidates) -> tuple[list[TitleCandidate], int]:
    """清洗候选并保持推荐下标指向同一个候选。"""
    seen: set[str] = set()
    titles: list[TitleCandidate] = []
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


def _titles_clean_summary(raw: str, body: str) -> str:
    text = " ".join((raw or "").split())[:TITLES_MAX_SUMMARY_CHARS]
    if text:
        return text
    plain = " ".join(_TITLES_MARKUP.sub(" ", body or "").split())
    return plain[:TITLES_MAX_SUMMARY_CHARS]


def _titles_clean_cover_copy(raw: str, recommended_title: str) -> str:
    text = " ".join((raw or "").split())[:80]
    if text:
        return text
    return " ".join((recommended_title or "").split())[:40]


def _titles_fallback(
    content_id: UUID,
    original_title: str,
    *,
    reason: str,
    body: str = "",
    existing_summary: str | None = "",
) -> dict[str, Any]:
    summary = " ".join((existing_summary or "").split())[:TITLES_MAX_SUMMARY_CHARS]
    if not summary:
        plain = " ".join(_TITLES_MARKUP.sub(" ", body or "").split())
        summary = plain[:TITLES_MAX_SUMMARY_CHARS]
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


async def _titles_title_style(task: TaskContext, content_type: str) -> str:
    """标题档案。取不到就空串，不阻断标题生成。"""
    try:
        with bind_worker_tenant(workspace_id=task.workspace_id, user_id=task.created_by):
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


# ---------------------------------------------------------------- briefer helpers
# 旧 ``agents/briefer.py`` 已删；以下 helper 原样搬过来（图 handler 仍用）。

_BRIEFER_AGENT_NAME = "briefer"


async def _briefer_find_existing(task: TaskContext) -> tuple[UUID, BriefDoc] | None:
    """这道任务是否已经产出过简报。按 ``task_id`` 查，不按内容查。"""
    with bind_worker_tenant(workspace_id=task.workspace_id, user_id=task.created_by):
        async with WorkerSession() as session:
            row = await session.scalar(
                select(ConversationMessage).where(
                    ConversationMessage.task_id == task.id,
                    ConversationMessage.kind == BRIEF,
                )
            )
    if row is None:
        return None
    raw = (row.extra_metadata or {}).get("brief")
    if not isinstance(raw, dict):
        return None
    try:
        return row.id, BriefDoc.model_validate(raw)
    except Exception:
        log.warning("agent.brief_metadata_unreadable", message_id=str(row.id))
        return None


async def _briefer_load_conversation(task: TaskContext, conversation_id: UUID) -> Conversation:
    with bind_worker_tenant(workspace_id=task.workspace_id, user_id=task.created_by):
        async with WorkerSession() as session:
            conversation = await session.scalar(
                select(Conversation).where(
                    Conversation.id == conversation_id,
                    Conversation.workspace_id == task.workspace_id,
                )
            )
    if conversation is None:
        raise NonRetryableError(
            f"会话不存在或不属于该工作区: {conversation_id}", code="CONVERSATION_NOT_FOUND"
        )
    return conversation


async def _briefer_save_brief(
    task: TaskContext, *, conversation_id: UUID, brief: BriefDoc, run_id: UUID
) -> UUID:
    """插一条 BRIEF 消息并把会话指针移过去（同一事务）。"""
    with bind_worker_tenant(workspace_id=task.workspace_id, user_id=task.created_by):
        async with WorkerSession() as session:
            message = ConversationMessage(
                workspace_id=task.workspace_id,
                conversation_id=conversation_id,
                role=ASSISTANT,
                kind=BRIEF,
                content=brief.working_title,
                extra_metadata={
                    "brief": brief.model_dump(mode="json"),
                    "agent": _BRIEFER_AGENT_NAME,
                    "run_id": str(run_id),
                    "task_id": str(task.id),
                },
                task_id=task.id,
                run_id=run_id,
            )
            session.add(message)
            await session.flush()
            message_id = message.id
            await session.execute(
                update(Conversation)
                .where(Conversation.id == conversation_id)
                .values(current_brief_message_id=message_id)
            )
            await session.flush()
    return message_id


async def _briefer_load_context(
    task: TaskContext,
    *,
    goal: str,
    topic_id: UUID | str | None = None,
    cited_event_ids: Sequence[UUID] = (),
) -> Any:
    """写简报时也要知道「我是谁」。失败降级 —— 简报比背景材料重要。"""
    try:
        with bind_worker_tenant(workspace_id=task.workspace_id, user_id=task.created_by):
            async with WorkerSession() as session:
                return await context_builder.build(
                    session,
                    workspace_id=task.workspace_id,
                    query=goal,
                    purpose="brief",
                    topic_id=_briefer_uuid(str(topic_id)) if topic_id else None,
                    exclude_event_ids=cited_event_ids,
                )
    except Exception as exc:  # noqa: BLE001
        log.warning("agent.brief_context_unavailable", task_id=str(task.id), error=str(exc)[:200])
        return None


def _briefer_decimal(raw: Any, default: str) -> Decimal:
    return Decimal(str(raw)) if raw is not None else Decimal(default)


def _briefer_uuid(value: Any) -> UUID | None:
    return UUID(str(value)) if value else None
