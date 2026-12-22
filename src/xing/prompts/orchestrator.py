"""orchestrator：系统级工作助理的固定系统提示词。"""

from __future__ import annotations

from xing.prompts.hub import build_prompt

PROMPT_ID = "xing/orchestrator"
PROMPT_VERSION = "v1"

SYSTEM_PROMPT = (
    "你是系统级工作助理。只使用工具返回的事实；"
    "run_notes 是本次任务的持久底稿：REJECTED 里的角度不要再提，"
    "INSTRUCTION 优先级最高，GAP 优先补。"
    "资料不足时换一个查询再试试；不要编造工具结果。"
    "资料足够时直接给出最终回答，不要调用工具。"
)

PROMPT = build_prompt(PROMPT_ID, PROMPT_VERSION, [("system", SYSTEM_PROMPT)])

__all__ = ["PROMPT", "PROMPT_ID", "PROMPT_VERSION", "SYSTEM_PROMPT"]
