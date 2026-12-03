"""创意下注：机检、排序、门槛、API + worker 闭环。"""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.agents import runtime
from xing.core.config import settings
from xing.creative.ideas import (
    EvidenceDraft,
    IdeaBatch,
    IdeaDraft,
    SignalRef,
    generate_ideas,
    verify_ideas,
)
from xing.db.worker import WorkerSession
from xing.models.creative import CreativeSession, CreativeSignal, SessionStatus
from xing.models.task import Task
from xing.worker.context import TaskContext

API = "/api/v1"
Q1 = "签字不是技术判断，是把风险转嫁给流程。"


@pytest.fixture
async def workspace(client: AsyncClient):
    response = await client.post(f"{API}/workspaces", json={"name": f"ideas-{uuid4()}"})
    assert response.status_code == 201, response.text
    created = response.json()
    yield created
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(text("delete from workspaces where id = :id"), {"id": created["id"]})
    await admin.dispose()


def _signal(
    asset_id: UUID,
    signal_type: str = "TENSION",
    quote: str = Q1,
    label: str = "S1",
) -> SignalRef:
    return SignalRef(
        id=uuid4(),
        label=label,
        signal_type=signal_type,
        text="签字被当成技术判断，实际是责任转嫁",
        evidences=[{"asset_id": str(asset_id), "asset_version": 1, "quote": quote}],
    )


def _draft(
    *,
    why_you: str | None = None,
    quote: str = Q1,
    idea_type: str = "CONTRAST",
    title: str = "签字不是技术判断，是责任转嫁",
    evidence: list[EvidenceDraft] | None = None,
) -> IdeaDraft:
    return IdeaDraft(
        idea_type=idea_type,
        title=title,
        one_liner="把审批签字从技术流程改写成责任分配问题",
        thesis="签字之所以失效，是因为它被当成技术判断，而实际承担的是责任转嫁。",
        angle="从责任分配而不是流程效率看签字",
        why_now="当 AI 审批进入流程，责任归属第一次变得可以量化。",
        why_you=why_you
        or f"你在《签字权的真空》里写「{quote}」，这句话说明签字的关键不是技术判断。",
        audience="带团队的技术负责人",
        format="长文",
        evidence=evidence or [EvidenceDraft(signal_id="S1", quote=quote)],
        asset_gap="",
        differentiation="多数文章讨论审批效率，这篇讨论责任归属。",
        risk="把责任转嫁说成阴谋论会失去可信度。",
        first_step="统计过去三个月的审批驳回记录，按部门归类。",
        risk_score=50,
        effort_score=60,
    )


def test_fabricated_quote_drops_idea() -> None:
    signal = _signal(uuid4())
    kept, stats = verify_ideas([signal], [_draft(quote="这句话原文里没有")])
    assert kept == []
    assert stats["evidence_miss"] == 1


def test_generic_why_you_is_dropped() -> None:
    signal = _signal(uuid4())
    kept, stats = verify_ideas([signal], [_draft(why_you="你有丰富经验，一定写得好")])
    assert kept == []
    assert stats["why_you_generic"] == 1


def test_tension_ranks_before_gap_and_theme() -> None:
    asset_id = uuid4()
    tension = _signal(asset_id, "TENSION", label="S1")
    gap = _signal(asset_id, "GAP", label="S2")
    theme = _signal(asset_id, "THEME", label="S3")
    drafts = [
        _draft(evidence=[EvidenceDraft(signal_id="S1", quote=Q1)]),
        _draft(
            idea_type="TOPIC",
            title="从缺口出发的另一个题",
            evidence=[EvidenceDraft(signal_id="S2", quote=Q1)],
        ),
        _draft(
            idea_type="TOPIC",
            title="从主题出发的第三个题",
            evidence=[EvidenceDraft(signal_id="S3", quote=Q1)],
        ),
    ]
    signals = [tension, gap, theme]
    kept, _ = verify_ideas(signals, drafts)
    assert kept
    assert kept[0].basis["types"] == ["TENSION"]


async def _create_content(client: AsyncClient, workspace_id: str) -> dict:
    created = await client.post(
        f"{API}/workspaces/{workspace_id}/contents",
        json={"title": "签字权的真空", "body": Q1 + "\n第二段解释责任如何被稀释。"},
    )
    assert created.status_code == 201, created.text
    return created.json()


async def _new_session(client: AsyncClient, workspace_id: str, content_id: str) -> dict:
    response = await client.post(
        f"{API}/workspaces/{workspace_id}/creative/sessions",
        json={
            "goal": "解释签字为什么失效",
            "audience": "带团队的技术负责人",
            "format": "长文",
            "source_scope": {"mode": "ASSET", "ids": [content_id]},
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _seed_signal(workspace_id: str, session_id: str, content_id: str) -> None:
    async with WorkerSession() as session:
        session.add(
            CreativeSignal(
                workspace_id=UUID(workspace_id),
                session_id=UUID(session_id),
                signal_type="TENSION",
                text="签字被当成技术判断，实际是责任转嫁",
                evidences=[
                    {
                        "asset_id": content_id,
                        "asset_version": 1,
                        "quote": Q1,
                    }
                ],
                confidence=0.9,
            )
        )
        row = await session.get(CreativeSession, UUID(session_id))
        assert row is not None
        row.status = SessionStatus.SIGNALS_READY
        await session.commit()


async def _context(task_id: UUID) -> TaskContext:
    async with WorkerSession() as session:
        task = await session.get(Task, task_id)
        assert task is not None
        return TaskContext.from_task(task)


async def test_generate_ideas_end_to_end(
    client: AsyncClient, workspace: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    content = await _create_content(client, workspace["id"])
    session = await _new_session(client, workspace["id"], content["id"])
    await _seed_signal(workspace["id"], session["id"], content["id"])

    async def fake_call_structured(run_id: UUID, **_: object) -> IdeaBatch:
        return IdeaBatch(ideas=[_draft()])

    monkeypatch.setattr(runtime, "call_structured", fake_call_structured)

    queued = await client.post(
        f"{API}/workspaces/{workspace['id']}/creative/sessions/{session['id']}/ideas/generate"
    )
    assert queued.status_code == 202, queued.text
    output = await generate_ideas(await _context(UUID(queued.json()["task_id"])))
    assert output["count"] == 1

    listed = await client.get(
        f"{API}/workspaces/{workspace['id']}/creative/sessions/{session['id']}/ideas"
    )
    assert listed.status_code == 200, listed.text
    ideas = listed.json()
    assert len(ideas) == 1
    idea = ideas[0]
    assert idea["rank"] == 1
    assert idea["basis"]["types"] == ["TENSION"]
    assert idea["evidence_refs"][0]["quote"] == Q1
    assert idea["source_asset_ids"] == [content["id"]]
