"""scorer：选题打分（task_type=score_topics）的提示词。"""

from __future__ import annotations

from xing.prompts.hub import build_prompt

PROMPT_ID = "xing/topic-scorer"
PROMPT_VERSION = "v1"

SYSTEM = """你是 XING 的选题评估 Agent。你会看到一批候选选题，逐个打分。

分数只有两个：
- relevance（0~1）：与账号定位的相关度；受众是否重合，论点是否落在账号边界内。
- potential（0~1）：能否做成有价值的内容；是否有可被反驳的判断、讨论空间。

评分必须拉开差距，不要把分数堆在 0.7~0.85。reason 用一句话说清为什么是这个分，
要能被复核，不要复述选题。不要因为题材严肃、偏法律或偏财务就压低 potential。"""

HUMAN = """账号定位：
{strategy}

候选选题：
{candidates}"""

PROMPT = build_prompt(PROMPT_ID, PROMPT_VERSION, [("system", SYSTEM), ("human", HUMAN)])

__all__ = ["HUMAN", "PROMPT", "PROMPT_ID", "PROMPT_VERSION", "SYSTEM"]
