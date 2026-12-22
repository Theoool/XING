"""managing_editor 单节点图：decide 给 state + runtime 回 partial update（不需要 DB）。"""

from __future__ import annotations

from tests.graphs._b_helpers import fake_runtime, stub_context
from xing.graphs.managing_editor import GRAPH, decide
from xing.schemas.editorial import EditorChoice


async def test_decide_returns_partial_update() -> None:
    update = await decide({"prompt": "阶段：draft\n允许的动作：revise、ask_human"}, fake_runtime())
    assert set(update) == {"choice"}
    assert EditorChoice.model_validate(update["choice"]) is not None


async def test_managing_editor_graph_runs() -> None:
    out = await GRAPH.ainvoke({"prompt": "阶段：draft"}, context=stub_context())
    assert EditorChoice.model_validate(out["choice"]) is not None
