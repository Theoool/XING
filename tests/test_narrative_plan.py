"""叙事决策层（v3）+ IP 叙事卡（v4）测试。

- 纯函数：normalize_plan 去重/编号、render_skeleton_text、build_prompt_text
- API：/topics/{id}/narrative（GET / plan / choose）、/ip-narrative（GET / POST）
- writer：_build_prompt 收 narrative 段
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.db.session import SessionLocal, bind_rls
from xing.models.topic import Topic
from xing.schemas.narrative import (
    NarrativeDraft,
    PlannedSection,
    PlannedSkeleton,
)
from xing.services import narrative_service
from xing.worker import graph_writer_support as legacy

API = "/api/v1"


@pytest.fixture
async def workspace(client: AsyncClient):
    response = await client.post(f"{API}/workspaces", json={"name": f"pytest-narr-{uuid4()}"})
    assert response.status_code == 201, response.text
    created = response.json()
    yield created
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(text("delete from workspaces where id = :id"), {"id": created["id"]})
    await admin.dispose()


def _skeleton(name: str, opening: str) -> PlannedSkeleton:
    return PlannedSkeleton(
        name=name,
        opening_type=opening,
        sections=[
            PlannedSection(function="HOOK", purpose="用一个具体场景把人拉进来"),
            PlannedSection(function="CLAIM", purpose="先给判断"),
            PlannedSection(function="EVIDENCE", purpose="拿证据支撑这个判断"),
            PlannedSection(function="CLOSING", purpose="收束回判断"),
        ],
        perspective="I",
        closing="回到开头那个场景",
    )


# ====================================================================== 纯函数


def test_normalize_plan_dedupes_opening_type_and_numbers_ids() -> None:
    draft = NarrativeDraft(
        skeletons=[
            _skeleton("常规", "JUDGMENT"),
            _skeleton("重复开场", "JUDGMENT"),
            _skeleton("跨结构", "SCENE"),
        ]
    )
    plan = narrative_service.normalize_plan(draft)
    assert [s.id for s in plan.skeletons] == ["s1", "s2"]
    assert [s.opening_type for s in plan.skeletons] == ["JUDGMENT", "SCENE"]
    assert plan.chosen_id == "s1"


def test_render_skeleton_text_has_labels() -> None:
    draft = NarrativeDraft(
        skeletons=[_skeleton("常规", "JUDGMENT"), _skeleton("跨结构", "SCENE")]
    )
    plan = narrative_service.normalize_plan(draft)
    text = narrative_service.render_skeleton_text(plan)
    assert "判断先行" in text
    assert "钩子" in text and "论点" in text
    assert "第一人称" in text
    assert "收尾" in text


def test_build_prompt_text_carries_ip_card_and_recent_openings() -> None:
    topic = Topic(title="测试标题", brief={"thesis": "一句判断"})
    text = narrative_service.build_prompt_text(
        topic,
        recent_openings=["SCENE"],
        ip_card={
            "motifs": ["反形式主义"],
            "evaluation_posture": "同行",
            "forbidden": ["不贩卖焦虑"],
        },
    )
    assert "反形式主义" in text
    assert "同行" in text
    assert "不贩卖焦虑" in text
    assert "场景开场" in text  # 最近用过的开场类型
    assert "opening_type" in text


def test_build_prompt_text_carries_strategy_rules_and_bans_action_default() -> None:
    from xing.prompts.narrative import SYSTEM_PROMPT

    topic = Topic(title="测试标题", brief={})
    text = narrative_service.build_prompt_text(
        topic,
        strategy={
            "positioning": "替普通人算清坑",
            "pillars": [{"name": "骗局尽调", "rule": "算一笔账", "share": 1.0}],
            "rhythm": {"structure": "反常识结论 → 拆账 → 回到读者"},
            "voice": {"ending": "一个反问收住，不升华", "dont": ["不喊口号"]},
        },
    )
    assert "骗局尽调" in text
    assert "反常识结论 → 拆账 → 回到读者" in text
    assert "收尾（closing 按它写）：一个反问收住，不升华" in text
    assert "ACTION 节：它不是默认选项" in SYSTEM_PROMPT


def test_writer_prompt_includes_narrative_block() -> None:
    prompt = legacy._build_prompt(
        title="标题",
        content_type="ARTICLE",
        brief="要求",
        research=None,
        evidence=[],
        narrative="叙事骨架（测试段）",
    )
    assert "叙事骨架（测试段）" in prompt

    without = legacy._build_prompt(
        title="标题", content_type="ARTICLE", brief="要求", research=None, evidence=[]
    )
    assert "叙事骨架" not in without


# ====================================================================== API


async def _insert_topic(workspace: dict) -> str:
    async with SessionLocal() as session:
        await bind_rls(session, user_id=workspace["created_by"], workspace_id=workspace["id"])
        topic = Topic(
            workspace_id=workspace["id"],
            title="AI 周报为什么让人反感",
            status="CANDIDATE",
            brief={
                "stage": "DEEPENED",
                "thesis": "强制 AI 写周报是留痕制度",
                "outline": ["场景", "判断", "证据"],
            },
        )
        session.add(topic)
        await session.commit()
        await session.refresh(topic)
        return str(topic.id)


async def test_narrative_api_plan_and_choose(client: AsyncClient, workspace: dict) -> None:
    ws = workspace["id"]
    topic_id = await _insert_topic(workspace)

    empty = await client.get(f"{API}/workspaces/{ws}/topics/{topic_id}/narrative")
    assert empty.status_code == 200, empty.text
    assert empty.json()["skeletons"] == []
    assert empty.json()["chosen_id"] is None

    # stub 模型：两条骨架的 opening_type 都是枚举首项 → 去重后剩 1 个
    planned = await client.post(f"{API}/workspaces/{ws}/topics/{topic_id}/narrative/plan")
    assert planned.status_code == 200, planned.text
    plan = planned.json()
    assert len(plan["skeletons"]) >= 1
    assert plan["chosen_id"] == plan["skeletons"][0]["id"] == "s1"

    got = await client.get(f"{API}/workspaces/{ws}/topics/{topic_id}/narrative")
    assert got.json()["skeletons"] == plan["skeletons"]

    chosen = await client.post(
        f"{API}/workspaces/{ws}/topics/{topic_id}/narrative/choose",
        json={"skeleton_id": "s1"},
    )
    assert chosen.status_code == 200, chosen.text
    assert chosen.json()["chosen_id"] == "s1"

    missing = await client.post(
        f"{API}/workspaces/{ws}/topics/{topic_id}/narrative/choose",
        json={"skeleton_id": "nope"},
    )
    assert missing.status_code == 404
    assert missing.json()["code"] == "NARRATIVE_SKELETON_NOT_FOUND"


async def test_ip_narrative_api_versions(client: AsyncClient, workspace: dict) -> None:
    ws = workspace["id"]
    first = await client.post(
        f"{API}/workspaces/{ws}/ip-narrative",
        json={"card": {"motifs": ["反形式主义"], "evaluation_posture": "同行"}},
    )
    assert first.status_code == 201, first.text
    assert first.json()["version_number"] == 1
    assert first.json()["card"]["motifs"] == ["反形式主义"]

    second = await client.post(
        f"{API}/workspaces/{ws}/ip-narrative",
        json={"card": {"motifs": ["反形式主义", "长期主义"]}, "change_summary": "补一个母题"},
    )
    assert second.status_code == 201, second.text
    assert second.json()["version_number"] == 2

    current = await client.get(f"{API}/workspaces/{ws}/ip-narrative")
    assert current.status_code == 200, current.text
    body = current.json()
    assert body["current"]["version_number"] == 2
    assert body["current"]["card"]["motifs"] == ["反形式主义", "长期主义"]
    assert body["current"]["change_summary"] == "补一个母题"
