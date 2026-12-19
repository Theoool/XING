from __future__ import annotations

from xing.prompts.recipes import render_prompt
from xing.viral.handler import _attach_creator_context


def test_viral_angle_prompt_reads_strategy_and_voice() -> None:
    prompt = render_prompt("viral.angle", version=2)
    assert "INPUT.strategy" in prompt
    assert "INPUT.voice" in prompt
    assert "账号契合度" in prompt
    assert "与战略冲突的玩法不得给高分" in prompt


def test_viral_draft_prompt_has_creator_priority_and_voice() -> None:
    prompt = render_prompt("viral.draft", version=2)
    assert "事实纪律 > 账号定位与读者价值 > 作者声音" in prompt
    assert "INPUT.strategy" in prompt
    assert "INPUT.voice" in prompt
    assert "不强行升华" in prompt
    assert "INPUT.instruction" in prompt


def test_attach_creator_context_only_adds_non_empty_fields() -> None:
    payload: dict[str, object] = {"platform": "wechat"}
    assert _attach_creator_context(payload, "定位：写日常", "") is payload
    assert payload["strategy"] == "定位：写日常"
    assert "voice" not in payload

    payload2: dict[str, object] = {}
    _attach_creator_context(payload2, "", "【硬约束】不喊口号")
    assert "strategy" not in payload2
    assert payload2["voice"] == "【硬约束】不喊口号"
