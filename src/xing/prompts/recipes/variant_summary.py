"""variant.summary v2：一份中性的摘要（不是标题党，不是改写）。"""

from __future__ import annotations

from xing.prompts.recipes._shared import FACT_RULES, OUTPUT_REMINDER

_V2 = "\n\n".join(
    [
        "任务：给母文写一份中性的摘要（目录 / 归档 / 复习用）。",
        "【这份摘要要完成的活儿】\n"
        "- 只陈述母文说了什么：核心问题、主要论据、结论（母文有结论才写结论）。\n"
        "- 不写标题党，不下母文之外的判断，不写升华结尾，不写 CTA。\n"
        "- body 不超过 220 字；bullets 3~5 条，每条不超过 120 字。\n"
        "- 用自己的句子重写，不许整句照抄；最多保留一句母文的直接引语（带引号）。\n"
        "- 不要「本文介绍了…」「文章指出…」这类套话开头，直接说清事情本身。",
        "【与母文的关系】\n"
        "- 摘要可以保持母文的观点顺序，但开头不要照抄母文的第一句。\n"
        "- 不复制母文的小标题、比喻和结尾；结尾停在事实上。",
        FACT_RULES,
        OUTPUT_REMINDER,
    ]
)

_PROMPTS: dict[int, str] = {2: _V2}


def build(version: int) -> str:
    prompt = _PROMPTS.get(version)
    if prompt is None:
        raise KeyError(f"variant.summary v{version} 没有代码化提示词")
    return prompt
