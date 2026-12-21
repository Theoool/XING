"""B 泳道产线单发图的 worker handler（C1）。

每个 handler 只做三件事：调用既有取数/落库 helper 准备输入 → ``invoke_graph``
→ 复用既有业务 helper 落结果。节点本身不碰 DB；灰度开关仍由
``settings.agent_backend`` 控制，默认 legacy。
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from xing.agents import briefer as legacy_briefer
from xing.agents import reviewer as legacy_reviewer
from xing.agents import titles as legacy_titles
from xing.content.evidence import load_citable_evidence
from xing.core.errors import NonRetryableError
from xing.db.worker import WorkerSession
from xing.graphs.briefer import AGENT_NAME as BRIEFER_AGENT
from xing.graphs.briefer import GRAPH as BRIEFER_GRAPH
from xing.graphs.researcher import AGENT_NAME as RESEARCHER_AGENT
from xing.graphs.researcher import GRAPH as RESEARCHER_GRAPH
from xing.graphs.reviewer import AGENT_NAME as REVIEWER_AGENT
from xing.graphs.reviewer import GRAPH as REVIEWER_GRAPH
from xing.graphs.runtime import invoke_graph
from xing.graphs.titles import AGENT_NAME as TITLES_AGENT
from xing.graphs.titles import GRAPH as TITLES_GRAPH
from xing.models.event import ExternalEvent, SourceType
from xing.prompts import compose
from xing.schemas.brief import BriefDoc
from xing.schemas.research import ResearchResult
from xing.schemas.titles import TitleCandidates
from xing.worker.context import TaskContext
from xing.worker.handlers import graph_handler

log = structlog.get_logger(__name__)


@graph_handler("generate_titles")
async def handle_generate_titles(task: TaskContext) -> dict[str, Any]:
    content_id = legacy_titles._uuid_or_none(task.input.get("content_id"))
    upstream_id = legacy_titles._uuid_or_none(task.input.get("upstream_task_id"))
    if content_id is None and upstream_id is None:
        raise NonRetryableError(
            "generate_titles 需要 content_id 或 upstream_task_id", code="MISSING_UPSTREAM"
        )
    content, body = await legacy_titles._load_content(
        task, content_id=content_id, upstream_task_id=upstream_id
    )
    original_title = content.title
    version_number = int(content.current_version_number)
    style = await legacy_titles._title_style(task, str(content.content_type))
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
        titles, recommended_index = legacy_titles._normalize(result)  # type: ignore[arg-type]
        if not titles:
            raise ValueError("标题候选为空")
        recommended = titles[recommended_index]
        summary = legacy_titles._clean_summary(result.summary, body)
        cover_copy = legacy_titles._clean_cover_copy(result.cover_copy, recommended.title)
        await legacy_titles._set_packaging(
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
        return legacy_titles._fallback(
            content.id,
            original_title,
            reason="generation_failed",
            body=body,
            existing_summary=content.summary,
        )


@graph_handler("generate_brief")
async def handle_generate_brief(task: TaskContext) -> dict[str, Any]:
    conversation_id = legacy_briefer._uuid(task.input.get("conversation_id"))
    if conversation_id is None:
        raise NonRetryableError("generate_brief 需要 input.conversation_id", code="MISSING_BRIEF")
    goal = str(task.input.get("goal") or "").strip()
    if not goal:
        raise NonRetryableError("generate_brief 需要 input.goal", code="MISSING_GOAL")
    reused = await legacy_briefer._find_existing(task)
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
    conversation = await legacy_briefer._load_conversation(task, conversation_id)
    evidence = await load_citable_evidence(
        workspace_id=task.workspace_id, topic_id=conversation.topic_id
    )
    context = await legacy_briefer._load_context(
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
        max_cost=legacy_briefer._decimal(task.input.get("max_cost"), "0.6"),
    )
    brief = BriefDoc.model_validate(out["brief"])
    run_id = UUID(str(out["run_id"]))
    message_id = await legacy_briefer._save_brief(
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
    pack = await legacy_reviewer.compile_review_pack(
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
    verdict = legacy_reviewer.schemas.ReviewVerdict.model_validate(out["verdict"])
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
            .on_conflict_do_nothing(index_elements=["workspace_id", "source_type", "external_id"])
            .returning(ExternalEvent.id)
        )
        if inserted is not None:
            await session.commit()
            return inserted

        existing = await session.scalar(
            select(ExternalEvent.id).where(
                ExternalEvent.workspace_id == task.workspace_id,
                ExternalEvent.source_type == SourceType.OTHER,
                ExternalEvent.external_id == external_id,
            )
        )
        await session.commit()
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
