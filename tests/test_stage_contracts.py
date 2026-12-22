"""阶段契约：下游必须消费上游的结构化产物。

这一组用例守的是 TDD §6.3 的不变量：字段写了没人读，普通测试不会红，
只有「提示词里必须出现上游内容」的断言才会红。
"""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.db.worker import privileged_worker_session
from xing.editorial.compiler import compile_review_pack
from xing.models.task import Task
from xing.models.topic import Topic
from xing.worker import graph_deepener_support as deepener
from xing.worker import graph_review_support as reviewer
from xing.worker.context import TaskContext

API = "/api/v1"


@pytest.fixture
async def workspace(client: AsyncClient):
    created = await client.post(f"{API}/workspaces", json={"name": f"contract-{uuid4()}"})
    assert created.status_code == 201, created.text
    workspace = created.json()
    yield workspace
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(
            text("delete from workspaces where id = :id"), {"id": workspace["id"]}
        )
    await admin.dispose()


async def _seed_topic(
    workspace_id: UUID, *, counterpoints: list[str] | None = None
) -> UUID:
    async with privileged_worker_session() as session:
        expand_task = Task(
            workspace_id=workspace_id,
            task_type="expand_topics",
            status="SUCCEEDED",
            input={},
            output={"missing_camps": ["CONDITIONAL"], "source_mix": {"MEDIA": 2}},
        )
        session.add(expand_task)
        await session.flush()
        topic = Topic(
            workspace_id=workspace_id,
            title="签字权的真空",
            description="签字失效",
            status="CANDIDATE",
            seed_task_id=expand_task.id,
            brief={
                "stage": "EXPANDED",
                "angle": "从责任归属切",
                "audience": "企业决策者",
                "thesis": "签字是责任转嫁，不是技术判断",
                "why_now": "新规施行",
                "stances": [
                    {
                        "label": "某财经媒体",
                        "camp": "OPPOSE",
                        "claim": "这是流程设计问题",
                    }
                ],
                "counterpoints": counterpoints or [],
            },
        )
        session.add(topic)
        await session.commit()
        return topic.id


def _ctx(workspace_id: UUID) -> TaskContext:
    return TaskContext(
        id=uuid4(),
        workspace_id=workspace_id,
        task_type="deepen_topic",
        input={},
        retry_count=0,
        max_retries=0,
    )


async def test_research_plan_prompt_consumes_stances_and_missing_camps(
    workspace: dict,
) -> None:
    """deepener 的检索规划必须看到 expander 采到的立场与缺口。

    P1 之前 ``_plan_prompt`` 只读 angle/audience/thesis/why_now，
    expander 花一次调用采到的立场池全部作废。
    """
    ws = UUID(workspace["id"])
    topic_id = await _seed_topic(ws)

    async with privileged_worker_session() as session:
        topic = await session.get(Topic, topic_id)
    assert topic is not None

    prompt = await deepener._plan_prompt(_ctx(ws), topic)
    assert "某财经媒体" in prompt
    assert "这是流程设计问题" in prompt
    assert "CONDITIONAL" in prompt
    assert "缺口" in prompt


async def test_review_prompt_consumes_counterpoints_and_gaps(workspace: dict) -> None:
    """评审必须拿到「它被要求检查的东西」。"""
    ws = UUID(workspace["id"])
    topic_id = await _seed_topic(ws, counterpoints=["如果补贴退坡，结论不成立"])

    pack = await compile_review_pack(
        workspace_id=ws,
        title="签字权的真空",
        content_type="ARTICLE",
        body="正文" * 200,
        meta={
            "brief_doc": {
                "goal": "解释签字为什么失效",
                "audience_state": "读者听过常见说法",
                "evidence_gaps": ["缺 2026 年数据"],
            }
        },
        topic_id=topic_id,
        research_task_id=None,
        focus="检查反例是否被回应",
        checks={"anchors": 3, "bandwidth": 0.31},
    )
    prompt = reviewer._build_prompt(pack)
    assert "如果补贴退坡，结论不成立" in prompt
    assert "缺 2026 年数据" in prompt
    assert "解释签字为什么失效" in prompt
    assert "anchors=3" in prompt
    assert prompt == pack.render()
