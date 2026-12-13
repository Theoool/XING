"""选题与战略的交接板：三处提示词必须看到同一份事实。"""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

from xing.creative import ideas, signals
from xing.creative.handoff import (
    Handoff,
    TitleRule,
    render_strategy,
    render_topic,
    title_rule_of,
)
from xing.services import creative_service

STRATEGY = {
    "account": {"name": "云中旧时", "genre": "个人随笔"},
    "positioning": "一个中年人的槽边观察：不给答案，只给经验。",
    "audience": {
        "primary": "30-45 岁城市读者",
        "state": "已经听过所有道理，最反感被教育",
        "allergy": ["正能量", "认知升级"],
    },
    "voice": {
        "do": ["用一个具体的小事开头", "第一人称"],
        "dont": ["不喊口号", "不列 1/2/3 建议"],
        "ending": "落回一个动作，不总结",
        "syntax": "短句为主",
    },
    "rhythm": {
        "structure": "一个具体场景 → 一次跑题 → 一个不讨好的判断 → 落回场景",
        "length": "1000-2000 字，目标 1500",
    },
    "titles": {"max_chars": 12, "forbid": ["感叹号", "问号", "干货"]},
}


def _handoff(**overrides) -> Handoff:
    base = dict(
        topic_id=uuid4(),
        title="那扇没关严的门",
        thesis="不敢关门的本质不是善良，而是自我吞噬。",
        angle="从「不敢关门」这一具体行为切入。",
        why_now="",
        audience="30-45 岁城市读者",
        outline=("揭示讨好行为的底层逻辑", "拆解「边界感=冷漠」的误区", "说明过度付出的代价"),
        counterpoints=("边界感会不会变成冷漠",),
        strategy_text=render_strategy(STRATEGY),
        title_rule=title_rule_of(STRATEGY),
    )
    base.update(overrides)
    return Handoff(**base)


def test_render_strategy_carries_voice_rules():
    text = render_strategy(STRATEGY)
    assert "云中旧时" in text
    assert "不列 1/2/3 建议" in text
    assert "结构库" not in text
    assert "【本篇结构】" not in text
    assert "结构：一个具体场景 → 一次跑题" not in text
    assert "开头必须具体，但形式要轮换" in text
    assert "不超过 12 字" in text


def test_render_strategy_supports_compact_shape():
    compact = {
        "strategy_config_for_system": {
            "tone": "克制、短句",
            "voice_do": ["用小事开头"],
            "voice_dont": ["不喊口号"],
            "length": "1200-2000 字，标题不超过 12 字",
            "positioning": "槽边观察",
            "target_audience": "城市读者",
        }
    }
    text = render_strategy(compact)
    assert "克制、短句" in text and "不喊口号" in text
    assert title_rule_of(compact).max_chars == 12


def test_title_rule_rejects_long_and_banned():
    rule = title_rule_of(STRATEGY)
    assert rule.max_chars == 12
    assert rule.accepts("那扇没关严的门")
    assert not rule.accepts("当 AI 能完美模拟顺从，讨好者的困境会变成什么？")
    assert not rule.accepts("这十条干货必看")
    assert not rule.accepts("")


def test_render_topic_keeps_the_judgement():
    text = render_topic(_handoff())
    assert "核心判断" in text and "自我吞噬" in text
    assert "必须回应的反例" in text
    assert "拆解「边界感=冷漠」的误区" in text


def test_signal_prompt_carries_topic_and_strategy():
    prompt, _ = signals._build_prompt(  # noqa: SLF001
        {"goal": "写一篇", "audience": "读者", "format": "长文", "constraints": {}},
        [],
        {},
        carry=_handoff(),
    )
    assert "不要换题" in prompt
    assert "自我吞噬" in prompt
    assert "不喊口号" in prompt


def test_idea_prompt_adds_title_rules():
    prompt = ideas._build_prompt(  # noqa: SLF001
        {"goal": "写一篇", "audience": "读者", "format": "长文", "constraints": {}},
        [],
        {},
        [],
        carry=_handoff(),
    )
    assert "选题已经定了" in prompt
    assert "标题不超过 12 字" in prompt
    assert "title_options" in prompt


def test_outline_follows_account_structure():
    idea = SimpleNamespace(
        title="那扇没关严的门",
        one_liner="从一次不敢关门说起。",
        thesis="不敢关门是自我吞噬。",
        angle="从具体行为切入。",
        why_now="",
        differentiation="不给建议。",
        risk="可能显得说教。",
        first_step="先写那个画面。",
        hook="",
    )
    sections = creative_service._outline_from(  # noqa: SLF001
        idea,
        structure=["一个具体场景", "一次跑题", "一个判断", "落回场景"],
        topic_brief={},
        refs=[1, 2],
    )
    headings = [item.heading for item in sections]
    assert len(headings) == 4
    assert headings[0] == "从一次不敢关门说起"
    assert all(item not in {"一个具体场景", "一次跑题", "落回场景"} for item in headings)
    assert all(item not in {"为什么现在写", "核心判断", "怎么用"} for item in headings)
    assert "按「一个具体场景」这个叙事节拍推进" in sections[0].purpose


def test_title_options_respect_strategy_rule():
    idea = SimpleNamespace(
        title="当 AI 能完美模拟顺从，讨好者的困境会变成什么？",
        one_liner="从一次不敢关门说起。",
        thesis="不敢关门是自我吞噬。",
        angle="从具体行为切入。",
        basis={"title_options": ["吃薄荷", "这十条干货必看", "下雪天"]},
    )
    options = creative_service._title_options(  # noqa: SLF001
        idea,
        topic_title="那扇没关严的门",
        rule=TitleRule(max_chars=12, forbid=("？", "！", "干货")),
    )
    assert options[0] == "吃薄荷"
    assert all(
        TitleRule(max_chars=12, forbid=("？", "！", "干货")).accepts(item) for item in options
    )
    assert "这十条干货必看" not in options
