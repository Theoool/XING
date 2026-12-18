"""variant.note v2：一组每张只讲一件事的卡片笔记。"""

from __future__ import annotations

from xing.prompts.recipes._shared import (
    DIFFERENCE_CONTRACT,
    FACT_RULES,
    OUTPUT_REMINDER,
    VOICE_RULES,
)

_V2 = "\n\n".join(
    [
        "任务：把母文拆成一组「卡片笔记」（小红书 / 短图文）：每张卡只承担一个信息点。",
        "【这组笔记要完成的活儿】\n"
        "- items 3~6 条，每条 text 不超过 80 字，只说一件事：一个判断、一个细节、一个对比、"
        "一个提醒。\n"
        "- 每条都要带 quote（逐字摘自母文 / 证据）；text 用自己的话讲，quote 是它的依据 ——"
        "两者不能是同一句话的复读。\n"
        "- 卡片之间要有推进：从现象到原因，或从误区到做法；不要三张卡说同一个意思。\n"
        "- 第一张卡就是钩子：不能照搬母文开头；最后一张卡是落点，不是口号。\n"
        "- body 是这组卡片的引导语（不超过 320 字），不是把 items 再拼一遍。",
        DIFFERENCE_CONTRACT,
        FACT_RULES,
        VOICE_RULES,
        "【这组笔记额外注意】\n"
        "- 每张卡的 quote 都必须在 facts_used 里出现过。\n"
        "- 不要用「第一 / 第二 / 第三」当卡片编号，顺序本身要能读出来。",
        OUTPUT_REMINDER,
    ]
)

_PROMPTS: dict[int, str] = {2: _V2}


def build(version: int) -> str:
    prompt = _PROMPTS.get(version)
    if prompt is None:
        raise KeyError(f"variant.note v{version} 没有代码化提示词")
    return prompt
