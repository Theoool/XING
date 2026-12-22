"""引用定位、span 落库与 claim 机检。"""

from __future__ import annotations

from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.content.provenance import build_span, claim_kind, locate
from xing.core.config import settings
from xing.db.worker import privileged_worker_session
from xing.models.event import ExternalEvent
from xing.models.evidence import Claim, EvidenceSpan
from xing.models.topic import Topic
from xing.worker import graph_deepener_support as deepener
from xing.worker.context import TaskContext
from xing.worker.fetcher import _relocate_spans
from xing.worker.graph_deepener_support import Evidence

API = "/api/v1"
QUOTE = "签字不是技术判断，是把风险转嫁给流程。"


def test_locate_exact_and_whitespace_tolerant() -> None:
    assert locate("前文" + QUOTE + "后文", QUOTE) is not None
    spaced = "签字不是技术判断， 是把风险转嫁给流程。"
    assert locate(spaced, QUOTE) is not None
    assert locate("完全无关的一段话", QUOTE) is None


def test_build_span_prefers_full_text_over_summary() -> None:
    summary = QUOTE
    full = "开头。\n" + QUOTE + "\n结尾。"
    span = build_span(full_text=full, summary=summary, quote=QUOTE)
    assert span is not None
    assert span.origin == "FULLTEXT"
    assert full[span.start : span.end] == QUOTE
    assert QUOTE in span.window

    snippet_only = build_span(full_text=None, summary=summary, quote=QUOTE)
    assert snippet_only is not None
    assert snippet_only.origin == "SNIPPET"


def test_claim_kind_is_conservative() -> None:
    assert claim_kind("2026 年失业率达到 5%") == "FACT"
    assert claim_kind("签字把风险转嫁给了流程") == "INFERENCE"


@pytest.fixture
async def workspace(client: AsyncClient):
    created = await client.post(f"{API}/workspaces", json={"name": f"prov-{uuid4()}"})
    assert created.status_code == 201, created.text
    workspace = created.json()
    yield workspace
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(
            text("delete from workspaces where id = :id"), {"id": workspace["id"]}
        )
    await admin.dispose()


def _ctx(workspace_id: UUID) -> TaskContext:
    return TaskContext(
        id=uuid4(),
        workspace_id=workspace_id,
        task_type="deepen_topic",
        input={},
        retry_count=0,
        max_retries=0,
    )


async def _seed(workspace_id: UUID, *, full_text: str | None) -> tuple[UUID, UUID]:
    async with privileged_worker_session() as session:
        event = ExternalEvent(
            workspace_id=workspace_id,
            source_type="SEARCH",
            source_kind="MEDIA",
            external_id=str(uuid4()),
            title="签字权的真空",
            summary="摘要开头。" + QUOTE + "摘要结尾。",
            url="https://example.com/a",
            full_text=full_text,
        )
        topic = Topic(workspace_id=workspace_id, title="签字权的真空", status="CANDIDATE")
        session.add_all([event, topic])
        await session.commit()
        return event.id, topic.id


def _evidence(event_id: UUID) -> Evidence:
    return Evidence(
        event_id=event_id,
        role="PRIMARY",
        weight=Decimal("1.0"),
        quote=QUOTE,
        claim="2026 年这类流程把责任转嫁给了签字人",
    )


async def test_provenance_falls_back_to_snippet(workspace: dict) -> None:
    ws = UUID(workspace["id"])
    event_id, topic_id = await _seed(ws, full_text=None)

    count = await deepener._write_provenance(_ctx(ws), topic_id, [_evidence(event_id)])  # noqa: SLF001
    assert count == 0

    async with privileged_worker_session() as session:
        span = await session.scalar(
            select(EvidenceSpan).where(EvidenceSpan.event_id == event_id)
        )
        claim = await session.scalar(select(Claim).where(Claim.topic_id == topic_id))
    assert span is not None and span.origin == "SNIPPET"
    assert claim is not None and claim.support == "PARTIAL"
    assert claim.kind == "FACT"


async def test_provenance_upgrades_to_fulltext(workspace: dict) -> None:
    ws = UUID(workspace["id"])
    body = "开头。\n" + QUOTE + "\n结尾。"
    event_id, topic_id = await _seed(ws, full_text=body)

    count = await deepener._write_provenance(_ctx(ws), topic_id, [_evidence(event_id)])  # noqa: SLF001
    assert count == 1

    async with privileged_worker_session() as session:
        span = await session.scalar(
            select(EvidenceSpan).where(EvidenceSpan.event_id == event_id)
        )
        claim = await session.scalar(select(Claim).where(Claim.topic_id == topic_id))
    assert span is not None and span.origin == "FULLTEXT"
    assert claim is not None and claim.support == "FULL"


async def test_relocate_upgrades_snippet_span_after_fetch(workspace: dict) -> None:
    ws = UUID(workspace["id"])
    event_id, topic_id = await _seed(ws, full_text=None)
    await deepener._write_provenance(_ctx(ws), topic_id, [_evidence(event_id)])  # noqa: SLF001

    body = "抓到的全文开头。\n" + QUOTE + "\n全文结尾。"
    async with privileged_worker_session() as session:
        await _relocate_spans(session, ws, event_id, body)
        await session.commit()
        span = await session.scalar(
            select(EvidenceSpan).where(EvidenceSpan.event_id == event_id)
        )
    assert span is not None
    assert span.origin == "FULLTEXT"
    assert span.verified is True
    assert span.quote == QUOTE
