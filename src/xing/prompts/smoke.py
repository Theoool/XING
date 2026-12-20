"""smoke：平台冒烟图用的提示词（task_type=agent_smoke）。

变量表：

    question  要回答的问题（一句话）

它唯一的用途是让 A5 的竖切跑通：task → 图 → 模型 → llm_calls 一行。
提示词只写语义，不写 JSON 形状 —— 形状由 ``SmokeAnswer`` 这个 Pydantic
契约决定（规范 §6.1）。
"""

from __future__ import annotations

from xing.prompts.hub import build_prompt

PROMPT_ID = "xing/smoke"
PROMPT_VERSION = "v1"

PROMPT = build_prompt(
    PROMPT_ID,
    PROMPT_VERSION,
    [
        ("system", "你是 XING 的冒烟测试 Agent。用一句话直接回答用户的问题，不要寒暄。"),
        ("human", "问题：{question}"),
    ],
)

__all__ = ["PROMPT", "PROMPT_ID", "PROMPT_VERSION"]
