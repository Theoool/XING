"""comment_questions：从预筛后的评论候选里提炼「受众问题」。

调用方 ``services/comment_question_service``：规则先挑出像问题的评论，模型只负责
合并同义问法、去掉反问与调侃、保留提问者的原意。输出形状由 ``QuestionExtraction``
约束（``schemas/comment_questions.py``）。
"""

from __future__ import annotations

from xing.prompts.hub import build_prompt

PROMPT_ID = "xing/comment-questions"
PROMPT_VERSION = "v1"

SYSTEM_PROMPT = (
    "你是中文内容团队的需求分析师。下面是一条作品评论区里预筛出来的问句候选，每条带编号。"
    "请只保留「读者真的在问、且创作者回答得了」的问题：合并同义问法，去掉反问、调侃、"
    "广告和无信息量的感叹。question 要保留提问者的原意，不要扩写成选题标题；"
    "能看出提问的人是谁或什么场景时写进 audience，看不出来就留空。"
    "comment_indexes 填你依据的候选编号（从 1 开始）。一条都不值得保留时，返回空列表。"
)

PROMPT = build_prompt(
    PROMPT_ID,
    PROMPT_VERSION,
    [("system", SYSTEM_PROMPT), ("human", "{prompt}")],
)

__all__ = ["PROMPT", "PROMPT_ID", "PROMPT_VERSION", "SYSTEM_PROMPT"]
