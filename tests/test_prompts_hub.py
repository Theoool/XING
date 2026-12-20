"""Prompt Hub 的本地契约（规范 §6 / B2）。

三件事：

1. ``VersionedPrompt`` 真的**是** ``ChatPromptTemplate``，且带 ``prompt_id`` /
   ``version`` —— 账本列靠这两个字段回答「这条输出是哪版提示词产生的」。
2. 测试环境永远走本地快照：``hub_enabled()`` 为 False 时 ``load_from_hub``
   不发任何网络请求。
3. 提示词只写语义：模型输出的形状归 Pydantic 契约管，提示词里不再出现
   「只输出 JSON」这类字段清单（规范 §6.1）。
"""

from __future__ import annotations

import re

from langchain_core.prompts import ChatPromptTemplate

from xing.prompts import opinion, smoke
from xing.prompts.hub import (
    PROD_TAG,
    VersionedPrompt,
    build_prompt,
    hub_enabled,
    load_from_hub,
    resolve_prompt,
)


def test_build_prompt_is_a_chat_template_with_identity() -> None:
    prompt = build_prompt("xing/demo", "v7", [("system", "你是助手"), ("human", "问：{q}")])
    assert isinstance(prompt, ChatPromptTemplate)
    assert prompt.prompt_id == "xing/demo"
    assert prompt.version == "v7"
    messages = prompt.format_messages(q="你好")
    assert [item.type for item in messages] == ["system", "human"]
    assert messages[1].content == "问：你好"


def test_hub_is_disabled_in_tests_and_falls_back_locally() -> None:
    assert hub_enabled() is False
    assert load_from_hub("xing/smoke", "v1") is None
    assert resolve_prompt(smoke.PROMPT) is smoke.PROMPT


def test_prompt_modules_follow_the_naming_and_version_convention() -> None:
    for module in (smoke, opinion):
        assert module.PROMPT_ID.startswith("xing/")
        assert re.fullmatch(r"v\d+", module.PROMPT_VERSION), module.PROMPT_VERSION
        assert isinstance(module.PROMPT, VersionedPrompt)
        assert module.PROMPT.prompt_id == module.PROMPT_ID
        assert module.PROMPT.version == module.PROMPT_VERSION
    assert PROD_TAG == "prod"


def test_opinion_prompt_keeps_semantics_but_not_the_json_shape() -> None:
    rendered = "\n".join(
        str(item.content) for item in opinion.PROMPT.format_messages(stances="S", candidates="C")
    )
    # 语义逐字保留：三条判据都在
    for needle in ("GROUNDED", "WEAK", "UNGROUNDED", "不要判断事实真假"):
        assert needle in rendered
    # 形状归 Pydantic 契约：提示词里不再有 JSON 字段清单
    assert "只输出 JSON" not in rendered
    assert '"verdicts"' not in rendered
