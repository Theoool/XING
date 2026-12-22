"""Strategy shape normalization and playbook gates (pure + integration)."""

from __future__ import annotations

from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import text, update
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.creative.handoff import render_strategy, title_rule_of
from xing.creative.strategy_config import (
    strategy_contract,
    strategy_gates,
    strategy_structure_beats,
)
from xing.db.worker import privileged_worker_session
from xing.models.content import ContentVersion
from xing.models.topic import Topic
from xing.prompts import render
from xing.services import creative_service, editorial_service
from xing.worker import graph_review_support as reviewer

API = "/api/v1"

FULL = {
    "account": {"name": "云中旧时", "genre": "个人随笔"},
    "positioning": {
        "one_liner": "一个中年人的槽边观察。",
        "promise": "不给答案，给一个准确的说法。",
        "difference": {"vs 干货号": "不提供方法、清单和步骤。"},
        "non_goals": ["不做人生导师"],
    },
    "audience": {
        "primary": "30-45 岁城市读者",
        "state": "反感被教育",
        "allergy": ["认知升级"],
    },
    "pillars": [
        {"name": "吃", "rule": "食物只是引子", "share": 0.15},
        {"name": "日常现场", "rule": "有一个具体画面", "share": 0.3},
    ],
    "voice": {
        "do": ["用一个具体的小事开头"],
        "dont": ["不喊口号"],
        "ending": "落回一个动作",
        "syntax": "短句为主",
        "humor": "冷、干、不解释",
    },
    "rhythm": {
        "length": "1000-2000 字，目标 1500",
        "structure": "一个具体场景 → 一次跑题 → 一个判断 → 落回场景",
    },
    "titles": {"max_chars": 12, "forbid": ["感叹号", "干货"]},
    "strategy_config_for_system": {
        "tone": "克制、具体、自嘲",
        "positioning": "被嵌套定位不应盖过完整定位",
        "target_audience": "30-45 岁城市读者",
        "cta": "",
    },
    "editorial_gates_target": {
        "min_bandwidth": 0.0,
        "require_thesis": False,
        "min_outline_sections": 2,
        "require_counterpoints": False,
        "require_anchors_for_factual_claims": True,
    },
}

FLAT = {
    "positioning": "AI 产品观察",
    "content_directions": ["AI 采用率", "可撤销性"],
    "target_audience": ["产品负责人", "独立开发者"],
}


def test_structured_strategy_uses_clean_positioning_and_keeps_editorial_rules():
    contract = strategy_contract(FULL)
    assert contract.positioning == "一个中年人的槽边观察。"
    assert contract.promise == "不给答案，给一个准确的说法。"
    assert contract.humor == "冷、干、不解释"
    assert [p.name for p in contract.pillars] == ["吃", "日常现场"]
    assert contract.structure_beats == (
        "一个具体场景",
        "一次跑题",
        "一个判断",
        "落回场景",
    )
    assert contract.cta == ""

    text_block = render_strategy(FULL)
    assert "定位：一个中年人的槽边观察。" in text_block
    assert "{'one_liner'" not in text_block
    assert "幽默：冷、干、不解释" in text_block
    assert "一个具体场景 → 一次跑题" not in text_block

    gates = strategy_gates(FULL)
    assert gates.configured is True
    assert gates.require_thesis is False
    assert gates.require_evidence is False
    assert gates.min_outline_sections == 2
    assert gates.require_counterpoints is False
    assert gates.min_bandwidth == 0.0
    assert gates.require_anchors_for_factual_claims is True


def test_flat_strategy_becomes_directions_and_audience_everywhere():
    contract = strategy_contract(FLAT)
    assert contract.positioning == "AI 产品观察"
    assert contract.audience_primary == "产品负责人、独立开发者"
    assert contract.content_directions == ("AI 采用率", "可撤销性")
    assert [p.name for p in contract.pillars] == ["AI 采用率", "可撤销性"]
    assert contract.titles_max_chars is None

    text_block = render_strategy(FLAT)
    assert "定位：AI 产品观察" in text_block
    assert "读者：产品负责人、独立开发者" in text_block
    assert "- AI 采用率" in text_block

    gates = strategy_gates(FLAT)
    assert gates.configured is False
    assert gates.require_thesis is True
    assert gates.require_evidence is True


def test_title_rule_works_for_full_and_compact_shapes():
    assert title_rule_of(FULL).max_chars == 12
    compact = {
        "strategy_config_for_system": {
            "positioning": "槽边观察",
            "length": "1200-2000 字，标题不超过 12 字",
        }
    }
    assert title_rule_of(compact).max_chars == 12


def test_strategy_structure_reaches_brief_without_forced_cta():
    idea = SimpleNamespace(
        title="吃薄荷",
        one_liner="夏天总会买一次薄荷。",
        thesis="记住的不是味道，是那个夏天。",
        angle="从一口薄荷切入。",
        why_now="",
        differentiation="不写测评。",
        risk="避免写成怀旧散文。",
        first_step="先写买薄荷的动作。",
        hook="",
        audience="30-45 岁城市读者",
        asset_gap={},
        basis={},
    )
    brief = creative_service._brief_from_idea(  # noqa: SLF001
        idea,
        structure=strategy_structure_beats(FULL),
        cta="",
    )
    assert len(brief.outline) == 4
    assert "一次跑题" in brief.outline[1].purpose
    assert brief.cta == ""
    assert "行动引导" not in render.format_brief(brief)


class _DummySession:
    async def __aenter__(self):
        return object()

    async def __aexit__(self, *_args):
        return False


async def test_reviewer_style_gate_goes_through_shared_voice_fallback(monkeypatch) -> None:
    calls: list[str] = []

    async def fake_evaluate(_session, *, workspace_id, text, content_type):
        calls.append(content_type)
        return {"verdict": "DRIFTED", "version_number": 3, "percentile": 0.98, "issues": []}

    monkeypatch.setattr(reviewer, "WorkerSession", lambda: _DummySession())
    monkeypatch.setattr(reviewer.voice_service, "evaluate_text", fake_evaluate)
    report = await reviewer._style_gate(  # noqa: SLF001
        SimpleNamespace(workspace_id=uuid4(), id=uuid4(), created_by=None),
        SimpleNamespace(body="正文", content_type="ARTICLE"),
    )
    assert calls == ["ARTICLE"]
    assert report is not None and report["verdict"] == "DRIFTED"


@pytest.fixture
async def workspace(client: AsyncClient):
    created = await client.post(f"{API}/workspaces", json={"name": f"essay-{uuid4()}"})
    assert created.status_code == 201, created.text
    record = created.json()
    yield record
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(text("delete from workspaces where id = :id"), {"id": record["id"]})
    await admin.dispose()


async def _activate_essay_strategy(client: AsyncClient, workspace_id: str) -> None:
    created = await client.post(
        f"{API}/workspaces/{workspace_id}/strategies",
        json={"name": "随笔", "strategy_config": FULL},
    )
    assert created.status_code == 201, created.text
    activated = await client.post(
        f"{API}/workspaces/{workspace_id}/strategies/{created.json()['id']}/activate"
    )
    assert activated.status_code == 200, activated.text


async def test_essay_strategy_relaxes_g3_and_g6_for_personal_essay(
    client: AsyncClient, workspace: dict
) -> None:
    ws = UUID(workspace["id"])
    await _activate_essay_strategy(client, workspace["id"])

    async with privileged_worker_session() as session:
        topic = Topic(
            workspace_id=ws,
            title="吃薄荷",
            status="CANDIDATE",
            brief={
                "stage": "EXPANDED",
                "outline": ["夏天买薄荷", "长大后还是记不住它的味道"],
                "evidence_refs": [],
                "counterpoints": [],
            },
        )
        session.add(topic)
        await session.flush()
        run = SimpleNamespace(workspace_id=ws, topic_id=topic.id, content_id=None)
        gate = await editorial_service._gate_research(session, run)  # noqa: SLF001
        await session.rollback()

    assert gate.name == "G3"
    assert gate.passed is True
    assert gate.blocking is False

    content = await client.post(
        f"{API}/workspaces/{workspace['id']}/contents",
        json={"title": "吃薄荷", "body": "正文" * 100, "content_type": "ARTICLE"},
    )
    assert content.status_code == 201, content.text
    content_id = UUID(content.json()["id"])
    async with privileged_worker_session() as session:
        await session.execute(
            update(ContentVersion)
            .where(ContentVersion.content_id == content_id)
            .values(
                extra_metadata={
                    "grounding": {
                        "anchors": 0,
                        "bandwidth": 0.0,
                        "evidence_count": 0,
                        "citation_range_ok": True,
                    }
                }
            )
        )
        await session.commit()
        run = SimpleNamespace(workspace_id=ws, topic_id=None, content_id=content_id)
        draft_gate = await editorial_service._gate_draft(session, run)  # noqa: SLF001

    assert draft_gate.name == "G6"
    assert draft_gate.passed is True
    assert draft_gate.blocking is False
    assert draft_gate.findings == ()
