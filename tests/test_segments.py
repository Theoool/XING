"""段落切分与按段重写。

这一组用例守的是「只改这一段」这件事本身。它坏掉的方式都很安静：

- 切分把空行吃掉 → 每改一段，全文排版都变一次，而没人会去看 diff；
- 服务端按模型给的位置改 → 改错段，不报错；
- 合并后段数变了 → 后面所有段坐标集体漂移，改第三段会连带改第七段。

所以下面的断言都是**结构断言**（段数、hash、其余字符一字未动），不是
「读起来对不对」。
"""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.content import segments as segment_tools
from xing.core.config import settings
from xing.db.worker import privileged_worker_session
from xing.models.content import Content, ContentVersion
from xing.models.conversation import SEGMENT
from xing.models.task import Task
from xing.worker import runner

API = "/api/v1"

SAMPLE = (
    "# 为什么账单没降\n\n"
    "大多数技术负责人以为，推理成本就是单价乘 Token 数。\n\n"
    "## 一、单价降了，账单没降\n\n"
    "GPT-4o 的单价只有 GPT-4 的一半，但很多公司的账单持平甚至更高。\n\n"
    "- 重试与人工复核变多了\n"
    "- 上下文一次比一次长\n\n"
    "## 二、真正在涨的是三件事\n\n"
    "重试、长上下文、低效的 Prompt 设计。\n"
)


@pytest.fixture
async def workspace(client: AsyncClient):
    response = await client.post(f"{API}/workspaces", json={"name": f"seg-{uuid4()}"})
    assert response.status_code == 201, response.text
    created = response.json()
    yield created

    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(text("delete from workspaces where id = :id"), {"id": created["id"]})
    await admin.dispose()


# --- 切分器 -----------------------------------------------------------------


def test_split_keeps_every_character_of_the_original():
    """偏移量必须逐段对得上原文 —— 这是「其余字一个不动」的前提。"""
    parsed = segment_tools.split(SAMPLE)
    assert segment_tools.verify(SAMPLE, parsed)
    for segment in parsed:
        assert SAMPLE[segment.start : segment.end] == segment.text


def test_split_treats_a_fenced_block_as_one_segment():
    """围栏里的空行是内容，不是分隔符。"""
    body = "前言。\n\n```python\n\ndef f():\n    return 1\n\n```\n\n后记。\n"
    parsed = segment_tools.split(body)
    kinds = [s.kind for s in parsed]
    assert kinds == ["paragraph", "code", "paragraph"]
    assert "def f():" in parsed[1].text
    assert segment_tools.verify(body, parsed)


def test_heading_is_its_own_segment():
    """标题不跟正文绑在一起：改标题和改论证是两个请求。"""
    parsed = segment_tools.split(SAMPLE)
    assert parsed[0].kind == "heading"
    assert parsed[1].kind == "paragraph"


def test_replace_touches_only_the_target_segment():
    parsed = segment_tools.split(SAMPLE)
    target = parsed[4]
    merged = segment_tools.replace(SAMPLE, 4, "改过的这一段。", expect_hash=target.hash)

    after = segment_tools.split(merged)
    assert len(after) == len(parsed)
    assert after[4].text == "改过的这一段。"
    for index, segment in enumerate(after):
        if index == 4:
            continue
        assert segment.text == parsed[index].text
    # 空行数量不变：排版没被动过
    assert merged.count("\n\n") == SAMPLE.count("\n\n")


def test_replace_rejects_a_hash_mismatch():
    parsed = segment_tools.split(SAMPLE)
    with pytest.raises(ValueError, match="段落已变化"):
        segment_tools.replace(SAMPLE, 1, "新的", expect_hash="deadbeefdeadbeef")
    assert parsed[1].hash != "deadbeefdeadbeef"


def test_replace_rejects_a_rewrite_that_changes_segment_count():
    """新文本里带空行 → 段数变了 → 必须拒绝，否则后面所有段坐标集体漂移。"""
    with pytest.raises(ValueError, match="段数"):
        segment_tools.replace(SAMPLE, 1, "第一句。\n\n第二句。")


# --- 端到端 -----------------------------------------------------------------


async def _run_until(ws: UUID, task_id: UUID, *, tries: int = 8) -> str:
    """把指定任务跑到终态。

    队列是全租户共享的池子，一次 ``claim_and_run`` 可能领到别的文件留下的
    READY 任务 —— 全量跑时那样断言「这一次就一定跑到了我的任务」会随执行
    顺序变红。真实 worker 本来就是循环领取，这里照同一个模型写。
    """
    status = "READY"
    for _ in range(tries):
        await runner.claim_and_run(worker_id="w-seg", workspace_id=ws)
        async with privileged_worker_session() as session:
            status = str(await session.scalar(select(Task.status).where(Task.id == task_id)))
        if status in ("SUCCEEDED", "FAILED", "CANCELLED"):
            return status
    return status


async def _seed_content(
    ws: UUID, *, body: str = SAMPLE, with_segments: bool = True
) -> tuple[UUID, int]:
    """直接落一篇文章 + v1，不跑 writer —— 这里要测的是改写，不是写作。"""
    parsed = segment_tools.split(body)
    async with privileged_worker_session() as session:
        # created_by 有外键，必须用真实用户：先取工作区 owner，再插文章。
        owner = await session.scalar(
            text(
                "select user_id from workspace_members "
                "where workspace_id = :ws and role = 'OWNER' limit 1"
            ),
            {"ws": ws},
        )
        content = Content(
            workspace_id=ws,
            title="为什么账单没降",
            content_type="ARTICLE",
            status="DRAFT",
            current_version_number=1,
            lock_version=0,
            created_by=owner,
        )
        session.add(content)
        await session.flush()
        session.add(
            ContentVersion(
                workspace_id=ws,
                content_id=content.id,
                version_number=1,
                title=content.title,
                body=body,
                extra_metadata=(
                    {
                        "segments": [
                            {"index": s.index, "kind": s.kind, "hash": s.hash, "text": s.text}
                            for s in parsed
                        ]
                    }
                    if with_segments
                    else {}
                ),
                change_summary="seed",
            )
        )
        content_id = content.id
        await session.commit()
    return content_id, 1


async def test_rewrite_produces_a_new_version_and_leaves_others_alone(
    client: AsyncClient, workspace: dict
) -> None:
    ws = UUID(workspace["id"])
    content_id, _ = await _seed_content(ws)
    parsed = segment_tools.split(SAMPLE)
    index = 4

    async with privileged_worker_session() as session:
        task = Task(
            workspace_id=ws,
            task_type="rewrite_segment",
            priority=0,
            input={
                "content_id": str(content_id),
                "base_version": 1,
                "segment_index": index,
                "segment_hash": parsed[index].hash,
                "instruction": "写得更口语，短句",
            },
            dedup_key=f"seg-test-{uuid4()}",
        )
        session.add(task)
        await session.commit()
        task_id = task.id

    assert await _run_until(ws, task_id) == "SUCCEEDED"

    async with privileged_worker_session() as session:
        versions = list(
            (
                await session.execute(
                    select(ContentVersion)
                    .where(ContentVersion.content_id == content_id)
                    .order_by(ContentVersion.version_number)
                )
            )
            .scalars()
            .all()
        )
        content = await session.get(Content, content_id)

    assert [v.version_number for v in versions] == [1, 2]
    after = segment_tools.split(versions[1].body)
    assert len(after) == len(parsed)
    for i, segment in enumerate(after):
        if i == index:
            continue
        assert segment.text == parsed[i].text, f"第 {i} 段被改动了"

    # 段落快照跟着新版本一起落库，前端据此继续渲染铅笔
    snapshot = versions[1].extra_metadata["segments"]
    assert len(snapshot) == len(parsed)
    assert snapshot[index]["hash"] == after[index].hash
    assert versions[1].extra_metadata["base_version"] == 1
    assert versions[1].extra_metadata["rewritten_segment"] == index
    assert content is not None and content.current_version_number == 2


async def test_stale_segment_hash_fails_instead_of_editing_the_wrong_paragraph(
    client: AsyncClient, workspace: dict
) -> None:
    """用户看着旧版本点重写 → 必须失败，不能按旧坐标改新稿。"""
    ws = UUID(workspace["id"])
    content_id, _ = await _seed_content(ws)

    async with privileged_worker_session() as session:
        task = Task(
            workspace_id=ws,
            task_type="rewrite_segment",
            priority=0,
            input={
                "content_id": str(content_id),
                "base_version": 1,
                "segment_index": 1,
                "segment_hash": "0000000000000000",
                "instruction": "改一下",
            },
            dedup_key=f"seg-stale-{uuid4()}",
        )
        session.add(task)
        await session.commit()
        stale_id = task.id

    assert await _run_until(ws, stale_id) == "FAILED"

    async with privileged_worker_session() as session:
        failed = await session.get(Task, stale_id)
        assert failed is not None and failed.error["code"] == "SEGMENT_DRIFT"
        versions = list(
            (
                await session.execute(
                    select(ContentVersion.version_number).where(
                        ContentVersion.content_id == content_id
                    )
                )
            ).scalars()
        )
    assert versions == [1], "漂移时不允许产出新版本"


async def test_rewrite_endpoint_requires_a_draft(client: AsyncClient, workspace: dict) -> None:
    """会话还没有成稿时不允许改段 —— 报错要说人话，而不是 500。"""
    ws = workspace["id"]
    conversation = (await client.post(f"{API}/workspaces/{ws}/conversations", json={})).json()

    response = await client.post(
        f"{API}/workspaces/{ws}/conversations/{conversation['id']}/segments/0/rewrite",
        json={
            "base_version": 1,
            "segment_index": 0,
            "segment_hash": "abc123",
            "instruction": "改一下",
        },
    )
    assert response.status_code == 409
    assert response.json()["code"] == "NO_CONTENT"


async def test_rewrite_endpoint_rejects_mismatched_index(
    client: AsyncClient, workspace: dict
) -> None:
    ws = workspace["id"]
    conversation = (await client.post(f"{API}/workspaces/{ws}/conversations", json={})).json()

    response = await client.post(
        f"{API}/workspaces/{ws}/conversations/{conversation['id']}/segments/2/rewrite",
        json={
            "base_version": 1,
            "segment_index": 5,
            "segment_hash": "abc123",
            "instruction": "改一下",
        },
    )
    assert response.status_code == 422
    assert response.json()["code"] == "SEGMENT_INDEX_MISMATCH"


async def test_rewrite_notes_the_change_in_the_conversation(
    client: AsyncClient, workspace: dict
) -> None:
    """关联了会话时，改写结果要在对话里留一条 —— 用户回来能看到「改过这一段」。"""
    ws = UUID(workspace["id"])
    content_id, _ = await _seed_content(ws)
    parsed = segment_tools.split(SAMPLE)

    conversation = (
        await client.post(f"{API}/workspaces/{workspace['id']}/conversations", json={})
    ).json()
    async with privileged_worker_session() as session:
        await session.execute(
            text("update conversations set content_id = :c where id = :id"),
            {"c": content_id, "id": conversation["id"]},
        )
        task = Task(
            workspace_id=ws,
            task_type="rewrite_segment",
            priority=0,
            input={
                "content_id": str(content_id),
                "base_version": 1,
                "segment_index": 1,
                "segment_hash": parsed[1].hash,
                "instruction": "更口语",
                "conversation_id": conversation["id"],
            },
            dedup_key=f"seg-note-{uuid4()}",
        )
        session.add(task)
        await session.commit()
        note_task_id = task.id

    assert await _run_until(ws, note_task_id) == "SUCCEEDED"

    detail = (
        await client.get(f"{API}/workspaces/{workspace['id']}/conversations/{conversation['id']}")
    ).json()
    notes = [m for m in detail["messages"] if m["kind"] == SEGMENT]
    assert len(notes) == 1
    assert notes[0]["metadata"]["segment_index"] == 1
    assert notes[0]["metadata"]["version_number"] == 2


# --- 老稿子的分段派生 ------------------------------------------------------


async def test_detail_derives_segments_when_the_version_has_none(
    client: AsyncClient, workspace: dict
) -> None:
    """15 篇历史稿件没有快照，读详情时必须仍然拿得到段落坐标。

    不写库：详情是 GET，读接口产生写操作会让缓存、审计和并发读都变得不可解释。
    """
    ws = UUID(workspace["id"])
    content_id, _ = await _seed_content(ws, with_segments=False)

    detail = (await client.get(f"{API}/workspaces/{workspace['id']}/contents/{content_id}")).json()
    metadata = detail["current_version"]["metadata"]
    assert metadata["segments_derived"] is True
    assert len(metadata["segments"]) == len(segment_tools.split(SAMPLE))
    assert metadata["segments"][0]["text"]


async def test_derived_segments_are_not_persisted(client: AsyncClient, workspace: dict) -> None:
    """派生结果只出现在响应里，回查数据库仍为空 —— 否则第一次读就把历史冻住了。"""
    ws = UUID(workspace["id"])
    content_id, _ = await _seed_content(ws, with_segments=False)
    await client.get(f"{API}/workspaces/{workspace['id']}/contents/{content_id}")

    async with privileged_worker_session() as session:
        metadata = await session.scalar(
            select(ContentVersion.extra_metadata).where(
                ContentVersion.content_id == content_id, ContentVersion.version_number == 1
            )
        )
    assert not (metadata or {}).get("segments")


# --- 整篇改写 -------------------------------------------------------------


async def test_whole_revise_saves_a_new_version_and_keeps_the_old_one(
    client: AsyncClient, workspace: dict
) -> None:
    """整篇改写的产出是新版本，不是覆盖：旧版必须一个字符都不变。"""
    ws = UUID(workspace["id"])
    content_id, _ = await _seed_content(ws)

    enqueued = await client.post(
        f"{API}/workspaces/{workspace['id']}/contents/{content_id}/revise",
        json={"instruction": "整体压缩，保留结论", "base_version": 1},
    )
    assert enqueued.status_code == 202, enqueued.text
    task_id = enqueued.json()["task_id"]

    assert await _run_until(ws, UUID(task_id)) == "SUCCEEDED"

    async with privileged_worker_session() as session:
        rows = list(
            (
                await session.execute(
                    select(ContentVersion)
                    .where(ContentVersion.content_id == content_id)
                    .order_by(ContentVersion.version_number)
                )
            )
            .scalars()
            .all()
        )
    assert [row.version_number for row in rows] == [1, 2]
    assert rows[0].body == SAMPLE
    assert rows[1].extra_metadata["rewritten_scope"] == "document"
    assert rows[1].extra_metadata["segments"]


async def test_revise_twice_with_the_same_words_reuses_one_task(
    client: AsyncClient, workspace: dict
) -> None:
    """同一句话点两次只排一个任务：否则一次犹豫就是两份成本。"""
    ws = UUID(workspace["id"])
    content_id, _ = await _seed_content(ws)
    payload = {"instruction": "改得更短", "base_version": 1}

    first = await client.post(
        f"{API}/workspaces/{workspace['id']}/contents/{content_id}/revise", json=payload
    )
    second = await client.post(
        f"{API}/workspaces/{workspace['id']}/contents/{content_id}/revise", json=payload
    )
    assert first.json()["task_id"] == second.json()["task_id"]


# --- 对话里的一句话 → 一个动作 ---------------------------------------------


async def _revise_conversation(client: AsyncClient, workspace: dict, content_id: UUID) -> dict:
    response = await client.post(
        f"{API}/workspaces/{workspace['id']}/conversations",
        json={"content_id": str(content_id), "kind": "REVISE"},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def test_saying_rewrite_the_second_paragraph_enqueues_that_segment(
    client: AsyncClient, workspace: dict
) -> None:
    """「把第二段改短」必须落到第 2 个正文段（下标 3，前两段是标题和小标题）。

    这条用例的重点是**跳过标题**：切分器里 ``# 标题`` 也是一段，但没有人会说
    「第一段是标题」。按 index 直接取会把用户指的段落错开整整两段。
    """
    ws = UUID(workspace["id"])
    content_id, _ = await _seed_content(ws)
    conversation = await _revise_conversation(client, workspace, content_id)

    response = await client.post(
        f"{API}/workspaces/{workspace['id']}/conversations/{conversation['id']}/messages",
        json={"content": "把第二段改短"},
    )
    assert response.status_code == 201, response.text
    message = response.json()[-1]

    action = message["metadata"]["action"]
    assert action["kind"] == "REWRITE_SEGMENT"
    assert action["segment_ordinal"] == 2
    assert action["segment_index"] == 3
    assert message["task_id"] == action["task_id"]

    async with privileged_worker_session() as session:
        row = (
            await session.execute(
                select(Task.task_type, Task.input).where(Task.id == UUID(action["task_id"]))
            )
        ).one()
    assert row.task_type == "rewrite_segment"
    assert row.input["segment_index"] == 3
    assert row.input["conversation_id"] == conversation["id"]
    # 指令是原句，不是抽出来的「改短」：改写模型需要完整语境。
    assert row.input["instruction"] == "把第二段改短"


async def test_saying_rewrite_the_whole_thing_enqueues_a_document_revision(
    client: AsyncClient, workspace: dict
) -> None:
    ws = UUID(workspace["id"])
    content_id, _ = await _seed_content(ws)
    conversation = await _revise_conversation(client, workspace, content_id)

    response = await client.post(
        f"{API}/workspaces/{workspace['id']}/conversations/{conversation['id']}/messages",
        json={"content": "整篇太长了，压缩一下"},
    )
    assert response.status_code == 201, response.text
    message = response.json()[-1]

    action = message["metadata"]["action"]
    assert action["kind"] == "REVISE_DOCUMENT"

    async with privileged_worker_session() as session:
        row = (
            await session.execute(
                select(Task.task_type, Task.input).where(Task.id == UUID(action["task_id"]))
            )
        ).one()
    assert row.task_type == "rewrite_content"
    # 从对话里发起的改写要带上会话，改完才有人能在对话里看到「已存为 v2」。
    assert row.input["conversation_id"] == conversation["id"]


async def test_a_question_about_the_second_paragraph_does_not_touch_the_draft(
    client: AsyncClient, workspace: dict
) -> None:
    """「你觉得第二段改短好吗？」是在问意见。动了稿子就是不可接受的误判。"""
    ws = UUID(workspace["id"])
    content_id, _ = await _seed_content(ws)
    conversation = await _revise_conversation(client, workspace, content_id)

    response = await client.post(
        f"{API}/workspaces/{workspace['id']}/conversations/{conversation['id']}/messages",
        json={"content": "你觉得第二段改短一点好吗？"},
    )
    assert response.status_code == 201, response.text
    message = response.json()[-1]

    assert "action" not in (message["metadata"] or {})
    assert message["kind"] == "TEXT"

    async with privileged_worker_session() as session:
        count = await session.scalar(
            select(text("count(*)")).select_from(Task).where(Task.workspace_id == ws)
        )
    assert count == 0


async def test_asking_for_a_paragraph_that_does_not_exist_says_so_and_creates_nothing(
    client: AsyncClient, workspace: dict
) -> None:
    """说「第 99 段」时不能静默排一个会失败的任务 —— 当场告诉他只有几段。"""
    ws = UUID(workspace["id"])
    content_id, _ = await _seed_content(ws)
    conversation = await _revise_conversation(client, workspace, content_id)

    response = await client.post(
        f"{API}/workspaces/{workspace['id']}/conversations/{conversation['id']}/messages",
        json={"content": "把第99段删掉"},
    )
    assert response.status_code == 201, response.text
    message = response.json()[-1]

    assert message["kind"] == "NOTICE"
    assert "只有 4 段" in message["content"]

    async with privileged_worker_session() as session:
        count = await session.scalar(
            select(text("count(*)")).select_from(Task).where(Task.workspace_id == ws)
        )
    assert count == 0


async def test_a_message_with_an_explicit_segment_uses_that_coordinate(
    client: AsyncClient, workspace: dict
) -> None:
    """正文里点中某一段时，前端把切分下标一起带上来。

    这条路不解析自然语言：用户在界面上点的是哪个块，就是哪个块。所以哪怕
    这句话里一个「段」字都没有（「换成成本视角」），也必须落到那一段。
    """
    ws = UUID(workspace["id"])
    content_id, _ = await _seed_content(ws)
    conversation = await _revise_conversation(client, workspace, content_id)

    response = await client.post(
        f"{API}/workspaces/{workspace['id']}/conversations/{conversation['id']}/messages",
        json={
            "content": "换成成本视角，句子拆短",
            "segment_index": 3,
            "segment_hash": segment_tools.split(SAMPLE)[3].hash,
            "base_version": 1,
        },
    )
    assert response.status_code == 201, response.text
    messages = response.json()
    # 用户那句必须留在对话里：改完之后要能看见自己提的什么要求。
    assert messages[0]["role"] == "user"
    assert messages[0]["content"] == "换成成本视角，句子拆短"

    action = messages[-1]["metadata"]["action"]
    assert action["kind"] == "REWRITE_SEGMENT"
    assert action["segment_index"] == 3
    assert action["segment_ordinal"] == 2

    async with privileged_worker_session() as session:
        row = (
            await session.execute(
                select(Task.task_type, Task.input).where(Task.id == UUID(action["task_id"]))
            )
        ).one()
    assert row.task_type == "rewrite_segment"
    assert row.input["segment_hash"] == segment_tools.split(SAMPLE)[3].hash
