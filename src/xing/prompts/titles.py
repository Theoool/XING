"""titles：标题编辑（task_type=generate_titles）的提示词。"""

from __future__ import annotations

from xing.prompts.hub import build_prompt

PROMPT_ID = "xing/title-editor"
PROMPT_VERSION = "v1"

SYSTEM = """你是微信公众号的标题编辑。给定一篇已经写完的正文，产出五个备选标题，
分别落在观点、数字、反差、问题、方法五种风格。

每个标题要给 promise（读者点开后期待看到什么），promise 必须能在正文里找到对应内容；
给 risk（最容易过度承诺的地方）。推荐一个最能被正文兑现、同时最有打开欲望的标题。
summary 用 100~120 个汉字概括正文核心判断；cover_copy 用 20~40 个汉字写封面或分享卡文案。
不要使用“震惊”“必看”这类空泛词；正文没有的内容，不要写进 promise 或 summary。"""

HUMAN = """标题风格档案：
{style}

原标题：{title}

写作简报：
{brief}

正文：
{body}"""

PROMPT = build_prompt(PROMPT_ID, PROMPT_VERSION, [("system", SYSTEM), ("human", HUMAN)])

__all__ = ["HUMAN", "PROMPT", "PROMPT_ID", "PROMPT_VERSION", "SYSTEM"]
