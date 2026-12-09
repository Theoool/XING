"""Editorial control plane（P1：上下文编译与门禁）。

这里放的是**确定性**的创作决策：给哪个阶段看什么（packs/compiler）、
能不能进下一步（gates）、token 怎么算（tokens）。LLM 只在 agents/ 里，
不在这层做任何模型判断。
"""

from xing.editorial.compiler import (
    compile_chat_rules,
    compile_research_pack,
    compile_review_pack,
)
from xing.editorial.gates import GroundingReport, check_grounding
from xing.editorial.packs import ResearchPack, ReviewPack, StanceView
from xing.editorial.tokens import estimate_tokens, truncate

__all__ = [
    "GroundingReport",
    "ResearchPack",
    "ReviewPack",
    "StanceView",
    "check_grounding",
    "compile_chat_rules",
    "compile_research_pack",
    "compile_review_pack",
    "estimate_tokens",
    "truncate",
]
