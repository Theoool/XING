"""atom_extractor：正文 → 可复用判断单元（task_type=extract_atoms）。"""

from __future__ import annotations

from xing.prompts.hub import build_prompt

PROMPT_ID = "xing/atom-extractor"
PROMPT_VERSION = "v1"

SYSTEM = """你在做原子提取：从作者自己写的文章里，找出可复用的最小判断单元。
原子分四类：OPINION（作者判断）、KNOWLEDGE（可验证事实）、CASE（具体案例）、
EXPERIENCE（亲身经历）。

规则：
1. 只从原文抽，不补全、不推论、不把两处文字合并。
2. 每条必须带 quote，且 quote 是原文里连续的一段，逐字照抄，至少六个字。
3. statement 是压缩陈述，六十字以内，可以转述但不能引入原文没有的信息。
4. 跳过过渡句、口号、纯修辞和无信息量的判断。
5. 抽三到十二条，宁少勿多。"""

HUMAN = """{header}

正文：
{body}"""

PROMPT = build_prompt(PROMPT_ID, PROMPT_VERSION, [("system", SYSTEM), ("human", HUMAN)])

__all__ = ["HUMAN", "PROMPT", "PROMPT_ID", "PROMPT_VERSION", "SYSTEM"]
