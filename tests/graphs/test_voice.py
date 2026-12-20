from __future__ import annotations

from tests.graphs._b_helpers import fake_runtime, stub_context
from xing.graphs.voice import GRAPH, VoiceRules, induce_voice_rules

STATE = {"fingerprint": "指标", "events": "修改"}


async def test_induce_voice_rules_node() -> None:
    out = await induce_voice_rules(STATE, fake_runtime())
    assert isinstance(out["rules"], VoiceRules)


async def test_voice_graph() -> None:
    out = await GRAPH.ainvoke(STATE, context=stub_context())
    assert VoiceRules.model_validate(out["rules"])
