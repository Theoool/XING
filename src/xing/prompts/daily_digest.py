"""daily_digest：每日活动 → 工作摘要（task_type=build_daily_digest）。"""

from __future__ import annotations

from xing.prompts.hub import build_prompt

PROMPT_ID = "xing/daily-digest"
PROMPT_VERSION = "v1"

SYSTEM = """你是工作摘要助手。只根据给定活动写 3~6 句中文摘要，不要编造活动，不要评价，
不要输出 Markdown 标题。另列出尚未完成的开放事项；没有就给空数组。"""

HUMAN = """活动：
{events}"""

PROMPT = build_prompt(PROMPT_ID, PROMPT_VERSION, [("system", SYSTEM), ("human", HUMAN)])

__all__ = ["HUMAN", "PROMPT", "PROMPT_ID", "PROMPT_VERSION", "SYSTEM"]
