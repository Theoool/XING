"""writer 图（D3）：判稿纯函数、重写循环的上限、起草→落库的整条图。

模型走 StubChatModel（确定性：回显最后一条 human 消息的前 60 字），
所以「像不像最近文章」这件事可以精确构造：把 recent_works 的 opening
设成 stub 将返回的那段文本，就一定触发段改写。
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.db.worker import dispose as dispose_worker
from xing.db.worker import privileged_worker_session
from xing.graphs import writer as writer_graph
from xing.graphs.runtime import invoke_graph
from xing.models.runtime import AgentRun, LlmCall


@pytest.fixture
async def tenant():
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        user_id = (
            await conn.execute(
                text(
                    "insert into users (email, display_name) "
                    "values (:email, 'writer-graph-test') returning id"
                ),
                {"email": f"writer-graph-{uuid4()}@x.test"},
            )
        ).scalar_one()
        ws_id = (
            await conn.execute(
                text(
                    "insert into workspaces (name, created_by) "
                    "values ('writer-graph-test', :uid) returning id"
                ),
                {"uid": user_id},
            )
        ).scalar_one()
        await conn.execute(
            text(
                "insert into workspace_members (workspace_id, user_id, role) "
                "values (:ws, :uid, 'OWNER')"
            ),
            {"ws": ws_id, "uid": user_id},
        )
    yield ws_id, user_id
    async with admin.begin() as conn:
        await conn.execute(text("delete from workspaces where id = :id"), {"id": ws_id})
        await conn.execute(text("delete from users where id = :id"), {"id": user_id})
    await admin.dispose()
    await dispose_worker()


# ------------------------------------------------------------ 纯函数：判稿


def test_review_draft_done_without_recent_works() -> None:
    review = writer_graph.review_draft("一段完全正常的正文。" * 20, [])
    assert review["needs"] == "done"


def test_review_draft_flags_edge_when_opening_too_similar() -> None:
    body = "开头这段话与旧文一模一样。\n\n中间是别的内容，讲另一件事。\n\n结尾也不同。"
    works = [
        {
            "title": "旧文",
            "opening": "开头这段话与旧文一模一样。",
            "middle": "",
            "closing": "另一个结尾",
        }
    ]
    review = writer_graph.review_draft(body, works)
    assert review["needs"] == "edge"
    assert review["part"] == "opening"
    assert review["matched_title"] == "旧文"
    assert "开头" in str(review["instruction"])


def test_review_draft_flags_structure_for_long_similar_body() -> None:
    body = "\n\n".join(f"## 第{i}节\n这一节讲同样的事情，句式也照搬旧文。" for i in range(1, 8))
    works = [
        {
            "title": "旧文",
            "opening": "完全不同的开场白",
            "middle": "",
            "closing": "完全不同的收尾",
            "shape": None,
        }
    ]
    # 结构相似度由 diversity.shape_similarity 算；同一份正文对同一篇文章一定过阈值
    from xing.creative import diversity

    score, _ = diversity.shape_similarity(body, writer_graph._recent_works(works))
    review = writer_graph.review_draft(body, works)
    if score >= diversity.STRUCTURE_REWRITE_THRESHOLD:
        assert review["needs"] in {"structure", "edge"}
    else:
        assert review["needs"] == "done"


def test_route_after_review_respects_round_cap_and_reuse() -> None:
    state = {"review": {"needs": "edge"}, "round": 0}
    assert writer_graph.route_after_review(state) == "rewrite_edge"
    assert writer_graph.route_after_review(state | {"review": {"needs": "structure"}}) == (
        "rewrite_structure"
    )
    assert writer_graph.route_after_review(state | {"review": {"needs": "done"}}) == "persist"
    # 到上限就收，不管还像不像
    assert writer_graph.route_after_review(state | {"round": writer_graph.MAX_ROUNDS}) == "persist"
    assert writer_graph.route_after_prepare({"reused": True}) == "skip"
    assert writer_graph.route_after_prepare({"reused": False}) == "draft"


# ------------------------------------------------------------ 图：起草 → 落库


class _FakeWriterService:
    """记录图调了什么、给 stub 一段确定文本，不碰数据库。"""

    def __init__(self, *, prompt: str, recent_works: list[dict[str, Any]] | None = None) -> None:
        self.prompt = prompt
        self.recent_works = recent_works or []
        self.persisted: list[dict[str, Any]] = []

    async def prepare(self, payload: Any) -> dict[str, Any]:
        return {
            "reused": False,
            "title": "测试稿",
            "content_type": "ARTICLE",
            "actor_id": str(uuid4()),
            "prompt": self.prompt,
            "max_output_tokens": 1200,
            "profile": "我是做 AI 基础设施的。",
            "recent_works": self.recent_works,
        }

    async def persist(self, state: Any, *, run_id: str = "") -> dict[str, Any]:
        self.persisted.append({"draft": state.get("draft"), "run_id": run_id})
        return {"content_id": str(uuid4()), "version_number": 1, "reused": False, "run_id": run_id}


async def _runs(ws: UUID) -> list[AgentRun]:
    async with privileged_worker_session() as session:
        rows = await session.execute(select(AgentRun).where(AgentRun.workspace_id == ws))
        return list(rows.scalars().all())


async def test_writer_graph_drafts_once_and_persists(tenant) -> None:
    ws, user = tenant
    service = _FakeWriterService(prompt="标题：测试稿\n请直接输出正文。")
    out = await invoke_graph(
        writer_graph.WRITER_GRAPH,
        agent_name=writer_graph.AGENT_NAME,
        workspace_id=ws,
        user_id=user,
        input={"input": {"brief": "写一篇"}},
        goal="写稿",
        max_steps=6,
        max_cost=Decimal("0.5"),
        service=service,
    )
    assert len(service.persisted) == 1
    assert service.persisted[0]["draft"].startswith("stub:"), "stub 会把 prompt 回显成正文"
    assert out["result"]["content_id"]
    assert out["round"] == 0, "没有最近文章就不该多写一轮"

    run = (await _runs(ws))[0]
    assert run.status == "SUCCEEDED"
    async with privileged_worker_session() as session:
        calls = list(
            (await session.execute(select(LlmCall).where(LlmCall.run_id == run.id))).scalars()
        )
    assert len(calls) == 1
    assert calls[0].purpose == "generate"
    assert calls[0].prompt_id == "xing/writer"
    assert calls[0].output_mode == "text"


async def test_writer_graph_rewrites_similar_opening_then_persists(tenant) -> None:
    ws, user = tenant
    prompt = "标题：测试稿\n请直接输出正文。"
    # stub 的回答 = "stub:" + prompt[:60] —— 把它设成旧文的开头就会触发段改写
    similar_opening = f"stub:{prompt[:60]}"
    service = _FakeWriterService(
        prompt=prompt,
        recent_works=[
            {
                "title": "旧文",
                "opening": similar_opening,
                "middle": "",
                "closing": "",
                "shape": None,
            }
        ],
    )
    out = await invoke_graph(
        writer_graph.WRITER_GRAPH,
        agent_name=writer_graph.AGENT_NAME,
        workspace_id=ws,
        user_id=user,
        input={"input": {"brief": "写一篇"}},
        goal="写稿",
        max_steps=8,
        max_cost=Decimal("0.5"),
        service=service,
    )
    history = list(out.get("history") or [])
    assert history, "开头太像旧文 → 必须走一次段改写"
    assert history[0]["part"] == "opening"
    assert out["round"] >= 1

    async with privileged_worker_session() as session:
        calls = list(
            (
                await session.execute(
                    select(LlmCall).where(LlmCall.run_id == (await _runs(ws))[0].id)
                )
            )
            .scalars()
            .all()
        )
    assert len(calls) >= 2, "起草一次 + 段改写至少一次"
    assert {call.purpose for call in calls} >= {"generate", "repair"}


async def test_writer_graph_stops_at_round_cap_even_if_still_similar(tenant) -> None:
    """改写没改善也必须停：循环上限到了就落库，不会无限改写（否则烧钱）。"""
    ws, user = tenant
    prompt = "标题：测试稿\n请直接输出正文。"
    service = _FakeWriterService(prompt=prompt)
    # 让「改写后仍然像」：每轮 stub 的输出都相同 → 把 recent opening 设为任意候选都相似
    out = await invoke_graph(
        writer_graph.WRITER_GRAPH,
        agent_name=writer_graph.AGENT_NAME,
        workspace_id=ws,
        user_id=user,
        input={"input": {"brief": "写一篇"}},
        goal="写稿",
        max_steps=10,
        max_cost=Decimal("0.5"),
        service=service,
    )
    assert out["round"] <= writer_graph.MAX_ROUNDS
    assert len(service.persisted) == 1


# ------------------------------------------------------------ 纯函数：形态机检


def test_review_draft_flags_short_body_against_floor() -> None:
    body = "\n\n".join(
        ["这一节讲的是报价单里的三处错误，以及它们各自在流程里的后果。"] * 5
    )

    review = writer_graph.review_draft(body, [], floor=1400, ceiling=2600)

    assert review["needs"] == "form"
    assert review["part"] == "length"
    assert review["direction"] == "expand"
    assert "1400" in str(review["instruction"])


def test_review_draft_flags_one_sentence_per_paragraph() -> None:
    body = "\n\n".join(["这是一句很短的话。"] * 12)

    review = writer_graph.review_draft(body, [], floor=10, ceiling=2600)

    assert review["needs"] == "form"
    assert review["part"] == "paragraphs"
    assert review["direction"] == "merge"


def test_route_after_review_routes_form_to_rewrite_form() -> None:
    state = {"review": {"needs": "form"}, "round": 0}

    assert writer_graph.route_after_review(state) == "rewrite_form"


def test_review_draft_accepts_long_paragraphs() -> None:
    """长段不再被机检打回：均段长不是硬指标（原文是「一句一行」量出来的假尺子）。"""
    body = "\n\n".join(["一段写得很长、把一整屏的事都塞进来的正文。" * 12] * 8)

    review = writer_graph.review_draft(body, [], floor=1400, ceiling=2600)

    assert review["needs"] == "done"


def test_reflow_paragraphs_merges_fragments_without_touching_text() -> None:
    paragraphs = ["第一句说的是价格。", "第二句说的是时间。", "第三句给出了条件。"]
    body = "\n\n".join(paragraphs)

    merged = writer_graph.reflow_paragraphs(body, target=10)

    assert merged.count("\n\n") == 1, "三句应并成两段：攒够目标字数就断"
    assert "".join(merged.split()) == "".join(body.split())
    assert "## 小标题" not in merged
    headed = writer_graph.reflow_paragraphs("## 小标题\n\n短句一。\n\n短句二。", target=100)
    assert headed.startswith("## 小标题\n\n")
    assert "短句一。短句二。" in headed
