"""编辑流程端到端：创建 → 排产 → 评审失败 → 修订。"""

from __future__ import annotations

from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.db.worker import privileged_worker_session
from xing.models.content import ContentVersion
from xing.models.task import Task
from xing.models.topic import Topic
from xing.services import editorial_service
from xing.worker import graph_deepener_support as deepener
from xing.worker.context import TaskContext

API = "/api/v1"


@pytest.fixture
async def workspace(client: AsyncClient):
    created = await client.post(f"{API}/workspaces", json={"name": f"run-{uuid4()}"})
    assert created.status_code == 201, created.text
    workspace = created.json()
    yield workspace
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(
            text("delete from workspaces where id = :id"), {"id": workspace["id"]}
        )
    await admin.dispose()


async def _seed_topic(workspace_id: UUID) -> UUID:
    async with privileged_worker_session() as session:
        topic = Topic(
            workspace_id=workspace_id,
            title="签字权的真空",
            status="CANDIDATE",
            brief={"stage": "EXPANDED", "angle": "从责任切", "audience": "企业"},
        )
        session.add(topic)
        await session.commit()
        return topic.id


async def test_topic_run_starts_research_and_waits(client: AsyncClient, workspace: dict) -> None:
    ws = UUID(workspace["id"])
    topic_id = await _seed_topic(ws)

    created = await client.post(
        f"{API}/workspaces/{workspace['id']}/editorial/runs",
        json={"topic_id": str(topic_id)},
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["run"]["stage"] == "research"
    assert body["action"] == "run_stage"
    assert body["task_id"]

    run_id = body["run"]["id"]
    async with privileged_worker_session() as session:
        task = await session.get(Task, UUID(body["task_id"]))
    assert task is not None
    assert task.task_type == "deepen_topic"
    assert task.input["topic_id"] == str(topic_id)
    assert task.input["editorial_run_id"] == run_id

    # 任务还在队列里 → 下一步是等待，不是重复排产。
    detail = await client.get(f"{API}/workspaces/{workspace['id']}/editorial/runs/{run_id}")
    assert detail.status_code == 200, detail.text
    payload = detail.json()
    assert payload["next_action"] == "wait"
    assert len(payload["tasks"]) == 1

    again = await client.post(
        f"{API}/workspaces/{workspace['id']}/editorial/runs/{run_id}/advance"
    )
    assert again.status_code == 200, again.text
    assert again.json()["action"] == "wait"
    assert again.json()["task_id"] is None

    listed = await client.get(f"{API}/workspaces/{workspace['id']}/editorial/runs")
    assert listed.status_code == 200, listed.text
    assert [item["id"] for item in listed.json()] == [run_id]


async def test_run_create_carries_content_type_into_draft_task(
    client: AsyncClient, workspace: dict
) -> None:
    """content_type 必须从建 run 一路传到 write_content 的入参。

    不传时 writer 永远按 ARTICLE 的篇幅档写，VIDEO_SCRIPT / POST 的金标走不到
    对应的体裁。
    """
    from xing.models.editorial import EditorialRun

    ws = UUID(workspace["id"])
    topic_id = await _seed_topic(ws)

    created = await client.post(
        f"{API}/workspaces/{workspace['id']}/editorial/runs",
        json={"topic_id": str(topic_id), "content_type": "VIDEO_SCRIPT"},
    )
    assert created.status_code == 201, created.text
    run_id = UUID(created.json()["run"]["id"])
    assert created.json()["run"]["content_type"] == "VIDEO_SCRIPT"

    async with privileged_worker_session() as session:
        run = await session.get(EditorialRun, run_id)
        assert run is not None
        assert (run.state or {}).get("content_type") == "VIDEO_SCRIPT"
        # 把 run 摆到写作阶段，看它排出来的 write_content 入参。
        run.stage = "draft"
        task_id = await editorial_service._enqueue_stage(  # noqa: SLF001
            session, run, "draft", run.created_by
        )
        await session.commit()
        assert task_id is not None
        task = await session.get(Task, task_id)
        assert task is not None
        assert task.task_type == "write_content"
        assert task.input["content_type"] == "VIDEO_SCRIPT"


async def test_run_create_rejects_unknown_content_type(
    client: AsyncClient, workspace: dict
) -> None:
    ws = UUID(workspace["id"])
    topic_id = await _seed_topic(ws)
    response = await client.post(
        f"{API}/workspaces/{workspace['id']}/editorial/runs",
        json={"topic_id": str(topic_id), "content_type": "BANANA"},
    )
    assert response.status_code == 422, response.text


async def test_review_failure_advances_into_revision(client: AsyncClient, workspace: dict) -> None:
    content = await client.post(
        f"{API}/workspaces/{workspace['id']}/contents",
        json={
            "title": "签字权的真空",
            "body": "签字不是技术判断，是把风险转嫁给流程。" * 20,
            "content_type": "ARTICLE",
        },
    )
    assert content.status_code == 201, content.text
    content_id = content.json()["id"]

    created = await client.post(
        f"{API}/workspaces/{workspace['id']}/editorial/runs",
        json={"content_id": content_id},
    )
    assert created.status_code == 201, created.text
    run = created.json()
    assert run["run"]["stage"] == "review"
    review_task_id = run["task_id"]
    assert review_task_id

    # 模拟评审跑完：FAIL + 一条可执行的 issue。
    # 状态机只允许 READY → RUNNING → SUCCEEDED，跳步会被触发器拒绝。
    async with privileged_worker_session() as session:
        await session.execute(
            update(Task)
            .where(Task.id == UUID(review_task_id))
            .values(
                status="RUNNING",
                locked_by="test-runner",
                locked_at=text("now()"),
                lease_expires_at=text("now() + interval '1 hour'"),
                started_at=text("now()"),
            )
        )
        await session.execute(
            update(Task)
            .where(Task.id == UUID(review_task_id))
            .values(
                status="SUCCEEDED",
                completed_at=text("now()"),
                output={"verdict": "FAIL", "score": 40, "issues": ["开头太绕，先给结论"]},
            )
        )
        await session.commit()

    detail = await client.get(
        f"{API}/workspaces/{workspace['id']}/editorial/runs/{run['run']['id']}"
    )
    payload = detail.json()
    assert payload["next_action"] == "revise"
    assert payload["gate"]["name"] == "G7"
    assert payload["gate"]["passed"] is False

    advanced = await client.post(
        f"{API}/workspaces/{workspace['id']}/editorial/runs/{run['run']['id']}/advance"
    )
    assert advanced.status_code == 200, advanced.text
    body = advanced.json()
    assert body["action"] == "revise"
    assert body["run"]["attempt"] == 1

    async with privileged_worker_session() as session:
        tasks = list(
            (
                await session.execute(
                    select(Task)
                    .where(Task.workspace_id == UUID(workspace["id"]))
                    .order_by(Task.created_at)
                )
            )
            .scalars()
            .all()
        )
    by_type = {}
    for task in tasks:
        by_type.setdefault(task.task_type, []).append(task)
    rewrites = by_type["rewrite_content"]
    assert len(rewrites) == 1
    assert rewrites[0].input["base_version"] == 1
    assert "开头太绕" in rewrites[0].input["instruction"]
    # 复审不在 revise 时排产：它要等修订后的 G6 重新通过，由控制面再建一条。
    # 顺手建两条会让「G6 没过但复审已经在跑」成为可能。
    reviews = by_type["review_content"]
    assert len(reviews) == 1
    assert "开头太绕" in rewrites[0].input["instruction"]


async def test_gate_draft_reads_grounding_without_anchor_warning(
    client: AsyncClient, workspace: dict
) -> None:
    content = await client.post(
        f"{API}/workspaces/{workspace['id']}/contents",
        json={"title": "接地检查", "body": "正文" * 100, "content_type": "ARTICLE"},
    )
    assert content.status_code == 201, content.text
    content_id = UUID(content.json()["id"])
    ws = UUID(workspace["id"])

    async with privileged_worker_session() as session:
        await session.execute(
            update(ContentVersion)
            .where(ContentVersion.content_id == content_id)
            .values(
                extra_metadata={
                    "grounding": {
                        "anchors": 0,
                        "bandwidth": 0.0,
                        "evidence_count": 3,
                        "citation_range_ok": True,
                    }
                }
            )
        )
        await session.commit()

        run = SimpleNamespace(workspace_id=ws, content_id=content_id, topic_id=None)
        gate = await editorial_service._gate_draft(session, run)  # noqa: SLF001

    assert gate.name == "G6"
    # 锚点/带宽现在只作为建议，不再单独阻断流程。
    assert gate.passed is True
    assert gate.blocking is False
    codes = {item.code for item in gate.findings}
    assert "ZERO_ANCHORS" not in codes
    assert "LOW_BANDWIDTH" in codes


async def test_run_driven_deepen_leaves_scheduling_to_the_control_plane(
    workspace: dict,
) -> None:
    """有 editorial run 时，deepen 不再自己建「写 + 审」。

    否则同一篇稿子会有两条生产线：一条来自 deepener 的固定链，
    一条来自控制面的阶段推进，dedup_key 不同，谁也拦不住谁。
    """
    ws = UUID(workspace["id"])
    ctx = TaskContext(
        id=uuid4(),
        workspace_id=ws,
        task_type="deepen_topic",
        input={"editorial_run_id": str(uuid4())},
        retry_count=0,
        max_retries=0,
    )
    topic = SimpleNamespace(id=uuid4(), title="测试选题")

    out = await deepener._maybe_enqueue_generation(ctx, topic, {})  # noqa: SLF001
    assert out["write_task_id"] == ""
    assert out["review_task_id"] == ""

    async with privileged_worker_session() as session:
        count = await session.scalar(
            select(text("count(*)")).select_from(Task).where(Task.workspace_id == ws)
        )
    assert int(count or 0) == 0


async def _stuck_at_review(client: AsyncClient, workspace: dict) -> tuple[str, str]:
    """造一条「轮次用尽、停在 review、WAITING_HUMAN」的作品。

    这正是真实故障现场：ask_human 只改 status、不改 stage，
    而旧代码只在 stage == "human" 时读人工结论。
    """
    content = await client.post(
        f"{API}/workspaces/{workspace['id']}/contents",
        json={
            "title": "签字权的真空",
            "body": "签字不是技术判断，是把风险转嫁给流程。" * 20,
            "content_type": "ARTICLE",
        },
    )
    assert content.status_code == 201, content.text
    content_id = content.json()["id"]

    created = await client.post(
        f"{API}/workspaces/{workspace['id']}/editorial/runs",
        json={"content_id": content_id},
    )
    assert created.status_code == 201, created.text
    run_id = created.json()["run"]["id"]
    task_id = created.json()["task_id"]

    async with privileged_worker_session() as session:
        await session.execute(
            update(Task)
            .where(Task.id == UUID(task_id))
            .values(
                status="RUNNING",
                locked_by="test-runner",
                locked_at=text("now()"),
                lease_expires_at=text("now() + interval '1 hour'"),
                started_at=text("now()"),
            )
        )
        await session.execute(
            update(Task)
            .where(Task.id == UUID(task_id))
            .values(
                status="SUCCEEDED",
                completed_at=text("now()"),
                output={
                    "verdict": "FAIL",
                    "score": 30,
                    "issues": ["篇幅超出上限：正文 1614 字，上限 1300 字"],
                },
            )
        )
        # 轮次已用尽：再推进一次就是 ask_human
        await session.execute(
            text(
                "update editorial_runs set stage='review', status='WAITING_HUMAN', "
                "attempt=max_rounds where id=:id"
            ),
            {"id": run_id},
        )
        await session.commit()
    return run_id, content_id


async def test_human_approve_finishes_a_run_stuck_at_review(
    client: AsyncClient, workspace: dict
) -> None:
    """通过必须真的结束流程 —— 即使 stage 停在 review。"""
    run_id, content_id = await _stuck_at_review(client, workspace)

    approved = await client.post(
        f"{API}/workspaces/{workspace['id']}/contents/{content_id}/approve",
        json={"comment": "可以发"},
    )
    assert approved.status_code == 200, approved.text

    advanced = await client.post(
        f"{API}/workspaces/{workspace['id']}/editorial/runs/{run_id}/advance"
    )
    assert advanced.status_code == 200, advanced.text
    body = advanced.json()
    assert body["action"] == "finish"
    assert body["run"]["status"] == "PASSED"
    assert body["run"]["stage"] == "done"


async def test_human_reject_starts_revision_with_the_comment(
    client: AsyncClient, workspace: dict
) -> None:
    """驳回必须真的改动稿子，并且把人的理由带进修订。"""
    run_id, content_id = await _stuck_at_review(client, workspace)

    rejected = await client.post(
        f"{API}/workspaces/{workspace['id']}/contents/{content_id}/reject",
        json={"comment": "第二段的论据不成立，重写这一段"},
    )
    assert rejected.status_code == 200, rejected.text

    advanced = await client.post(
        f"{API}/workspaces/{workspace['id']}/editorial/runs/{run_id}/advance"
    )
    assert advanced.status_code == 200, advanced.text
    body = advanced.json()
    assert body["action"] == "revise"
    assert body["run"]["status"] == "RUNNING"

    async with privileged_worker_session() as session:
        rewrite = await session.scalar(
            select(Task)
            .where(
                Task.workspace_id == UUID(workspace["id"]),
                Task.task_type == "rewrite_content",
            )
            .order_by(Task.created_at.desc())
        )
    assert rewrite is not None
    assert "第二段的论据不成立" in rewrite.input["instruction"]
    # 驳回只排这一条修订：run 内已经负责修订，content 侧不该再排一条旁路
    async with privileged_worker_session() as session:
        rewrites = list(
            (
                await session.execute(
                    select(Task).where(
                        Task.workspace_id == UUID(workspace["id"]),
                        Task.task_type == "rewrite_content",
                    )
                )
            )
            .scalars()
            .all()
        )
    assert len(rewrites) == 1


async def test_content_run_enqueues_title_task_with_review(
    client: AsyncClient, workspace: dict
) -> None:
    """成稿进入评审时必须同时排一条标题任务。

    回归：编辑流程接管排产后只建了 review_content，generate_titles 从未被
    创建，成稿的标题候选接口只能退回「原标题」。
    """
    content = await client.post(
        f"{API}/workspaces/{workspace['id']}/contents",
        json={
            "title": "签字权的真空",
            "body": "签字不是技术判断，是把风险转嫁给流程。" * 20,
            "content_type": "ARTICLE",
        },
    )
    assert content.status_code == 201, content.text
    content_id = content.json()["id"]

    created = await client.post(
        f"{API}/workspaces/{workspace['id']}/editorial/runs",
        json={"content_id": content_id},
    )
    assert created.status_code == 201, created.text

    async with privileged_worker_session() as session:
        title_tasks = list(
            (
                await session.execute(
                    select(Task).where(
                        Task.workspace_id == UUID(workspace["id"]),
                        Task.task_type == "generate_titles",
                    )
                )
            )
            .scalars()
            .all()
        )
    assert len(title_tasks) == 1
    assert title_tasks[0].input["content_id"] == content_id
    assert title_tasks[0].assigned_agent == "title_editor"
    # 标题任务不挂 editorial_run_id，避免跑完后误触发 auto_advance。
    assert "editorial_run_id" not in title_tasks[0].input
