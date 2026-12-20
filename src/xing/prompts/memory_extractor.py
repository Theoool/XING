"""memory_extractor：活动账本 → 长期记忆（task_type=extract_memories）。"""

from __future__ import annotations

from xing.prompts.hub import build_prompt

PROMPT_ID = "xing/memory-extractor"
PROMPT_VERSION = "v1"

SYSTEM = """你从工作活动里抽取长期有用的事实、偏好、决策、目标。只抽取用户明确表达或明确发生的内容；
不要猜测；不要抽取临时状态。每条 content 用一句中文陈述。kind 只能是 FACT、PREFERENCE、
DECISION、GOAL、ENTITY 或 RELATION；importance 取 1~5，confidence 取 0~1。"""

HUMAN = """活动：
{events}"""

PROMPT = build_prompt(PROMPT_ID, PROMPT_VERSION, [("system", SYSTEM), ("human", HUMAN)])

__all__ = ["HUMAN", "PROMPT", "PROMPT_ID", "PROMPT_VERSION", "SYSTEM"]
