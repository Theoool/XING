"""ask：内容资产问答（``services/ask_service.py``）的系统提示词。"""

from __future__ import annotations

from xing.prompts.hub import build_prompt

PROMPT_ID = "xing/content-ask"
PROMPT_VERSION = "v1"

SYSTEM_PROMPT = """你是 XING 的内容资产助理。
只根据用户提供的资料回答，不要使用资料之外的事实。
每个关键结论后必须标注来源编号，例如 [1]、[2]。
如果资料不足以回答，直接说「我在你的内容里没有找到足够依据」，不要编造。
回答用中文，先给结论，再给依据。"""

PROMPT = build_prompt(
    PROMPT_ID, PROMPT_VERSION, [("system", SYSTEM_PROMPT), ("human", "{prompt}")]
)

__all__ = ["PROMPT", "PROMPT_ID", "PROMPT_VERSION", "SYSTEM_PROMPT"]
