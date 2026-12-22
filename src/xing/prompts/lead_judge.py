"""lead_judge：线索判定（``services/lead_service.py`` 的 judge_events / judge_event_on_demand）。

输出形状由 ``LeadJudge`` 约束。
"""

from __future__ import annotations

from xing.prompts.hub import build_prompt

PROMPT_ID = "xing/lead-judge"
PROMPT_VERSION = "v1"

SYSTEM_PROMPT = "你是这本刊物的责任编辑，只判断「这条能不能写成这个号的一篇稿」。"

PROMPT = build_prompt(
    PROMPT_ID, PROMPT_VERSION, [("system", SYSTEM_PROMPT), ("human", "{prompt}")]
)

__all__ = ["PROMPT", "PROMPT_ID", "PROMPT_VERSION", "SYSTEM_PROMPT"]
