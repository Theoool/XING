"""原子提取：引文机检、幂等、以及「抽不到就诚实地说抽不到」。

这组用例的重点不是「模型写得好不好」，而是三件工程事实：

1. **quote 不是原文子串就丢弃。** 模型伪造引文是最贵的错误 —— 它此后会被
   当成原文引用，而没有任何人回头核对。
2. **重复提取不产生重复原子。** 手工重跑、租约回收、失败重试都会走到同一个
   handler，不幂等就是每重跑一次多一套原子。
3. **空结果也是一次成功。** 全部引文被丢弃时，任务 SUCCEEDED 但 ``count=0``、
   ``discarded=n``；谎报成功与假装失败都不对。

模型调用被替换成图里唯一的模型入口（``xing.graphs.state.chat_model``），因为 stub
的默认合成值过不了引文机检，而这里要验的正是机检本身。
真实模型下的抽取质量由 ``docs/H1_VALIDATION.md`` 那套人工流程负责，两边不重叠。
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from tests._chat_stub import patch_graph_model
from xing.core.config import settings
from xing.db.worker import dispose as dispose_worker
from xing.db.worker import privileged_worker_session
from xing.knowledge import extractor
from xing.knowledge.extractor import Atom, AtomBatch, verify_atoms
from xing.llm.stub import synthesize
from xing.models.knowledge import KnowledgeItem
from xing.models.task import Task
from xing.worker.context import TaskContext
from xing.worker.graph_insights import handle_extract_atoms

API = "/api/v1"

#: 正文里刻意留了一个换行（「是把风险」后面），用来验证「去空白后是子串」这条判据：
#: 网页和 PDF 转来的正文经常在句子中间断行，按字节比对会把真引文一起丢掉。
BODY = (
    "签字不是技术判断，是把风险\n转嫁给流程。\n"
    "当多个部门共享审批权时，个体责任被无限稀释。\n"
    "某银行信贷 AI 由三位总监联签，出事后各自撇清。\n"
)


@pytest.fixture(autouse=True)
async def _dispose_worker_engine():
    yield
    await dispose_worker()


@pytest.fixture
async def workspace(client: AsyncClient):
    response = await client.post(f"{API}/workspaces", json={"name": f"extract-{uuid4()}"})
    assert response.status_code == 201, response.text
    created = response.json()

    yield created

    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(text("delete from workspaces where id = :id"), {"id": created["id"]})
    await admin.dispose()


async def _create_content(client: AsyncClient, workspace_id: str, body: str = BODY) -> dict:
    created = await client.post(
        f"{API}/workspaces/{workspace_id}/contents",
        json={"title": "签字权的真空", "body": body},
    )
    assert created.status_code == 201, created.text
    return created.json()


def _patch_model(monkeypatch: pytest.MonkeyPatch, atoms: list[Atom]) -> None:
    def responder(_request: Any) -> AtomBatch:
        return AtomBatch(atoms=atoms)

    patch_graph_model(monkeypatch, responder)


async def _add_task(workspace_id: str, content_id: str) -> UUID:
    """直接建一条任务行。

    不走接口：接口的去重键会让三次「重跑」变成同一个任务，而这里要验证的正是
    「每次执行各自删旧插新」。生产里的重跑来自重试（attempt+1）或 ``force``，
    它们最终都落到同一个 handler。
    """
    async with privileged_worker_session() as session:
        task = Task(
            workspace_id=UUID(workspace_id),
            task_type=extractor.TASK_TYPE,
            input={"content_id": content_id, "version": 1},
        )
        session.add(task)
        await session.commit()
        return task.id


async def _task_context(task_id: UUID) -> TaskContext:
    async with privileged_worker_session() as session:
        task = await session.get(Task, task_id)
        assert task is not None
        return TaskContext.from_task(task)


async def _atoms(workspace_id: str) -> list[KnowledgeItem]:
    async with privileged_worker_session() as session:
        return list(
            (
                await session.execute(
                    select(KnowledgeItem).where(KnowledgeItem.workspace_id == workspace_id)
                )
            )
            .scalars()
            .all()
        )


# ---------------------------------------------------------------- 契约与机检


def test_schema_synthesizes_a_valid_stub_payload() -> None:
    """stub 直接按 ``AtomBatch.model_json_schema()`` 合成，不再维护 shape 镜像。"""
    schema = AtomBatch.model_json_schema()
    AtomBatch.model_validate(synthesize(schema, schema.get("$defs") or {}))


def test_verify_keeps_exact_quote() -> None:
    kept, discarded, over = verify_atoms(
        BODY, [Atom(kind="OPINION", statement="签字是责任转嫁", quote="签字不是技术判断")]
    )
    assert [atom.statement for atom in kept] == ["签字是责任转嫁"]
    assert (discarded, over) == (0, 0)


def test_verify_tolerates_line_breaks() -> None:
    """换行不该让一条真引文变成「伪造」。"""
    kept, discarded, _ = verify_atoms(
        BODY,
        [Atom(kind="OPINION", statement="责任被稀释", quote="是把风险转嫁给流程")],
    )
    assert len(kept) == 1
    assert discarded == 0


def test_verify_drops_fabricated_quote() -> None:
    kept, discarded, _ = verify_atoms(
        BODY,
        [
            Atom(kind="OPINION", statement="签字有用", quote="签字是最有效的风控手段"),
            Atom(kind="OPINION", statement="责任被稀释", quote="个体责任被无限稀释"),
        ],
    )
    assert [atom.statement for atom in kept] == ["责任被稀释"]
    assert discarded == 1


def test_verify_drops_short_and_duplicate_quotes() -> None:
    kept, discarded, _ = verify_atoms(
        BODY,
        [
            Atom(kind="OPINION", statement="太短", quote="签字"),
            Atom(kind="OPINION", statement="重复一", quote="个体责任被无限稀释"),
            Atom(kind="CASE", statement="重复二", quote="个体责任被无限稀释"),
        ],
    )
    assert len(kept) == 1
    assert discarded == 2


def test_verify_caps_output() -> None:
    """超过上限就截断并单独计数 —— 截断和丢弃不是一回事。"""
    body = "".join(f"第{i}条判断，这条判断的编号是{i}。\n" for i in range(25))
    atoms = [
        Atom(kind="OPINION", statement=f"第 {i} 条", quote=f"第{i}条判断，这条判断的编号是{i}")
        for i in range(25)
    ]
    kept, discarded, over = verify_atoms(body, atoms)
    assert len(kept) == extractor.MAX_ATOMS
    assert discarded == 0
    assert over == 25 - extractor.MAX_ATOMS


def test_duplicate_quotes_are_dropped() -> None:
    atoms = [
        Atom(kind="OPINION", statement=f"第 {i} 条", quote="个体责任被无限稀释") for i in range(3)
    ]
    kept, discarded, over = verify_atoms(BODY, atoms)
    assert (len(kept), discarded, over) == (1, 2, 0)


# ---------------------------------------------------------------- 端到端


async def test_endpoint_is_idempotent_per_version(
    client: AsyncClient, workspace: dict
) -> None:
    """同一版本点两次只排一个任务；改稿后是新任务。"""
    content = await _create_content(client, workspace["id"])
    url = f"{API}/workspaces/{workspace['id']}/contents/{content['id']}/atoms/extract"

    first = await client.post(url)
    assert first.status_code == 202, first.text
    second = await client.post(url)
    assert second.status_code == 202, second.text
    assert first.json()["task_id"] == second.json()["task_id"]

    revised = await client.post(
        f"{API}/workspaces/{workspace['id']}/contents/{content['id']}/versions",
        json={"body": BODY + "补写一句。", "change_summary": "补写"},
    )
    assert revised.status_code == 201, revised.text

    third = await client.post(url)
    assert third.status_code == 202, third.text
    assert third.json()["task_id"] != first.json()["task_id"], "改稿后应重新提取"

    forced = await client.post(f"{url}?force=true")
    assert forced.status_code == 202, forced.text
    assert forced.json()["task_id"] != third.json()["task_id"], "force 要能重抽同一版"


async def test_extracts_and_stores_verified_atoms(
    client: AsyncClient, workspace: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    content = await _create_content(client, workspace["id"])
    _patch_model(
        monkeypatch,
        [
            Atom(
                kind="OPINION",
                statement="签字是责任转嫁",
                quote="签字不是技术判断，是把风险转嫁给流程",
            ),
            Atom(kind="OPINION", statement="联签稀释责任", quote="个体责任被无限稀释"),
            Atom(
                kind="CASE",
                statement="银行联签无人负责",
                quote="三位总监联签，出事后各自撇清",
            ),
        ],
    )

    enqueued = await client.post(
        f"{API}/workspaces/{workspace['id']}/contents/{content['id']}/atoms/extract"
    )
    assert enqueued.status_code == 202, enqueued.text
    task_id = UUID(enqueued.json()["task_id"])

    result = await handle_extract_atoms(await _task_context(task_id))
    assert result["count"] == 3
    assert result["discarded"] == 0

    atoms = await _atoms(workspace["id"])
    assert len(atoms) == 3
    assert {atom.kind for atom in atoms} == {"OPINION", "CASE"}
    for atom in atoms:
        assert atom.asset_id is None, "内容原子不挂知识资产"
        assert str(atom.source_asset_id) == content["id"]
        assert atom.source_version_number == 1
        assert atom.extraction_run_id is not None
        assert atom.confidence < Decimal("1.0"), "未人工确认的原子不该是满分"
        assert atom.evidence_quote, "每条原子都必须留原文"
        assert atom.evidence_quote.replace("\n", "") in BODY.replace("\n", "")


async def test_second_run_replaces_instead_of_duplicating(
    client: AsyncClient, workspace: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """同一版本跑三次，原子数量不变（TODO 2.4）。"""
    content = await _create_content(client, workspace["id"])
    _patch_model(
        monkeypatch,
        [Atom(kind="OPINION", statement="签字是责任转嫁", quote="签字不是技术判断")],
    )

    counts = []
    for _ in range(3):
        task_id = await _add_task(workspace["id"], content["id"])
        result = await handle_extract_atoms(await _task_context(task_id))
        counts.append(result["count"])
        assert len(await _atoms(workspace["id"])) == 1, "重跑不能叠加原子"

    assert counts == [1, 1, 1]


async def test_all_fabricated_quotes_is_a_visible_empty_result(
    client: AsyncClient, workspace: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """全部丢弃时任务仍成功，但把丢弃数交出来。

    失败会让队列一直重试（重试也不会变出真引文）；谎报成功而不计数则会让
    「模型开始胡说」这件事完全不可见。
    """
    content = await _create_content(client, workspace["id"])
    _patch_model(
        monkeypatch,
        [Atom(kind="OPINION", statement="凭空一句", quote="这句话原文里根本没有出现过")],
    )

    enqueued = await client.post(
        f"{API}/workspaces/{workspace['id']}/contents/{content['id']}/atoms/extract"
    )
    task_id = UUID(enqueued.json()["task_id"])

    result = await handle_extract_atoms(await _task_context(task_id))
    assert result == {
        "content_id": content["id"],
        "version": 1,
        "count": 0,
        "discarded": 1,
        "over_cap": 0,
        "truncated": False,
    }
    assert await _atoms(workspace["id"]) == []
