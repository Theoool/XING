"""上下文编译器：把「这一阶段该看什么」变成可测试的函数。

三个入口，对应三类消费者：

- ``compile_research_pack``：检索规划（deepener.plan）。
- ``compile_review_pack``：评审（reviewer）。
- ``compile_chat_rules``：对话（orchestrator 的 system rules）。

原则：**缺必需材料就明确降级，不静默换成通用写作**。评审拿不到 brief 时，
包里会写「（写作时没有记录反例）」，而不是假装没有反例这回事。
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.content.evidence import load_citable_evidence
from xing.editorial.packs import ResearchPack, ReviewPack, StanceView
from xing.models.event import ExternalEvent
from xing.models.task import Task
from xing.models.topic import Topic
from xing.prompts import render
from xing.prompts.compiler import BASE_RULES, INTENT_RULES


def compile_chat_rules(intent: str) -> str:
    extra = INTENT_RULES.get((intent or "").upper(), "")
    return BASE_RULES + (f"\n本类请求的额外要求：{extra}" if extra else "")


def _stances_of(topic: Topic) -> tuple[StanceView, ...]:
    raw = (topic.brief or {}).get("stances") or []
    views: list[StanceView] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        label = str(item.get("label") or "").strip()
        claim = str(item.get("claim") or "").strip()
        if not label and not claim:
            continue
        views.append(
            StanceView(
                label=label or "未署名",
                camp=str(item.get("camp") or "OBSERVER"),
                claim=claim,
            )
        )
    return tuple(views)


async def compile_research_pack(
    session: AsyncSession, *, workspace_id: UUID, topic: Topic
) -> ResearchPack:
    """检索规划包：把上一阶段采到的立场与缺口带进这一阶段。

    ``missing_camps`` / ``source_mix`` 在展开任务的 output 里，
    通过 ``topics.seed_task_id`` 反查 —— 不复制到 topics 表，避免两个真相。
    """
    brief = topic.brief or {}
    missing: tuple[str, ...] = ()
    mix: dict[str, int] = {}
    if topic.seed_task_id is not None:
        output = await session.scalar(
            select(Task.output).where(
                Task.id == topic.seed_task_id,
                Task.workspace_id == workspace_id,
            )
        )
        if isinstance(output, dict):
            missing = tuple(str(item) for item in output.get("missing_camps") or [])
            raw_mix = output.get("source_mix") or {}
            if isinstance(raw_mix, dict):
                mix = {str(key): int(value) for key, value in raw_mix.items()}

    return ResearchPack(
        title=topic.title,
        angle=str(brief.get("angle") or ""),
        audience=str(brief.get("audience") or ""),
        thesis=str(brief.get("thesis") or ""),
        why_now=str(brief.get("why_now") or ""),
        stances=_stances_of(topic),
        missing_camps=missing,
        source_mix=mix,
    )


async def _facts_for(
    *, workspace_id: UUID, topic_id: UUID | None, research_task_id: UUID | None
) -> str:
    """与写作时完全一致的编号基线。

    复用 ``load_citable_evidence`` + ``render.numbered_evidence``：
    评审看到的 ``[3]`` 必须和写作时的 ``[3]`` 是同一条材料，这个不变量
    只能靠「同一份实现」保证，不能靠两处代码写得像。
    """
    if topic_id is not None:
        evidence = await load_citable_evidence(workspace_id=workspace_id, topic_id=topic_id)
        if evidence:
            return render.numbered_evidence(evidence)
        return ""
    if research_task_id is None:
        return ""
    from xing.db.worker import WorkerSession, bind_worker_tenant

    with bind_worker_tenant(workspace_id=workspace_id):
        async with WorkerSession() as session:
            output = await session.scalar(
                select(Task.output).where(
                    Task.id == research_task_id,
                    Task.workspace_id == workspace_id,
                )
            )
            event_id = (output or {}).get("event_id")
            if not event_id:
                return ""
            summary = await session.scalar(
                select(ExternalEvent.summary).where(
                    ExternalEvent.id == UUID(str(event_id)),
                    ExternalEvent.workspace_id == workspace_id,
                )
            )
    return str(summary or "")


async def compile_review_pack(
    *,
    workspace_id: UUID,
    title: str,
    content_type: str,
    body: str,
    meta: dict[str, Any],
    topic_id: UUID | None,
    research_task_id: UUID | None,
    focus: str = "",
    title_candidates: str = "",
    checks: dict[str, Any] | None = None,
) -> ReviewPack:
    """评审包：论点、反例、证据缺口、机检结果，一个都不能少。

    来源分工：
    - 读者承诺 / 证据缺口 → ``content_versions.metadata.brief_doc``
      （写作时确认过的那一版，之后简报再改也不影响这次评审）
    - 反例 / 论点 → ``topics.brief``（deepener 落的）
    - 事实基线 → ``topic_events``（与写作共用编号）
    """
    brief_doc = meta.get("brief_doc") or {}
    counterpoints: tuple[str, ...] = ()
    thesis = str(brief_doc.get("thesis") or "")

    if topic_id is not None:
        from xing.db.worker import WorkerSession, bind_worker_tenant
        from xing.models.topic import Topic

        with bind_worker_tenant(workspace_id=workspace_id):
            async with WorkerSession() as session:
                brief = await session.scalar(
                    select(Topic.brief).where(
                        Topic.id == topic_id,
                        Topic.workspace_id == workspace_id,
                    )
                )
        if isinstance(brief, dict):
            counterpoints = tuple(
                str(item).strip() for item in brief.get("counterpoints") or [] if str(item).strip()
            )
            thesis = str(brief.get("thesis") or thesis)

    gaps = tuple(
        str(item).strip()
        for item in brief_doc.get("evidence_gaps") or []
        if str(item).strip()
    )
    return ReviewPack(
        title=title,
        content_type=content_type,
        body=body,
        goal=str(brief_doc.get("goal") or ""),
        audience_state=str(brief_doc.get("audience_state") or ""),
        thesis=thesis,
        counterpoints=counterpoints,
        evidence_gaps=gaps,
        facts=await _facts_for(
            workspace_id=workspace_id, topic_id=topic_id, research_task_id=research_task_id
        ),
        title_candidates=title_candidates,
        focus=focus,
        checks=checks or {},
    )
