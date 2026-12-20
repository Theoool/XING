"""writer：写稿图的提示词（task_type=write_content）。

变量表：

    user_prompt  正文写作的全部材料与要求（标题/类型/篇幅/证据/简报/上下文），
                 由 `graphs/writer.prepare` 用 ``xing.prompts.render`` 拼好

system 正文直接取 ``compose.article_system()`` —— 与旧 ``agents/writer.py`` 的
``SYSTEM_PROMPT`` 逐字相同（只把 ``{}`` 转义给 ChatPromptTemplate，不改一个字）。
改写用的两段（段改写 / 整篇重排）在节点里由 ``compose.compose_segment`` /
``compose.compose_revise`` 现拼，所以这里只有起草这一份。
"""

from __future__ import annotations

from xing.prompts import compose
from xing.prompts.hub import build_prompt

PROMPT_ID = "xing/writer"
PROMPT_VERSION = "v1"


def _escape(text: str) -> str:
    """ChatPromptTemplate 把 ``{}`` 当变量：正文里的字面花括号要转义。"""
    return text.replace("{", "{{").replace("}", "}}")


PROMPT = build_prompt(
    PROMPT_ID,
    PROMPT_VERSION,
    [("system", _escape(compose.article_system())), ("human", "{user_prompt}")],
)

__all__ = ["PROMPT", "PROMPT_ID", "PROMPT_VERSION"]
