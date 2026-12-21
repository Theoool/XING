from __future__ import annotations

from types import SimpleNamespace

from xing.media.style_presets import (
    DEFAULT_STYLE_KEY,
    normalize_style_key,
    style_prompt,
    with_style_prompt,
)
from xing.worker import graph_illustrator_support as illustrator


def test_style_key_normalizes_and_changes_prompts() -> None:
    assert normalize_style_key("") == DEFAULT_STYLE_KEY
    assert normalize_style_key("unknown-key") == DEFAULT_STYLE_KEY
    assert normalize_style_key("ILLUSTRATION") == "illustration"
    assert "手绘插画" in style_prompt("illustration")
    prompt = with_style_prompt("documentary", "一碗热汤放在木桌上")
    assert "纪实摄影" in prompt
    assert prompt.endswith("一碗热汤放在木桌上")


def test_plan_and_decision_prompts_carry_style_key() -> None:
    content = SimpleNamespace(title="吃薄荷")
    version = SimpleNamespace(version_number=2)
    plan = illustrator._plan_prompt(content, version, [], 3, "illustration")  # noqa: SLF001
    assert "手绘插画" in plan
    assert "visual_brief 必须服从" in plan

    slot = SimpleNamespace(
        role="COVER",
        aspect_ratio="3:4",
        purpose="封面",
        style_key="minimal_graphic",
        search_brief="一张极简图",
        visual_brief="留白与几何构成",
    )
    decision = illustrator._decision_prompt(content, slot, version, [], [])  # noqa: SLF001
    assert "极简编辑图形" in decision
    assert "留白与几何构成" in decision
