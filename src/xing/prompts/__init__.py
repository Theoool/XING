"""提示词工程：可组合的片段 + 拼装 + 材料渲染。

三个 Agent 共用这里的片段，但进场的是不同的子集：

    writer    article_system()       整篇正文
    briefer   brief_system()         文章简报
    rewriter  segment_system()       只改一段
    chat      chat_system()          对话

为什么要一个包而不是几个常量：``grep`` 一次就能回答「事实纪律被哪些
Agent 用到了」。散在各 Agent 文件里的长字符串做不到这件事，而它恰好是
「新增一个 Agent 时有没有漏掉事实约束」的唯一检查方式。
"""

from xing.prompts import blocks, render
from xing.prompts.compose import (
    PromptParts,
    article_system,
    brief_system,
    chat_system,
    compose_brief,
    compose_chat,
    compose_segment,
    segment_system,
)

__all__ = [
    "PromptParts",
    "article_system",
    "blocks",
    "brief_system",
    "chat_system",
    "compose_brief",
    "compose_chat",
    "compose_segment",
    "render",
    "segment_system",
]
