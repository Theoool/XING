"""知识库的 HTTP 层测试，走真实的 presign → PUT → commit → 解析链路。

刻意不 mock 对象存储：MinIO 就在 compose 里，用真的 PUT 才能验出「预签名 URL 的
Host 与 Content-Type 是否算对」—— 那是这一套里最容易错、也最难在本地复现的部分
（签名错了浏览器只会看到一个 403，没有任何解释）。
"""

from __future__ import annotations

import asyncio
from uuid import UUID, uuid4

import httpx
import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.cache import heartbeat
from xing.core.config import settings
from xing.db.worker import dispose as dispose_worker
from xing.db.worker import privileged_worker_session
from xing.knowledge.handler import embed_knowledge
from xing.worker import queue, runner
from xing.worker.context import TaskContext

API = "/api/v1"

TEXT = """第一份知识：定价不是成本加成。

用户在比较的时候，比的不是你的成本，而是「不买你会怎样」。
"""


@pytest.fixture(autouse=True)
async def _dispose_worker_engine():
    """worker 的连接池是模块级全局，用例之间必须清空：pytest-asyncio 每个用例
    新建事件循环，旧连接绑在已关闭的循环上，复用时会在 close 阶段炸
    "Event loop is closed"（与 test_worker 同一个坑）。"""
    yield
    await dispose_worker()


@pytest.fixture
async def workspace(client: AsyncClient):
    response = await client.post(f"{API}/workspaces", json={"name": f"kb-{uuid4()}"})
    assert response.status_code == 201, response.text
    created = response.json()

    yield created

    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(text("delete from workspaces where id = :id"), {"id": created["id"]})
    await admin.dispose()


async def _upload(
    client: AsyncClient, workspace_id: str, data: bytes, filename: str, mime: str = "text/markdown"
) -> dict:
    """申请位 → 真 PUT → 提交。返回 commit 的响应体。"""
    presign = await client.post(
        f"{API}/workspaces/{workspace_id}/knowledge/assets/presign",
        json={"filename": filename, "size_bytes": len(data), "mime": mime},
    )
    assert presign.status_code == 201, presign.text
    ticket = presign.json()

    # 直传对象存储，不经过 API —— 这正是「大文件不占 API 线程」的验证点。
    async with httpx.AsyncClient(timeout=30) as direct:
        put = await direct.put(ticket["upload_url"], content=data, headers=ticket["headers"])
    assert put.status_code == 200, put.text

    commit = await client.post(
        f"{API}/workspaces/{workspace_id}/knowledge/assets/{ticket['asset_id']}/commit"
    )
    assert commit.status_code == 200, commit.text
    return commit.json()


async def _run_once(workspace_id: str) -> bool:
    """领一条任务并跑掉，返回「确实领到了」。

    ``claim_one`` 返回 None 不算失败：别的用例可能留下了一个仍在跑的消费循环，
    它会把这条任务领走。调用方随后用 ``_settle`` 等待结果落库 —— 断言的是
    「解析完成」这个业务事实，不是「这条任务由我执行」。
    """
    async with privileged_worker_session() as session:
        task = await queue.claim_one(session, worker_id="kb-test", workspace_id=workspace_id)
        await session.commit()
    if task is None:
        return False
    outcome = await runner.run_task(task.id, worker_id="kb-test")
    assert outcome.status in {"SUCCEEDED", "SKIPPED"}, outcome
    return True


async def _drain(workspace_id: str, *, max_tasks: int = 10) -> None:
    """把这个工作区当前可领的任务都跑掉。

    解析成功会排一条 ``embed_knowledge``，所以「跑一次解析」不再等于
    「文件可用」—— 测试要跑到队列空，才是在验证用户看到的结果。
    """
    for _ in range(max_tasks):
        if not await _run_once(workspace_id):
            return


async def _settle(client: AsyncClient, workspace_id: str, *, timeout: float = 15.0) -> dict:
    """等到所有资产都离开 PENDING/PARSING，返回按文件名索引的最终状态。"""
    deadline = asyncio.get_running_loop().time() + timeout
    while True:
        rows = (await client.get(f"{API}/workspaces/{workspace_id}/knowledge/assets")).json()
        if rows and all(row["status"] in {"READY", "FAILED"} for row in rows):
            return {row["filename"]: row for row in rows}
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError(f"解析没有在 {timeout}s 内结束：{rows}")
        await asyncio.sleep(0.5)


async def test_upload_commit_parse_then_items(client: AsyncClient, workspace: dict) -> None:
    workspace_id = workspace["id"]
    committed = await _upload(client, workspace_id, TEXT.encode(), "pricing.md", "text/markdown")

    asset = committed["asset"]
    assert committed["duplicate"] is False
    assert asset["status"] == "PENDING"
    assert asset["sha256"] and len(asset["sha256"]) == 64

    await _drain(workspace_id)
    settled = await _settle(client, workspace_id)

    parsed = settled["pricing.md"]
    assert parsed["status"] == "READY", parsed
    assert parsed["char_count"] == len(TEXT.strip())
    assert parsed["error"] is None

    items = await client.get(f"{API}/workspaces/{workspace_id}/knowledge/items")
    assert items.status_code == 200
    rows = items.json()
    assert len(rows) == 1
    assert rows[0]["kind"] == "KNOWLEDGE"
    assert rows[0]["confirmed_by_user"] is False
    assert rows[0]["excerpt"].startswith("第一份知识")

    detail = await client.get(f"{API}/workspaces/{workspace_id}/knowledge/items/{rows[0]['id']}")
    assert detail.json()["body"].startswith("第一份知识：定价不是成本加成。")
    assert "excerpt" not in detail.json()


async def test_same_bytes_twice_is_deduped(client: AsyncClient, workspace: dict) -> None:
    """同一个文件传两次：第二次不新增资产、不重复解析。"""
    workspace_id = workspace["id"]
    first = await _upload(client, workspace_id, TEXT.encode(), "a.md")
    second = await _upload(client, workspace_id, TEXT.encode(), "b.md")

    assert second["duplicate"] is True
    assert second["asset"]["id"] == first["asset"]["id"]

    assets = await client.get(f"{API}/workspaces/{workspace_id}/knowledge/assets")
    assert len(assets.json()) == 1


async def test_size_mismatch_is_rejected(client: AsyncClient, workspace: dict) -> None:
    """声明 10KB、实际传 10 字节 —— 上传被截断了，不能当成一份完整文件收下。"""
    workspace_id = workspace["id"]
    presign = await client.post(
        f"{API}/workspaces/{workspace_id}/knowledge/assets/presign",
        json={"filename": "truncated.md", "size_bytes": 10240, "mime": "text/markdown"},
    )
    ticket = presign.json()
    async with httpx.AsyncClient() as direct:
        await direct.put(ticket["upload_url"], content=b"tiny", headers=ticket["headers"])

    response = await client.post(
        f"{API}/workspaces/{workspace_id}/knowledge/assets/{ticket['asset_id']}/commit"
    )
    assert response.status_code == 422
    assert response.json()["code"] == "SIZE_MISMATCH"


async def test_commit_without_upload_reports_missing_object(
    client: AsyncClient, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    presign = await client.post(
        f"{API}/workspaces/{workspace_id}/knowledge/assets/presign",
        json={"filename": "ghost.md", "size_bytes": 10, "mime": "text/markdown"},
    )
    ticket = presign.json()

    response = await client.post(
        f"{API}/workspaces/{workspace_id}/knowledge/assets/{ticket['asset_id']}/commit"
    )
    assert response.status_code == 409
    assert response.json()["code"] == "UPLOAD_MISSING"


async def test_unparseable_file_lands_failed_with_reason(
    client: AsyncClient, workspace: dict
) -> None:
    """二进制垃圾：任务失败，资产上有可读原因 —— 而不是一条空知识。"""
    workspace_id = workspace["id"]
    await _upload(
        client, workspace_id, b"\x00\x01\x02" * 50, "blob.bin", "application/octet-stream"
    )

    async with privileged_worker_session() as session:
        task = await queue.claim_one(session, worker_id="kb-test", workspace_id=workspace_id)
        await session.commit()
    assert task is not None
    outcome = await runner.run_task(task.id, worker_id="kb-test")
    assert outcome.status == "FAILED"

    assets = await client.get(f"{API}/workspaces/{workspace_id}/knowledge/assets")
    failed = assets.json()[0]
    assert failed["status"] == "FAILED"
    assert "不支持" in failed["error"]


async def test_confirm_is_one_way(client: AsyncClient, workspace: dict) -> None:
    workspace_id = workspace["id"]
    await _upload(client, workspace_id, TEXT.encode(), "c.md")
    await _drain(workspace_id)
    await _settle(client, workspace_id)
    item = (await client.get(f"{API}/workspaces/{workspace_id}/knowledge/items")).json()[0]

    confirmed = await client.patch(
        f"{API}/workspaces/{workspace_id}/knowledge/items/{item['id']}",
        json={"confirmed": True, "kind": "OPINION"},
    )
    assert confirmed.status_code == 200
    assert confirmed.json()["confirmed_by_user"] is True
    assert confirmed.json()["kind"] == "OPINION"

    # 撤回不是「取消勾选」：确认是对真实性的背书，撤回要删掉重来。
    back = await client.patch(
        f"{API}/workspaces/{workspace_id}/knowledge/items/{item['id']}",
        json={"confirmed": False},
    )
    assert back.status_code == 422
    assert back.json()["code"] == "CONFIRM_IRREVERSIBLE"


async def test_delete_asset_removes_items(client: AsyncClient, workspace: dict) -> None:
    workspace_id = workspace["id"]
    committed = await _upload(client, workspace_id, TEXT.encode(), "d.md")
    await _drain(workspace_id)
    await _settle(client, workspace_id)

    response = await client.delete(
        f"{API}/workspaces/{workspace_id}/knowledge/assets/{committed['asset']['id']}"
    )
    assert response.status_code == 204

    assert (await client.get(f"{API}/workspaces/{workspace_id}/knowledge/assets")).json() == []
    assert (await client.get(f"{API}/workspaces/{workspace_id}/knowledge/items")).json() == []


async def test_cancel_pending_upload_removes_placeholder(
    client: AsyncClient, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    presign = await client.post(
        f"{API}/workspaces/{workspace_id}/knowledge/assets/presign",
        json={"filename": "cancel.md", "size_bytes": 10, "mime": "text/markdown"},
    )
    assert presign.status_code == 201, presign.text
    asset_id = presign.json()["asset_id"]

    cancelled = await client.post(
        f"{API}/workspaces/{workspace_id}/knowledge/assets/{asset_id}/cancel"
    )
    assert cancelled.status_code == 204, cancelled.text
    listed = await client.get(f"{API}/workspaces/{workspace_id}/knowledge/assets")
    assert listed.json() == []


async def test_committing_duplicate_pending_asset_enqueues_parse(
    client: AsyncClient, workspace: dict
) -> None:
    """已提交但仍在 PENDING（尚未解析）时再次上传同一份文件：复用原资产且不重复排队。"""
    workspace_id = workspace["id"]
    data = TEXT.encode()
    first = await _upload(client, workspace_id, data, "pending.md")
    assert first["duplicate"] is False
    asset_id = first["asset"]["id"]

    committed = await _upload(client, workspace_id, data, "duplicate.md")
    assert committed["duplicate"] is True
    assert committed["asset"]["id"] == asset_id

    async with privileged_worker_session() as session:
        count = await session.scalar(
            text(
                "select count(*) from tasks "
                "where workspace_id = :ws and task_type = 'parse_knowledge' "
                "and input->>'asset_id' = :asset"
            ),
            {"ws": workspace_id, "asset": asset_id},
        )
    assert count == 1


async def test_other_workspace_cannot_see_assets(client: AsyncClient, workspace: dict) -> None:
    """RLS 是唯一防线：换一个工作区读同一个路径前缀，必须什么都读不到。"""
    await _upload(client, workspace["id"], TEXT.encode(), "e.md")

    other = await client.post(f"{API}/workspaces", json={"name": f"kb-{uuid4()}"})
    other_id = other.json()["id"]
    try:
        listed = await client.get(f"{API}/workspaces/{other_id}/knowledge/assets")
        assert listed.status_code == 200
        assert listed.json() == []
    finally:
        admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
        async with admin.begin() as conn:
            await conn.execute(text("delete from workspaces where id = :id"), {"id": other_id})
        await admin.dispose()


# ------------------------------------------------------------------ W4：切片与向量

#: 一段有结构的中文。够长到切出多块，又不至于慢。
LONG = "".join(
    f"第{i}段。定价不是成本加成，用户在比较的时候，比的不是你的成本，"
    "而是「不买你会怎样」。这句话决定了报价时该看什么，也决定了降价为什么常常没用。\n\n"
    for i in range(1, 121)
)


async def test_asset_is_ready_only_after_chunks_exist(client: AsyncClient, workspace: dict) -> None:
    """READY 的含义是「能被检索到」，不是「文本读出来了」。

    只跑解析那一条任务，资产必须还停在 PARSING，且库里没有切片 ——
    否则一份没有切片的文档会被标成可用，而它在检索里等于不存在。

    有 worker 在跑时跳过：它可能在我们查之前就把刚排上的索引任务领走，
    这样「中间态」就不存在了。跳过好过一条时红时绿的断言 ——
    另一条用例（README + 切片数）已经在有 worker 的情况下覆盖了终点。
    """
    if await heartbeat.live():
        pytest.skip("有 worker 在跑，中间态无法确定性观察")

    workspace_id = workspace["id"]
    committed = await _upload(client, workspace_id, LONG.encode(), "long.md")
    asset_id = committed["asset"]["id"]

    assert await _run_once(workspace_id) is True  # 只跑 parse

    rows = (await client.get(f"{API}/workspaces/{workspace_id}/knowledge/assets")).json()
    assert rows[0]["status"] == "PARSING"
    async with privileged_worker_session() as session:
        chunks = await session.scalar(
            text("select count(*) from knowledge_chunks where asset_id = :id"), {"id": asset_id}
        )
    assert chunks == 0

    await _drain(workspace_id)
    settled = await _settle(client, workspace_id)
    assert settled["long.md"]["status"] == "READY"


async def test_every_chunk_has_a_1024_dim_vector(client: AsyncClient, workspace: dict) -> None:
    """验收：全部切片都有向量、维度一致、没有 NULL。"""
    workspace_id = workspace["id"]
    committed = await _upload(client, workspace_id, LONG.encode(), "vec.md")
    asset_id = committed["asset"]["id"]

    await _drain(workspace_id)
    settled = await _settle(client, workspace_id)
    assert settled["vec.md"]["status"] == "READY", settled
    assert settled["vec.md"]["char_count"] == len(LONG.strip())

    async with privileged_worker_session() as session:
        total, nulls, lowest, highest, empty = (
            await session.execute(
                text(
                    """
                    select count(*),
                           count(*) filter (where embedding is null),
                           min(vector_dims(embedding)),
                           max(vector_dims(embedding)),
                           count(*) filter (where content = '')
                      from knowledge_chunks
                     where asset_id = :id
                    """
                ),
                {"id": asset_id},
            )
        ).one()

        # 全文索引是 generated column，且 0015 之后基于应用侧分词结果：
        # 「定价」是一个独立词元，搜它应当命中所有含这两个字的切片。
        # 这正是 0015 修掉的行为 —— 改造前同一个查询命中 0 条，因为整句
        # 「定价不是成本加成」被 simple 配置当成了单个词元。
        hits = await session.scalar(
            text(
                "select count(*) from knowledge_chunks "
                "where asset_id = :id and tsv @@ to_tsquery('simple', '定价')"
            ),
            {"id": asset_id},
        )

    assert total >= 2, "几千字的内容也该切出多块"
    assert nulls == 0
    assert (lowest, highest) == (1024, 1024)
    assert empty == 0
    assert hits == total


async def test_embedding_is_billed_under_its_own_purpose(
    client: AsyncClient, workspace: dict
) -> None:
    """向量化必须在账本里可见：``purpose=embed``、有花费、没有输出 token。"""
    workspace_id = workspace["id"]
    await _upload(client, workspace_id, LONG.encode(), "bill.md")

    await _drain(workspace_id)
    await _settle(client, workspace_id)

    async with privileged_worker_session() as session:
        rows = (
            await session.execute(
                text(
                    """
                    select c.model_name, c.input_tokens, c.output_tokens, c.cost, c.status,
                           r.agent_name, r.status
                      from llm_calls c
                      join agent_runs r on r.id = c.run_id
                     where c.workspace_id = :ws and c.purpose = 'embed'
                    """
                ),
                {"ws": workspace_id},
            )
        ).all()

    assert rows, "向量化调用没有记账"
    for model_name, input_tokens, output_tokens, cost, status, agent_name, run_status in rows:
        assert model_name == settings.embedding_model
        assert input_tokens > 0
        # embedding 没有输出 token；有了说明计费口径串了
        assert output_tokens == 0
        assert cost > 0
        assert status == "SUCCEEDED"
        assert agent_name == "knowledge_indexer"
        assert run_status == "SUCCEEDED"

    # 一次上传按批量上限分批：2400 字左右的内容不该只有一次调用，
    # 也不该比「块数」还多。
    async with privileged_worker_session() as session:
        chunks = await session.scalar(
            text("select count(*) from knowledge_chunks where workspace_id = :ws"),
            {"ws": workspace_id},
        )
    assert len(rows) <= max(1, chunks // settings.embedding_batch + 1)


async def test_rerun_does_not_duplicate_chunks(client: AsyncClient, workspace: dict) -> None:
    """重跑索引（人工补跑、租约回收）必须是覆盖，不是追加。

    直接再调一次 handler：这条路就是「任务被重试」的实际形状。
    不走「把任务状态改回 READY」的捷径 —— 状态机不允许 SUCCEEDED → READY，
    它拦的正是「用一个非法迁移去伪造一次重跑」这种测试写法。
    """
    workspace_id = workspace["id"]
    committed = await _upload(client, workspace_id, LONG.encode(), "rerun.md")
    asset_id = committed["asset"]["id"]

    await _drain(workspace_id)
    await _settle(client, workspace_id)

    async with privileged_worker_session() as session:
        first = await session.scalar(
            text("select count(*) from knowledge_chunks where asset_id = :id"), {"id": asset_id}
        )
        task_id = await session.scalar(
            text("select id from tasks where workspace_id = :ws and task_type = 'embed_knowledge'"),
            {"ws": workspace_id},
        )

    # retry_count=1 → attempt=2：重试是一次新的执行，不是一个新任务。
    retry = TaskContext(
        id=UUID(str(task_id)),
        workspace_id=UUID(workspace_id),
        task_type="embed_knowledge",
        input={"asset_id": asset_id},
        retry_count=1,
        max_retries=3,
    )
    await embed_knowledge(retry)

    async with privileged_worker_session() as session:
        second = await session.scalar(
            text("select count(*) from knowledge_chunks where asset_id = :id"), {"id": asset_id}
        )
        nulls = await session.scalar(
            text(
                "select count(*) from knowledge_chunks where asset_id = :id and embedding is null"
            ),
            {"id": asset_id},
        )
    assert second == first
    assert nulls == 0


async def test_hundred_thousand_char_document_is_fully_embedded(
    client: AsyncClient, workspace: dict
) -> None:
    """W4 的验收条件：10 万字的文档切块后**每一块**都有 1024 维向量。

    这条单独存在（而不是把上面那条的文本调大）是因为它同时验证「批次的上界」：
    200 块要发 20 次请求，任何一次漏掉都会在这里以 NULL 的形式露出来。
    而按块遍历查 NULL，比只查 count 更容易读出错在哪。
    """
    workspace_id = workspace["id"]
    body = "".join(
        f"第{index}条判断：定价不是成本加成，用户在比较的时候比的是「不买你会怎样」。"
        "这段话要足够长，才能把一份十万字的文档撑起来，也才能切出足够多的块。\n\n"
        for index in range(1400)
    )
    assert len(body) > 100_000

    committed = await _upload(client, workspace_id, body.encode(), "big.md")
    asset_id = committed["asset"]["id"]

    await _drain(workspace_id)
    settled = await _settle(client, workspace_id, timeout=60.0)
    assert settled["big.md"]["status"] == "READY", settled

    async with privileged_worker_session() as session:
        total, nulls, dims = (
            await session.execute(
                text(
                    """
                    select count(*),
                           count(*) filter (where embedding is null),
                           array_agg(distinct vector_dims(embedding))
                      from knowledge_chunks
                     where asset_id = :id
                    """
                ),
                {"id": asset_id},
            )
        ).one()
        calls = await session.scalar(
            text(
                "select count(*) from llm_calls "
                " where workspace_id = :ws and purpose = 'embed' and status = 'SUCCEEDED'"
            ),
            {"ws": workspace_id},
        )

    assert total > 150, "十万字应该切出上百块"
    assert nulls == 0
    assert dims == [1024]
    # 每批最多 embedding_batch 条：调用次数必须是块数的上取整，多一次就是多发了一批
    assert calls == -(-total // settings.embedding_batch)
