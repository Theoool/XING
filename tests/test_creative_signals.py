"""创作会话与信号挖掘：门槛、合并、幂等、以及「预览就是实际读到的」。

这组用例的重点不是模型写得好不好，而是四条工程事实：

1. **引文必须是已存在的原子引文。** 锚不到原子就没有落点，界面点不回去；
   混着一条伪造引文的信号比全伪造更危险，因为它看起来是真的。
2. **门槛按类型判。** THEME / POSITION / TENSION / EVOLUTION 至少两篇出处，
   一条「主题」只有一个出处，说明它只是那篇文章里的一句话。
3. **重挖是整体替换。** 信号没有业务主键（两次挖出的措辞不会逐字相同），
   只能先删后插；否则每重挖一次，信号列表就长一倍。
4. **范围在创建时冻结。** 预览之后新建的文章不该偷偷进入这次会话。

模型调用替换成图里唯一的模型入口（``xing.graphs.state.chat_model``）：stub 的
默认合成值过不了引文机检，而这里要验的正是机检本身。
"""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from tests._chat_stub import patch_graph_model
from xing.core.config import settings
from xing.creative.signals import AtomRef, SignalBatch, SignalDraft, verify_signals
from xing.db.worker import dispose as dispose_worker
from xing.db.worker import privileged_worker_session
from xing.llm.stub import synthesize
from xing.models.creative import CreativeSession, CreativeSignal, SessionStatus
from xing.models.knowledge import KnowledgeItem
from xing.models.task import Task
from xing.worker.context import TaskContext
from xing.worker.graph_creative import handle_mine_signals

API = "/api/v1"

BODY_A = (
    "签字不是技术判断，是把风险转嫁给流程。\n"
    "当多个部门共享审批权时，个体责任被无限稀释。\n"
)
BODY_B = (
    "联签看起来是集体决策，实际是集体免责。\n"
    "三位总监联签，出事后各自撇清。\n"
)
Q1 = "签字不是技术判断，是把风险转嫁给流程。"
Q2 = "当多个部门共享审批权时，个体责任被无限稀释。"
Q3 = "三位总监联签，出事后各自撇清。"


@pytest.fixture(autouse=True)
async def _dispose_worker_engine():
    yield
    await dispose_worker()


@pytest.fixture
async def workspace(client: AsyncClient):
    response = await client.post(f"{API}/workspaces", json={"name": f"creative-{uuid4()}"})
    assert response.status_code == 201, response.text
    created = response.json()
    yield created
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(text("delete from workspaces where id = :id"), {"id": created["id"]})
    await admin.dispose()


# --------------------------------------------------------------------------
# 纯函数：机检、门槛、合并
# --------------------------------------------------------------------------


def _atoms() -> list[AtomRef]:
    a, b = uuid4(), uuid4()
    return [
        AtomRef(asset_id=a, asset_version=1, quote=Q1, statement="签字是转嫁风险", kind="OPINION"),
        AtomRef(asset_id=a, asset_version=1, quote=Q2, statement="责任被稀释", kind="OPINION"),
        AtomRef(asset_id=b, asset_version=2, quote=Q3, statement="联签是集体免责", kind="CASE"),
    ]


def test_theme_needs_two_sources() -> None:
    """只有一个出处的 THEME 不是主题，只是那篇文章里的一句话。"""
    one_source = SignalDraft(signal_type="THEME", claim="审批权共享让责任消失", quotes=[Q1])
    two_sources = SignalDraft(
        signal_type="THEME", claim="审批权共享让责任消失", quotes=[Q1, Q3]
    )
    kept, stats = verify_signals(_atoms(), [one_source, two_sources])

    assert len(kept) == 1
    assert kept[0].signal_type == "THEME"
    assert len(kept[0].sources) == 2
    assert stats["too_few_sources"] == 1


def test_fabricated_quote_drops_whole_signal() -> None:
    """一条信号里混着真引文和编的句子，比全编更难发现，所以整条丢。"""
    draft = SignalDraft(
        signal_type="TENSION",
        claim="签字既是技术判断又是责任转嫁",
        quotes=[Q1, "这句话原文里根本不存在"],
    )
    kept, stats = verify_signals(_atoms(), [draft])

    assert kept == []
    assert stats["quote_miss"] == 1


def test_short_quote_cannot_be_anchored() -> None:
    """「AI」「效率」这类词到处都是，允许它们等于把机检关掉。"""
    draft = SignalDraft(signal_type="GAP", claim="这里有一个没有展开的断言", quotes=["签字"])
    kept, stats = verify_signals(_atoms(), [draft])

    assert kept == []
    assert stats["quote_miss"] == 1


def test_gap_needs_only_one_source() -> None:
    """缺口是「说过但没展开」，一处就够 —— 门槛按类型判，不是一刀切。"""
    draft = SignalDraft(signal_type="GAP", claim="责任稀释之后没有给出解法", quotes=[Q2])
    kept, _ = verify_signals(_atoms(), [draft])

    assert len(kept) == 1
    assert float(kept[0].confidence()) == pytest.approx(0.65)


def test_similar_claims_merge_evidences() -> None:
    """同一件事说两遍要合并出处，不是各存一条。"""
    third = uuid4()
    q4 = "流程给了每个人签名的地方，却没给任何人负责的理由。"
    atoms = _atoms() + [
        AtomRef(
            asset_id=third, asset_version=1, quote=q4, statement="签名不等于负责", kind="OPINION"
        )
    ]
    first = SignalDraft(
        signal_type="TENSION", claim="签字既是技术判断又是责任转嫁", quotes=[Q1, Q3]
    )
    # 只差一个句号：同一件事的两种写法
    second = SignalDraft(
        signal_type="TENSION", claim="签字既是技术判断又是责任转嫁。", quotes=[Q1, q4]
    )
    kept, stats = verify_signals(atoms, [first, second])

    assert len(kept) == 1
    assert stats["merged"] == 1
    assert len(kept[0].sources) == 3, "合并要把第二个出处也带进来"


def test_confidence_only_depends_on_sources() -> None:
    """同样的出处跑两次得到同一个置信度；模型自评没有这种性质。"""
    draft = SignalDraft(
        signal_type="TENSION", claim="签字既是技术判断又是责任转嫁", quotes=[Q1, Q3]
    )
    first, _ = verify_signals(_atoms(), [draft])
    second, _ = verify_signals(_atoms(), [draft])

    assert float(first[0].confidence()) == float(second[0].confidence()) == pytest.approx(0.75)


def test_invalid_type_and_short_claim_are_dropped() -> None:
    wrong_type = SignalDraft(signal_type="INSIGHT", claim="一个不存在的类型", quotes=[Q1, Q3])
    short_claim = SignalDraft(signal_type="TENSION", claim="矛盾", quotes=[Q1, Q3])
    kept, stats = verify_signals(_atoms(), [wrong_type, short_claim])

    assert kept == []
    assert stats["type_invalid"] == 1
    assert stats["claim_invalid"] == 1


def test_schema_synthesizes_a_valid_stub_payload() -> None:
    """stub 直接按 Pydantic 的 JSON Schema 合成响应，不再维护第二份 shape。"""
    schema = SignalBatch.model_json_schema()
    batch = SignalBatch.model_validate(synthesize(schema, schema.get("$defs") or {}))
    assert batch.signals


# --------------------------------------------------------------------------
# 接口：范围、冻结、状态机
# --------------------------------------------------------------------------


async def _create_content(
    client: AsyncClient, workspace_id: str, title: str, body: str
) -> dict:
    created = await client.post(
        f"{API}/workspaces/{workspace_id}/contents",
        json={"title": title, "body": body},
    )
    assert created.status_code == 201, created.text
    return created.json()


async def _new_session(
    client: AsyncClient, workspace_id: str, scope: dict, goal: str = "解释签字为什么失效"
) -> dict:
    response = await client.post(
        f"{API}/workspaces/{workspace_id}/creative/sessions",
        json={
            "goal": goal,
            "audience": "带团队的技术负责人",
            "format": "长文",
            "source_scope": scope,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def test_scope_preview_and_collection_gap(client: AsyncClient, workspace: dict) -> None:
    """ALL / ASSET 可用；空集合返回空范围，而不是报服务不可用。"""
    first = await _create_content(client, workspace["id"], "签字权的真空", BODY_A)
    second = await _create_content(client, workspace["id"], "背锅者的经济学", BODY_B)

    everything = await client.post(
        f"{API}/workspaces/{workspace['id']}/creative/scope/preview",
        json={"mode": "ALL", "ids": []},
    )
    assert everything.status_code == 200, everything.text
    assert everything.json()["count"] == 2

    picked = await client.post(
        f"{API}/workspaces/{workspace['id']}/creative/scope/preview",
        json={"mode": "ASSET", "ids": [second["id"], first["id"]]},
    )
    assert picked.json()["asset_ids"] == [second["id"], first["id"]], "要保持用户给的顺序"

    collection = await client.post(
        f"{API}/workspaces/{workspace['id']}/creative/scope/preview",
        json={"mode": "COLLECTION", "ids": [str(uuid4())]},
    )
    assert collection.status_code == 200
    assert collection.json()["count"] == 0


async def test_missing_asset_is_rejected(client: AsyncClient, workspace: dict) -> None:
    response = await client.post(
        f"{API}/workspaces/{workspace['id']}/creative/scope/preview",
        json={"mode": "ASSET", "ids": [str(uuid4())]},
    )
    assert response.status_code == 404
    assert response.json()["code"] == "CONTENT_NOT_FOUND"


async def test_scope_is_frozen_at_creation(client: AsyncClient, workspace: dict) -> None:
    """预览之后新建的文章不该偷偷进入这次会话。"""
    await _create_content(client, workspace["id"], "签字权的真空", BODY_A)
    created = await _new_session(client, workspace["id"], {"mode": "ALL", "ids": []})
    assert created["resolved_count"] == 1

    await _create_content(client, workspace["id"], "背锅者的经济学", BODY_B)

    detail = await client.get(
        f"{API}/workspaces/{workspace['id']}/creative/sessions/{created['id']}"
    )
    assert detail.status_code == 200, detail.text
    assert detail.json()["resolved_count"] == 1

    preview = await client.post(
        f"{API}/workspaces/{workspace['id']}/creative/scope/preview",
        json={"mode": "ALL", "ids": []},
    )
    assert preview.json()["count"] == 2, "新文章只影响下一次会话"


async def test_mine_state_machine(client: AsyncClient, workspace: dict) -> None:
    content = await _create_content(client, workspace["id"], "签字权的真空", BODY_A)
    created = await _new_session(
        client, workspace["id"], {"mode": "ASSET", "ids": [content["id"]]}
    )
    url = f"{API}/workspaces/{workspace['id']}/creative/sessions/{created['id']}"

    first = await client.post(f"{url}/mine")
    assert first.status_code == 202, first.text
    assert (await client.get(url)).json()["status"] == SessionStatus.MINING

    again = await client.post(f"{url}/mine")
    assert again.status_code == 409
    assert again.json()["code"] == "SESSION_MINING"

    # 模拟任务完成
    async with privileged_worker_session() as session:
        row = await session.get(CreativeSession, UUID(created["id"]))
        assert row is not None
        row.status = SessionStatus.SIGNALS_READY
        await session.commit()

    guarded = await client.post(f"{url}/mine")
    assert guarded.status_code == 409
    assert guarded.json()["code"] == "SESSION_ALREADY_MINED"

    forced = await client.post(f"{url}/mine?force=true")
    assert forced.status_code == 202, forced.text


# --------------------------------------------------------------------------
# worker：端到端
# --------------------------------------------------------------------------


async def _seed_atoms(
    workspace_id: str, content_id: str, version: int, quotes: list[tuple[str, str]]
) -> None:
    async with privileged_worker_session() as session:
        session.add_all(
            [
                KnowledgeItem(
                    workspace_id=UUID(workspace_id),
                    source_asset_id=UUID(content_id),
                    source_version_number=version,
                    kind="OPINION",
                    body=statement,
                    evidence_quote=quote,
                )
                for statement, quote in quotes
            ]
        )
        await session.commit()


async def _add_task(workspace_id: str, session_id: str) -> UUID:
    async with privileged_worker_session() as session:
        task = Task(
            workspace_id=UUID(workspace_id),
            task_type="mine_signals",
            input={"session_id": session_id},
        )
        session.add(task)
        await session.commit()
        return task.id


async def _context(task_id: UUID) -> TaskContext:
    async with privileged_worker_session() as session:
        task = await session.get(Task, task_id)
        assert task is not None
        return TaskContext.from_task(task)


def _patch_model(monkeypatch: pytest.MonkeyPatch, drafts: list[SignalDraft]) -> None:
    def responder(_request: Any) -> SignalBatch:
        return SignalBatch(signals=drafts)

    patch_graph_model(monkeypatch, responder)


async def _set_status(session_id: str, status: str) -> None:
    async with privileged_worker_session() as session:
        row = await session.get(CreativeSession, UUID(session_id))
        assert row is not None
        row.status = status
        await session.commit()


async def _signals(session_id: str) -> list[CreativeSignal]:
    async with privileged_worker_session() as session:
        return list(
            (
                await session.execute(
                    select(CreativeSignal).where(CreativeSignal.session_id == UUID(session_id))
                )
            )
            .scalars()
            .all()
        )


async def test_mine_writes_signals_with_traceable_evidences(
    client: AsyncClient, workspace: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = await _create_content(client, workspace["id"], "签字权的真空", BODY_A)
    second = await _create_content(client, workspace["id"], "背锅者的经济学", BODY_B)
    await _seed_atoms(workspace["id"], first["id"], 1, [("签字是转嫁风险", Q1), ("责任被稀释", Q2)])
    await _seed_atoms(workspace["id"], second["id"], 1, [("联签是集体免责", Q3)])

    created = await _new_session(
        client, workspace["id"], {"mode": "ASSET", "ids": [first["id"], second["id"]]}
    )
    await _set_status(created["id"], SessionStatus.MINING)

    _patch_model(
        monkeypatch,
        [
            SignalDraft(
                signal_type="TENSION",
                claim="签字既被说成技术判断，又被说成责任转嫁",
                quotes=[Q1, Q3],
            ),
            SignalDraft(
                signal_type="GAP",
                claim="责任被稀释之后没有给出任何解法",
                quotes=["这段原文并不存在"],
            ),
        ],
    )

    task_id = await _add_task(workspace["id"], created["id"])
    result = await handle_mine_signals(await _context(task_id))

    assert result["count"] == 1
    assert result["quote_miss"] == 1
    stored = await _signals(created["id"])
    assert len(stored) == 1
    assert stored[0].signal_type == "TENSION"
    assert {item["asset_id"] for item in stored[0].evidences} == {first["id"], second["id"]}
    assert all(item["asset_version"] == 1 for item in stored[0].evidences)

    detail = await client.get(
        f"{API}/workspaces/{workspace['id']}/creative/sessions/{created['id']}"
    )
    assert detail.json()["status"] == SessionStatus.SIGNALS_READY
    assert detail.json()["signal_counts"] == {"TENSION": 1}

    listed = await client.get(
        f"{API}/workspaces/{workspace['id']}/creative/sessions/{created['id']}/signals"
    )
    assert listed.status_code == 200, listed.text
    assert listed.json()[0]["evidences"][0]["title"] in {"签字权的真空", "背锅者的经济学"}


async def test_remine_replaces_instead_of_appending(
    client: AsyncClient, workspace: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = await _create_content(client, workspace["id"], "签字权的真空", BODY_A)
    second = await _create_content(client, workspace["id"], "背锅者的经济学", BODY_B)
    await _seed_atoms(workspace["id"], first["id"], 1, [("签字是转嫁风险", Q1)])
    await _seed_atoms(workspace["id"], second["id"], 1, [("联签是集体免责", Q3)])

    created = await _new_session(
        client, workspace["id"], {"mode": "ASSET", "ids": [first["id"], second["id"]]}
    )
    await _set_status(created["id"], SessionStatus.MINING)

    _patch_model(
        monkeypatch,
        [SignalDraft(signal_type="TENSION", claim="签字是技术判断也是责任转嫁", quotes=[Q1, Q3])],
    )
    await handle_mine_signals(await _context(await _add_task(workspace["id"], created["id"])))
    assert len(await _signals(created["id"])) == 1

    _patch_model(
        monkeypatch,
        [SignalDraft(signal_type="POSITION", claim="联签让责任在部门之间消失", quotes=[Q1, Q3])],
    )
    await handle_mine_signals(await _context(await _add_task(workspace["id"], created["id"])))

    stored = await _signals(created["id"])
    assert len(stored) == 1, "重挖要整体替换，不是叠加"
    assert stored[0].signal_type == "POSITION"


async def test_mine_without_atoms_returns_to_draft(
    client: AsyncClient, workspace: dict
) -> None:
    """没有原子不是失败：退回 DRAFT 并说清「先提取」，比空信号列表有用。"""
    content = await _create_content(client, workspace["id"], "签字权的真空", BODY_A)
    created = await _new_session(
        client, workspace["id"], {"mode": "ASSET", "ids": [content["id"]]}
    )
    await _set_status(created["id"], SessionStatus.MINING)

    task_id = await _add_task(workspace["id"], created["id"])
    with pytest.raises(Exception) as excinfo:
        await handle_mine_signals(await _context(task_id))
    assert "原子" in str(excinfo.value)

    async with privileged_worker_session() as session:
        row = await session.get(CreativeSession, UUID(created["id"]))
        assert row is not None and row.status == SessionStatus.DRAFT


async def test_session_is_isolated_per_workspace(client: AsyncClient, workspace: dict) -> None:
    content = await _create_content(client, workspace["id"], "签字权的真空", BODY_A)
    created = await _new_session(
        client, workspace["id"], {"mode": "ASSET", "ids": [content["id"]]}
    )

    other = await client.post(f"{API}/workspaces", json={"name": f"other-{uuid4()}"})
    other_id = other.json()["id"]
    try:
        response = await client.get(
            f"{API}/workspaces/{other_id}/creative/sessions/{created['id']}"
        )
        assert response.status_code == 404
    finally:
        admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
        async with admin.begin() as conn:
            await conn.execute(text("delete from workspaces where id = :id"), {"id": other_id})
        await admin.dispose()
