"""创意下注：机检、排序、门槛、API + worker 闭环。"""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.content.evidence import load_citable_evidence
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
from xing.llm import task_runtime as runtime
from xing.models.content import Content, ContentVersion
from xing.models.conversation import Conversation, ConversationMessage
from xing.models.creative import (
    CreativeBrief,
    CreativeFeedback,
    CreativeSession,
    CreativeSignal,
    SessionStatus,
)
from xing.models.task import Task
from xing.models.topic import Topic, TopicEvent
from xing.worker import graph_writer as writer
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


def test_signal_type_is_mapped_to_idea_type() -> None:
    """模型把 AUDIENCE_PAIN 填进 idea_type 时，应映射成 AUDIENCE 而不是丢掉。"""
    signal = _signal(uuid4())
    kept, stats = verify_ideas([signal], [_draft(idea_type="AUDIENCE_PAIN")])
    assert len(kept) == 1, stats
    assert kept[0].idea_type == "AUDIENCE"
    assert stats["type_invalid"] == 0


def test_generic_why_you_is_dropped() -> None:
    signal = _signal(uuid4())
    kept, stats = verify_ideas([signal], [_draft(why_you="你有丰富经验，一定写得好")])
    assert kept == []
    assert stats["why_you_generic"] == 1


def test_trailing_period_outside_quote_is_accepted() -> None:
    """模型把句号留在「」外面不算编造：引用本体一致就该通过。"""
    signal = _signal(uuid4())
    draft = _draft(
        why_you=f"你在《签字权的真空》里写「{Q1.rstrip('。')}」，这句话说明签字的关键不是技术判断。"
    )
    kept, stats = verify_ideas([signal], [draft])
    assert len(kept) == 1, stats
    assert stats["why_you_generic"] == 0


def test_evidence_quote_without_trailing_period_resolves() -> None:
    signal = _signal(uuid4())
    kept, stats = verify_ideas([signal], [_draft(quote=Q1.rstrip("。"))])
    assert len(kept) == 1, stats
    assert stats["evidence_miss"] == 0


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

async def test_idea_feedback_and_brief_flow(
    client: AsyncClient, workspace: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """采纳 / 拒绝 / 编辑都留痕；采纳后能一键生成简报并排初稿。"""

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
    await generate_ideas(await _context(UUID(queued.json()["task_id"])))

    listed = await client.get(
        f"{API}/workspaces/{workspace['id']}/creative/sessions/{session['id']}/ideas"
    )
    idea = listed.json()[0]

    edited = await client.patch(
        f"{API}/workspaces/{workspace['id']}/creative/ideas/{idea['id']}",
        json={"title": "签字失效的责任转嫁视角"},
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["title"] == "签字失效的责任转嫁视角"

    empty = await client.patch(
        f"{API}/workspaces/{workspace['id']}/creative/ideas/{idea['id']}",
        json={},
    )
    assert empty.status_code == 422, empty.text

    rejected = await client.post(
        f"{API}/workspaces/{workspace['id']}/creative/ideas/{idea['id']}/reject",
        json={"reason_code": "TOO_GENERIC", "reason_text": "这个角度已经被写烂了"},
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["status"] == "REJECTED"

    # 先拒后选：PRD F2-19 要求同一创意可多次评价，历史不能被覆盖。
    selected = await client.post(
        f"{API}/workspaces/{workspace['id']}/creative/ideas/{idea['id']}/select"
    )
    assert selected.status_code == 200, selected.text
    assert selected.json()["status"] == "SELECTED"

    created = await client.post(
        f"{API}/workspaces/{workspace['id']}/creative/ideas/{idea['id']}/brief"
    )
    assert created.status_code == 201, created.text
    brief = created.json()
    assert brief["status"] == "READY"
    assert brief["conversation_id"]
    assert brief["brief_message_id"]
    assert brief["brief"]["working_title"] == "签字失效的责任转嫁视角"
    # P0：原文不再抄进要点，而是变成可编号的证据（编号 1）。
    # 抄进要点看起来「有依据」，实际不可引用，写作阶段只能凭常识补完。
    assert [s["evidence_refs"] for s in brief["brief"]["outline"]] == [[1], [1], []]

    # 重复生成返回同一份简报，不新建第二个会话。
    again = await client.post(
        f"{API}/workspaces/{workspace['id']}/creative/ideas/{idea['id']}/brief"
    )
    assert again.status_code == 201, again.text
    assert again.json()["id"] == brief["id"]
    assert again.json()["conversation_id"] == brief["conversation_id"]

    fetched = await client.get(
        f"{API}/workspaces/{workspace['id']}/creative/ideas/{idea['id']}/brief"
    )
    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["id"] == brief["id"]
    assert fetched.json()["version"] == 1
    assert fetched.json()["updated_at"] == fetched.json()["created_at"]

    # 人工改简报：插一条新 BRIEF 消息并移动指针，旧消息不覆盖（留痕）。
    brief_url = f"{API}/workspaces/{workspace['id']}/creative/ideas/{idea['id']}/brief"
    patched = await client.patch(
        brief_url,
        json={
            "thesis": "签字失效的责任不在签字人，在没给签字人退路的那套流程。",
            "change_summary": "把论点收到流程上",
        },
    )
    assert patched.status_code == 200, patched.text
    body = patched.json()
    assert body["brief"]["thesis"].startswith("签字失效的责任不在签字人")
    assert body["brief_message_id"] != brief["brief_message_id"]
    assert body["version"] == 2
    assert body["updated_at"] > body["created_at"]
    # 没提交的字段原样保留，不能因为只改一句就把整份简报重写掉。
    assert body["brief"]["outline"] == brief["brief"]["outline"]
    assert body["brief"]["audience"] == brief["brief"]["audience"]

    # 改坏了要挡住：只留 2 节的简报会让下游写作者缺一段，且成稿里看不出来。
    broken = await client.patch(brief_url, json={"outline": body["brief"]["outline"][:2]})
    assert broken.status_code == 422, broken.text
    assert broken.json()["code"] == "BRIEF_INVALID"

    # 空 patch 明确报错，而不是当成一次成功的保存。
    empty_patch = await client.patch(brief_url, json={})
    assert empty_patch.status_code == 422, empty_patch.text
    assert empty_patch.json()["code"] == "BRIEF_PATCH_EMPTY"

    # 提交一模一样的内容不产生新版本，否则「返工次数」会被误触放大。
    same = await client.patch(brief_url, json={"thesis": body["brief"]["thesis"]})
    assert same.status_code == 200, same.text
    assert same.json()["version"] == 2
    assert same.json()["brief_message_id"] == body["brief_message_id"]

    history = await client.get(
        f"{API}/workspaces/{workspace['id']}/creative/ideas/{idea['id']}/feedback"
    )
    assert history.status_code == 200, history.text
    events = history.json()
    assert [row["action"] for row in events] == ["EDIT", "REJECT", "ACCEPT"]
    assert all(row["created_by"] for row in events)

    async with WorkerSession() as db:
        feedback = (
            await db.scalars(
                select(CreativeFeedback).where(
                    CreativeFeedback.idea_id == UUID(idea["id"])
                )
            )
        ).all()
        assert {row.action for row in feedback} == {"REJECT", "ACCEPT", "EDIT"}

        # 采纳率 = ACCEPT / (ACCEPT + REJECT)，编辑不进入分母。
        accepts = sum(1 for row in feedback if row.action == "ACCEPT")
        rejects = sum(1 for row in feedback if row.action == "REJECT")
        assert accepts / (accepts + rejects) == 0.5

        row = await db.scalar(
            select(CreativeBrief).where(CreativeBrief.idea_id == UUID(idea["id"]))
        )
        assert row is not None
        assert row.conversation_id == UUID(brief["conversation_id"])

        message = await db.get(ConversationMessage, UUID(brief["brief_message_id"]))
        assert message is not None
        assert message.kind == "BRIEF"
        assert message.conversation_id == UUID(brief["conversation_id"])

        task = await db.scalar(
            select(Task).where(
                Task.workspace_id == UUID(workspace["id"]),
                Task.task_type == "write_content",
            )
        )
        assert task is not None
        assert task.input["conversation_id"] == brief["conversation_id"]
        assert task.input["brief_message_id"] == brief["brief_message_id"]

    # 跑一次 writer：初稿落库后，brief 和会话都要指回那篇稿子（F3-04）。
    async with WorkerSession() as db:
        write_task = await db.scalar(
            select(Task).where(
                Task.workspace_id == UUID(workspace["id"]),
                Task.task_type == "write_content",
            )
        )
        assert write_task is not None
        context = TaskContext.from_task(write_task)
    result = await writer.write_content(context)
    draft_id = result["content_id"]

    async with WorkerSession() as db:
        linked = await db.scalar(
            select(CreativeBrief).where(CreativeBrief.idea_id == UUID(idea["id"]))
        )
        assert linked is not None
        assert str(linked.content_id) == draft_id
        conversation = await db.get(Conversation, UUID(brief["conversation_id"]))
        assert conversation is not None
        assert str(conversation.content_id) == draft_id


async def test_brief_links_asset_evidence_to_topic(
    client: AsyncClient, workspace: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P0：采纳创意后简报必须挂到选题上，资产引文变成可编号的证据。"""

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
    await generate_ideas(await _context(UUID(queued.json()["task_id"])))

    idea = (
        await client.get(
            f"{API}/workspaces/{workspace['id']}/creative/sessions/{session['id']}/ideas"
        )
    ).json()[0]
    selected = await client.post(
        f"{API}/workspaces/{workspace['id']}/creative/ideas/{idea['id']}/select"
    )
    assert selected.status_code == 200, selected.text

    created = await client.post(
        f"{API}/workspaces/{workspace['id']}/creative/ideas/{idea['id']}/brief"
    )
    assert created.status_code == 201, created.text
    brief = created.json()

    ws = UUID(workspace["id"])
    async with WorkerSession() as db:
        conversation = await db.get(Conversation, UUID(brief["conversation_id"]))
        assert conversation is not None
        assert conversation.topic_id is not None
        topic_id = conversation.topic_id
        topic = await db.get(Topic, topic_id)
        assert topic is not None
        assert topic.status == "SELECTED"
        assert (topic.brief or {}).get("creative_idea_id") == idea["id"]
        rows = (
            await db.execute(
                select(TopicEvent.quote, TopicEvent.role, TopicEvent.weight)
                .where(TopicEvent.topic_id == topic_id)
                .order_by(TopicEvent.weight.desc())
            )
        ).all()

    assert [row.quote for row in rows] == [Q1]
    assert rows[0].role == "PRIMARY"

    evidence = await load_citable_evidence(workspace_id=ws, topic_id=topic_id)
    assert [item.body for item in evidence] == [Q1]
    assert evidence[0].index == 1

    # 重跑不产生第二个选题，也不重复挂证据。
    again = await client.post(
        f"{API}/workspaces/{workspace['id']}/creative/ideas/{idea['id']}/brief"
    )
    assert again.status_code == 201, again.text
    async with WorkerSession() as db:
        topics = await db.scalar(
            select(func.count())
            .select_from(Topic)
            .where(
                Topic.workspace_id == ws,
                Topic.brief["creative_idea_id"].astext == idea["id"],
            )
        )
        links = await db.scalar(
            select(func.count())
            .select_from(TopicEvent)
            .where(TopicEvent.topic_id == topic_id)
        )
    assert topics == 1
    assert links == 1

    # 端到端：走一遍真实的写作 handler（stub provider），证据必须到达 writer。
    # 这是 P0 的验收点 —— 以前创意链的 writer 拿到的是空证据列表。
    async with WorkerSession() as db:
        task_row = await db.scalar(
            select(Task)
            .where(Task.workspace_id == ws, Task.task_type == "write_content")
            .order_by(Task.created_at.desc())
            .limit(1)
        )
    assert task_row is not None
    await writer.write_content(await _context(task_row.id))

    async with WorkerSession() as db:
        content = await db.scalar(
            select(Content).where(Content.source_task_id == task_row.id)
        )
        assert content is not None
        version = await db.scalar(
            select(ContentVersion).where(
                ContentVersion.content_id == content.id,
                ContentVersion.version_number == 1,
            )
        )
        grounding = (version.extra_metadata or {}).get("grounding") or {}
    assert grounding.get("evidence_count") == 1
    assert grounding.get("evidence_chars") == len(Q1)


async def _new_topic(workspace_id: str, brief: dict | None) -> Topic:
    async with WorkerSession() as session:
        topic = Topic(
            workspace_id=UUID(workspace_id),
            title="那扇没关严的门",
            status="SELECTED",
            brief=brief,
        )
        session.add(topic)
        await session.commit()
        await session.refresh(topic)
        return topic


async def test_session_inherits_audience_from_topic_brief(
    client: AsyncClient, workspace: dict
) -> None:
    """从选题进入创作时，受众取选题简报的判断。

    以前 ``audience`` 是必填，前端只好写死一个演示值（'产品负责人'），
    于是每条从选题进来的会话都继承了它，选题自己的受众一次都没进过提示词。
    """
    audience = "习惯性委曲求全、因拒绝他人而内疚的讨好倾向者"
    topic = await _new_topic(workspace["id"], {"audience": audience, "thesis": "边界不是自私"})

    response = await client.post(
        f"{API}/workspaces/{workspace['id']}/creative/sessions",
        json={"goal": "那扇没关严的门", "format": "长文", "topic_id": str(topic.id)},
    )

    assert response.status_code == 201, response.text
    assert response.json()["audience"] == audience


async def test_session_without_any_audience_source_is_rejected(
    client: AsyncClient, workspace: dict
) -> None:
    """三条来源都取不到时创建必须失败，不能靠默认值蒙混过去。"""
    topic = await _new_topic(workspace["id"], {"thesis": "这条简报没写受众"})

    response = await client.post(
        f"{API}/workspaces/{workspace['id']}/creative/sessions",
        json={"goal": "那扇没关严的门", "format": "长文", "topic_id": str(topic.id)},
    )

    assert response.status_code == 422, response.text
    assert response.json()["code"] == "SESSION_AUDIENCE_REQUIRED"
