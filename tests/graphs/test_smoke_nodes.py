"""节点级测试（规范 §15）：``answer_question`` 给 state + runtime，回 partial update。

节点不碰数据库、不发 HTTP，所以这里不需要任何夹具 —— 一张 ``GraphContext``
加一个 ``Runtime`` 就够了。这正是「节点是纯函数」这条要求的价值。
"""

from __future__ import annotations

from uuid import uuid4

from langgraph.runtime import Runtime

from xing.graphs.smoke import SmokeAnswer, answer_question
from xing.graphs.state import GraphContext
from xing.llm.factory import platform_spec


def _runtime() -> Runtime[GraphContext]:
    ctx = GraphContext(
        workspace_id=uuid4(),
        run_id=uuid4(),
        agent_name="smoke",
        model_spec=platform_spec(),
    )
    return Runtime(context=ctx)


async def test_answer_question_returns_partial_update() -> None:
    update = await answer_question({"question": "XING 是什么？"}, _runtime())

    assert set(update) == {"answer"}, "节点只能返回 partial update，不能整份 state"
    answer = update["answer"]
    assert isinstance(answer, SmokeAnswer)
    assert answer.answer
    assert 0.0 <= answer.confidence <= 1.0


async def test_answer_question_tolerates_missing_question() -> None:
    update = await answer_question({}, _runtime())
    assert isinstance(update["answer"], SmokeAnswer)
