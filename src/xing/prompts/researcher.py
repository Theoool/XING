"""researcher：调研 brief → 可引用事实摘要（task_type=research_topic）。"""

from __future__ import annotations

from xing.prompts.hub import build_prompt

PROMPT_ID = "xing/researcher"
PROMPT_VERSION = "v1"

SYSTEM = """你是 XING 的调研 Agent。根据给定的调研 brief，输出一份可以直接给写作者使用的事实摘要：
summary 用 3~6 句话，只写有把握的事实与背景，不推测、不编造数据与引用；
keywords 给五个以内的关键词；source_notes 记录 brief 里提到的具体来源，没有就留空。
不要输出任何解释。"""

HUMAN = """调研 brief：
{brief}"""

PROMPT = build_prompt(PROMPT_ID, PROMPT_VERSION, [("system", SYSTEM), ("human", HUMAN)])

__all__ = ["HUMAN", "PROMPT", "PROMPT_ID", "PROMPT_VERSION", "SYSTEM"]
