"""对话成稿：聊天 → 简报 → 改简报 → 写正文 的端到端链路。

要验证的不是 CRUD，而是五件「错了不会报错」的事：

1. **改简报不是 UPDATE**。改完之后旧的那份还在对话里 —— 用户要能回答
   「第二版和第三版差在哪」。
2. **同一份简报点两次只产一版**。连点「写正文」不该出两篇文章、两份成本。
3. **简报产出后再点「生成简报」是一次真正的重生成**，不是被幂等键吃掉。
4. **正文版里存着当时那份简报**。简报可以被继续改，改完再回头找「这版照的是
   哪一份」就找不到了，所以整份存进版本 metadata。
5. **聊天失败不吞用户消息**。助手答不上来时，用户那条已经存下，失败以
   ``NOTICE`` 形式留在对话里。
"""

from __future__ import annotations

import json
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.db.worker import WorkerSession
from xing.models.content import Content, ContentVersion
from xing.models.conversation import BRIEF, NOTICE
from xing.models.task import Task
from xing.worker import runner

API = "/api/v1"


@pytest.fixture
async def workspace(client: AsyncClient):
    response = await client.post(f"{API}/workspaces", json={"name": f"conv-{uuid4()}"})
    assert response.status_code == 201, response.text
    created = response.json()
    yield created

    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(text("delete from workspaces where id = :id"), {"id": created["id"]})
    await admin.dispose()


async def _conversation(client: AsyncClient, ws: str, payload: dict | None = None) -> dict:
    response = await client.post(f"{API}/workspaces/{ws}/conversations", json=payload or {})
    assert response.status_code == 201, response.text
    return response.json()


async def _say(client: AsyncClient, ws: str, conversation_id: str, content: str) -> list[dict]:
    response = await client.post(
        f"{API}/workspaces/{ws}/conversations/{conversation_id}/messages",
        json={"content": content},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _run_until(ws: str, task_id: str, *, tries: int = 8) -> str:
    """把一个具体任务跑到终态，返回它的状态。

    不用「一次 claim_and_run 就够」的写法：队列是全租户共享的池子，全量跑时
    前面文件留下的 READY 任务会先被领走，一次调用领不到自己的任务是常态。
    这也更接近真实 worker 的行为 —— 它本来就是循环领取。
    """
    status = "READY"
    for _ in range(tries):
        await runner.claim_and_run(worker_id="w-conv", workspace_id=UUID(ws))
        async with WorkerSession() as session:
            row = await session.scalar(select(Task.status).where(Task.id == UUID(task_id)))
        status = str(row)
        if status in ("SUCCEEDED", "FAILED", "CANCELLED"):
            return status
    return status


async def _detail(client: AsyncClient, ws: str, conversation_id: str) -> dict:
    response = await client.get(f"{API}/workspaces/{ws}/conversations/{conversation_id}")
    assert response.status_code == 200, response.text
    return response.json()


async def test_chat_turn_stores_both_sides_and_names_the_conversation(
    client: AsyncClient, workspace: dict
) -> None:
    ws = workspace["id"]
    conversation = await _conversation(client, ws)
    assert conversation["title"] is None

    messages = await _say(client, ws, conversation["id"], "我想写一篇关于推理成本的文章")
    assert [m["role"] for m in messages] == ["user", "assistant"]
    assert messages[0]["kind"] == "TEXT"
    assert messages[1]["content"]

    detail = await _detail(client, ws, conversation["id"])
    # 标题自动取首条用户消息：不必先想标题才能开始聊
    assert detail["conversation"]["title"] == "我想写一篇关于推理成本的文章"
    assert len(detail["messages"]) == 2


async def test_brief_generation_moves_the_pointer_and_is_idempotent(
    client: AsyncClient, workspace: dict
) -> None:
    ws = workspace["id"]
    conversation = await _conversation(client, ws)
    await _say(client, ws, conversation["id"], "写一篇讲推理成本为什么降不下来的文章")

    response = await client.post(
        f"{API}/workspaces/{ws}/conversations/{conversation['id']}/briefs",
        json={"content_type": "ARTICLE"},
    )
    assert response.status_code == 202, response.text
    task_id = response.json()["task_id"]

    # 同一状态下再点一次：幂等键相同，还是同一个任务
    again = await client.post(
        f"{API}/workspaces/{ws}/conversations/{conversation['id']}/briefs",
        json={"content_type": "ARTICLE"},
    )
    assert again.json()["task_id"] == task_id

    assert await _run_until(ws, task_id) == "SUCCEEDED"

    detail = await _detail(client, ws, conversation["id"])
    brief_messages = [m for m in detail["messages"] if m["kind"] == BRIEF]
    assert len(brief_messages) == 1
    assert brief_messages[0]["task_id"] == task_id

    brief = detail["current_brief"]
    assert brief is not None
    assert brief["working_title"]
    assert len(brief["title_options"]) >= 8
    assert 3 <= len(brief["outline"]) <= 6
    # 指针指向那条消息
    assert detail["conversation"]["current_brief_message_id"] == brief_messages[0]["id"]


async def test_editing_a_brief_appends_and_keeps_the_old_one(
    client: AsyncClient, workspace: dict
) -> None:
    ws = workspace["id"]
    conversation = await _conversation(client, ws)
    await _say(client, ws, conversation["id"], "写一篇关于推理成本的短文")
    queued = await client.post(
        f"{API}/workspaces/{ws}/conversations/{conversation['id']}/briefs",
        json={"content_type": "ARTICLE"},
    )
    await _run_until(ws, queued.json()["task_id"])

    detail = await _detail(client, ws, conversation["id"])
    first = detail["current_brief"]
    assert first is not None

    edited = dict(first)
    edited["working_title"] = "改过的标题：成本为什么降不下来"
    response = await client.patch(
        f"{API}/workspaces/{ws}/conversations/{conversation['id']}/brief",
        json={"brief": edited, "change_summary": "标题更准"},
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["kind"] == BRIEF
    assert payload["metadata"]["source"] == "human"
    assert payload["metadata"]["change_summary"] == "标题更准"

    after = await _detail(client, ws, conversation["id"])
    # 旧的那份还在：两份 BRIEF 消息共存，指针指向新的
    brief_messages = [m for m in after["messages"] if m["kind"] == BRIEF]
    assert len(brief_messages) == 2
    assert after["current_brief"]["working_title"] == "改过的标题：成本为什么降不下来"
    assert after["conversation"]["current_brief_message_id"] == payload["id"]


async def test_draft_uses_the_confirmed_brief_and_records_it(
    client: AsyncClient, workspace: dict
) -> None:
    ws = workspace["id"]
    conversation = await _conversation(client, ws)
    await _say(client, ws, conversation["id"], "写一篇关于推理成本的文章")

    no_brief = await client.post(
        f"{API}/workspaces/{ws}/conversations/{conversation['id']}/drafts",
        json={"content_type": "ARTICLE"},
    )
    assert no_brief.status_code == 409
    assert no_brief.json()["code"] == "NO_BRIEF"

    queued = await client.post(
        f"{API}/workspaces/{ws}/conversations/{conversation['id']}/briefs",
        json={"content_type": "ARTICLE"},
    )
    await _run_until(ws, queued.json()["task_id"])

    detail = await _detail(client, ws, conversation["id"])
    brief = detail["current_brief"]
    assert brief is not None

    response = await client.post(
        f"{API}/workspaces/{ws}/conversations/{conversation['id']}/drafts",
        json={"content_type": "ARTICLE"},
    )
    assert response.status_code == 202, response.text
    task_id = response.json()["task_id"]

    # 同一份简报再点一次：不产第二篇
    again = await client.post(
        f"{API}/workspaces/{ws}/conversations/{conversation['id']}/drafts",
        json={"content_type": "ARTICLE"},
    )
    assert again.json()["task_id"] == task_id

    assert await _run_until(ws, task_id) == "SUCCEEDED"

    async with WorkerSession() as session:
        contents = list(
            (await session.execute(select(Content).where(Content.workspace_id == UUID(ws))))
            .scalars()
            .all()
        )
        assert len(contents) == 1
        version = (
            await session.execute(
                select(ContentVersion).where(ContentVersion.content_id == contents[0].id)
            )
        ).scalar_one()

    # 正文版里存着当时那份简报：简报后来可以被继续改，
    # 不留快照的话「这版照的是哪一份」就永远说不清了
    stored = version.extra_metadata["brief_doc"]
    assert stored is not None
    assert stored["working_title"] == brief["working_title"]
    assert stored["thesis"] == brief["thesis"]
    assert contents[0].title == brief["working_title"]
    assert version.extra_metadata["char_count"] > 0


async def test_regenerating_after_a_brief_exists_is_a_new_task(
    client: AsyncClient, workspace: dict
) -> None:
    """简报产出后多了一条消息 → 幂等键变了 → 是一次真正的重生成。"""
    ws = workspace["id"]
    conversation = await _conversation(client, ws)
    await _say(client, ws, conversation["id"], "写一篇关于推理成本的文章")

    first = await client.post(
        f"{API}/workspaces/{ws}/conversations/{conversation['id']}/briefs",
        json={"content_type": "ARTICLE"},
    )
    await _run_until(ws, first.json()["task_id"])

    second = await client.post(
        f"{API}/workspaces/{ws}/conversations/{conversation['id']}/briefs",
        json={"content_type": "ARTICLE", "instruction": "换个更实操的角度"},
    )
    assert second.status_code == 202
    assert second.json()["task_id"] != first.json()["task_id"]

    await _run_until(ws, second.json()["task_id"])
    detail = await _detail(client, ws, conversation["id"])
    assert len([m for m in detail["messages"] if m["kind"] == BRIEF]) == 2


async def test_chat_failure_keeps_the_user_message(client: AsyncClient, workspace: dict) -> None:
    """助手答不上来时，用户那条必须还在 —— 否则用户会以为自己没发出去。"""
    ws = workspace["id"]
    conversation = await _conversation(client, ws)

    from xing.llm import task_runtime as runtime

    original = runtime.call_model

    async def boom(*args, **kwargs):
        raise RuntimeError("模型网关超时")

    runtime.call_model = boom
    try:
        messages = await _say(client, ws, conversation["id"], "在吗")
    finally:
        runtime.call_model = original

    assert messages[0]["role"] == "user"
    assert messages[1]["kind"] == NOTICE
    assert "模型网关超时" in messages[1]["content"]

    detail = await _detail(client, ws, conversation["id"])
    assert len(detail["messages"]) == 2


async def test_conversation_is_scoped_to_its_workspace(
    client: AsyncClient, workspace: dict
) -> None:
    """另一个工作区看不到这个会话 —— 路径里的 workspace_id 是唯一的租户来源。"""
    ws = workspace["id"]
    conversation = await _conversation(client, ws)

    other = await client.post(f"{API}/workspaces", json={"name": f"other-{uuid4()}"})
    other_id = other.json()["id"]
    try:
        response = await client.get(
            f"{API}/workspaces/{other_id}/conversations/{conversation['id']}"
        )
        assert response.status_code == 404

        listed = await client.get(f"{API}/workspaces/{other_id}/conversations")
        assert listed.json() == []
    finally:
        admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
        async with admin.begin() as conn:
            await conn.execute(text("delete from workspaces where id = :id"), {"id": other_id})
        await admin.dispose()


async def test_retrying_after_a_failure_really_creates_a_new_task(
    client: AsyncClient, workspace: dict
) -> None:
    """失败过的任务不能因为幂等键相同就把重试吃掉。

    ``dedup_key`` 是唯一索引，撞键时 ``create_task`` 返回**既有行**且不看状态。
    没有这一层，模型网关抖一下之后用户点「生成简报」得到的还是那条失败任务，
    界面表现是「点了没反应」—— 这类 bug 只能靠用例钉住。
    """
    ws = workspace["id"]
    conversation = await _conversation(client, ws)
    await _say(client, ws, conversation["id"], "写一篇关于推理成本的文章")

    first = await client.post(
        f"{API}/workspaces/{ws}/conversations/{conversation['id']}/briefs",
        json={"content_type": "ARTICLE"},
    )
    assert first.status_code == 202
    first_id = first.json()["task_id"]

    # 状态迁移有触发器守着，READY -> FAILED 不合法，必须走 RUNNING。
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    for status in ("RUNNING", "FAILED"):
        async with admin.begin() as conn:
            await conn.execute(
                text("update tasks set status = :status where id = :id"),
                {"status": status, "id": first_id},
            )
    await admin.dispose()

    second = await client.post(
        f"{API}/workspaces/{ws}/conversations/{conversation['id']}/briefs",
        json={"content_type": "ARTICLE"},
    )
    assert second.status_code == 202
    assert second.json()["task_id"] != first_id
    assert second.json()["dedup_key"] == f"{first.json()['dedup_key']}#r2"


async def test_conversation_stream_emits_deltas_then_done(
    client: AsyncClient, workspace: dict
) -> None:
    ws = workspace["id"]
    conversation = await _conversation(client, ws)

    chunks: list[str] = []
    async with client.stream(
        "POST",
        f"{API}/workspaces/{ws}/conversations/{conversation['id']}/messages/stream",
        json={"content": "我想写一篇关于推理成本的文章"},
    ) as response:
        assert response.status_code == 200, await response.aread()
        assert response.headers["content-type"].startswith("text/event-stream")
        async for chunk in response.aiter_text():
            chunks.append(chunk)

    events: list[dict] = []
    for block in "".join(chunks).split("\n\n"):
        for line in block.splitlines():
            if line.startswith("data: "):
                events.append(json.loads(line[6:]))

    types = [event["type"] for event in events]
    assert "delta" in types
    assert types[-1] == "done"
    assert types.index("delta") < types.index("done")
    streamed = "".join(event["text"] for event in events if event["type"] == "delta")
    done = events[-1]
    assert streamed == done["assistant_message"]["content"]
    assert done["user_message"]["role"] == "user"
    assert done["assistant_message"]["role"] == "assistant"

    detail = await _detail(client, ws, conversation["id"])
    assert len(detail["messages"]) == 2
    assert detail["messages"][1]["content"] == streamed
