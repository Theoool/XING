"""brief_compiler：把账号配置里的写作规则编译成可核对的判据（``services/brief_service``）。

输出形状由 ``CompiledBrief`` 约束。
"""

from __future__ import annotations

SYSTEM_PROMPT = "你是中文非虚构编辑。把账号配置里的写作规则，翻译成可核对的上稿条件。"

__all__ = ["SYSTEM_PROMPT"]
