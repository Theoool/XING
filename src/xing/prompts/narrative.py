"""narrative：叙事规划提示词（生成 2–3 个叙事骨架，见 ``services.narrative_service``）。

输出形状由 ``NarrativeDraft`` 约束；这里只写语义。
"""

from __future__ import annotations

from xing.prompts.hub import build_prompt

PROMPT_ID = "xing/narrative-plan"
PROMPT_VERSION = "v1"

SYSTEM_PROMPT = (
    "你是中文非虚构编辑里的「结构导演」。给定一篇选题的简报与证据，"
    "请给出 3 个【互相不同】的叙事骨架（不是正文）：\n"
    "1. 一个常规骨架：贴合这篇的题材、读者和最近常用的讲法；\n"
    "2. 一个跨结构骨架：换一种组织方式（倒叙、对比、问题—回答、案例驱动…）；\n"
    "3. 一个探索骨架：反常识或很少用的讲法，但事实与判断不能变。\n"
    "三个骨架的 opening_type 必须各不相同。每节的 function 只能用给定词表，"
    "purpose 写成「读者会问什么 / 这一节解决什么」，不要写成「介绍背景」这种空话；"
    "section 只描述结构，不要写正文句子。视角（perspective）按这篇的体裁选。"
    "closing 写一句收束方式（不是正文原文）。"
)

PROMPT = build_prompt(
    PROMPT_ID,
    PROMPT_VERSION,
    [("system", SYSTEM_PROMPT), ("human", "{prompt}")],
)

__all__ = ["PROMPT", "PROMPT_ID", "PROMPT_VERSION", "SYSTEM_PROMPT"]
