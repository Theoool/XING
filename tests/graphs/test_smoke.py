"""图级测试：``SMOKE_GRAPH`` 走完整的 ``invoke_graph``（规范 §15 / A4 / A5）。

一张单节点图跑完后必须同时成立五件事，缺一件平台就没接通：

1. ``agent_runs`` 有一行且 SUCCEEDED，``output`` 是结构化结果
2. 每次模型调用都在 ``llm_calls`` 里有一行，带 output_mode / prompt / schema 四列
3. 触发器把 token 与成本累加回 ``agent_runs.total_*``
4. ``step_count`` 与调用次数一致（一次调用 = 一个决策步）
5. 图执行结束后租户 contextvar 被 reset（不能泄漏到下一个请求）
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import select

from xing.core.config import settings
from xing.db.worker import WorkerSession
from xing.graphs.runtime import invoke_graph, use_langgraph
from xing.graphs.smoke import SMOKE_GRAPH, SmokeAnswer
from xing.graphs.state import current_context
from xing.models.runtime import AgentRun, LlmCall


async def _run(run_id) -> AgentRun:
    async with WorkerSession() as session:
        return (await session.execute(select(AgentRun).where(AgentRun.id == run_id))).scalar_one()


async def _calls(run_id) -> list[LlmCall]:
    async with WorkerSession() as session:
        rows = await session.execute(
            select(LlmCall).where(LlmCall.run_id == run_id).order_by(LlmCall.call_seq)
        )
        return list(rows.scalars().all())


async def test_smoke_graph_writes_run_and_ledger_row(tenant) -> None:
    ws, user = tenant
    out = await invoke_graph(
        SMOKE_GRAPH,
        agent_name="smoke",
        workspace_id=ws,
        user_id=user,
        input={"question": "平台冒烟：回答一句话"},
        goal="图级测试",
    )

    # 1. 输出是结构化结果的 JSON 形态
    answer = out["answer"]
    assert isinstance(answer, dict)
    assert set(answer) == {"answer", "confidence"}
    SmokeAnswer.model_validate(answer)

    # 5. contextvar 已复位
    with pytest.raises(RuntimeError):
        current_context()

    runs = await _runs_for(ws)
    assert len(runs) == 1
    run = runs[0]
    assert run.status == "SUCCEEDED"
    assert run.goal == "图级测试"
    assert run.step_count == 1
    assert run.total_tokens > 0, "触发器应把 token 累加回 agent_runs.total_tokens"
    assert run.total_cost > Decimal(0), "触发器应把成本累加回 agent_runs.total_cost"
    assert run.reserved_cost == Decimal(0), "收尾必须释放预留"
    assert run.output is not None and "answer" in run.output

    # 2 / 4. 一次调用一行账，标签齐全
    calls = await _calls(run.id)
    assert len(calls) == 1
    call = calls[0]
    assert call.status == "SUCCEEDED"
    assert call.purpose == "self_check"
    assert call.step_no == 1
    assert call.call_seq == 1
    assert call.model_name == "stub-1"
    assert call.billing_mode == "PLATFORM"
    assert call.connection_id is None
    assert call.input_tokens > 0 and call.output_tokens > 0
    assert call.cost > Decimal(0)
    assert call.output_mode == "json_schema"
    assert call.prompt_id == "xing/smoke"
    assert call.prompt_version == "v1"
    assert call.schema_id == "SmokeAnswer"
    assert call.schema_hash, "schema 指纹必须有值"
    assert call.request and call.request["meta"]["purpose"] == "self_check"
    assert call.response and call.response["text"]


async def _runs_for(workspace_id) -> list[AgentRun]:
    async with WorkerSession() as session:
        rows = await session.execute(select(AgentRun).where(AgentRun.workspace_id == workspace_id))
        return list(rows.scalars().all())


def test_backend_switch_defaults_to_legacy(monkeypatch) -> None:
    monkeypatch.setitem(settings.agent_backend, "check_opinion", "langgraph")
    assert use_langgraph("check_opinion") is True
    assert use_langgraph("score_topics") is False, "没切流的 task_type 必须留在 legacy"
    monkeypatch.setitem(settings.agent_backend, "score_topics", "typo")
    assert use_langgraph("score_topics") is False, "写错的开关值落回 legacy"
