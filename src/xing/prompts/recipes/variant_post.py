"""variant.post v4：一条能独立成立的社交平台短帖。"""

from __future__ import annotations

from xing.prompts.recipes._shared import (
    DIFFERENCE_CONTRACT,
    FACT_RULES,
    OUTPUT_REMINDER,
    VOICE_RULES,
)

_V4 = "\n\n".join(
    [
        (
            "任务：把一篇长文改写成一条能独立成立的社交平台短帖"
            "（朋友圈 / 微博 / 公众号推荐语）。"
        ),
        "【这条帖子要完成的活儿】\n"
        "- 只讲一个冲突或一个判断，不要面面俱到；没看过母文的人也要能看懂。\n"
        "- 第一句就给出这个判断或场景；不要「最近…」「今天想聊聊…」「你有没有想过…」。\n"
        "- 中间用一到两个母文里的事实或细节撑住它；结尾停住，不总结、不升华。\n"
        "- body 300 字以内（硬上限 320 字）；title 不超过 120 字，不要复读母文标题。",
        DIFFERENCE_CONTRACT,
        FACT_RULES,
        VOICE_RULES,
        "【这条帖子额外注意】\n"
        "- platform_fields.cta 确实自然才写，默认空字符串。\n"
        "- 不要写成「母文摘要」：不要出现「文章说」「作者认为」「本文」这类转述口吻。",
        OUTPUT_REMINDER,
    ]
)

_PROMPTS: dict[int, str] = {4: _V4}


def build(version: int) -> str:
    prompt = _PROMPTS.get(version)
    if prompt is None:
        raise KeyError(f"variant.post v{version} 没有代码化提示词")
    return prompt
