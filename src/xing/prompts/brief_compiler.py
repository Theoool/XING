"""brief_compiler：把账号配置里的写作规则编译成可核对的判据（``services/brief_service``）。

输出形状由 ``CompiledBrief`` 约束。
"""

from __future__ import annotations

from xing.prompts.hub import build_prompt

PROMPT_ID = "xing/brief-compiler"
PROMPT_VERSION = "v1"

SYSTEM_PROMPT = "你是中文非虚构编辑。把账号配置里的写作规则，翻译成可核对的上稿条件。"

PROMPT = build_prompt(
    PROMPT_ID, PROMPT_VERSION, [("system", SYSTEM_PROMPT), ("human", "{prompt}")]
)

__all__ = ["PROMPT", "PROMPT_ID", "PROMPT_VERSION", "SYSTEM_PROMPT"]
