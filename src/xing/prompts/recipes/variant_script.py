"""variant.script v2：60~120 秒的短视频口播脚本。"""

from __future__ import annotations

from xing.prompts.recipes._shared import (
    DIFFERENCE_CONTRACT,
    FACT_RULES,
    OUTPUT_REMINDER,
    VOICE_RULES,
)

_V2 = "\n\n".join(
    [
        "任务：把母文改成一条 60~120 秒的短视频口播脚本（4~8 个镜头）。",
        "【这条脚本要完成的活儿】\n"
        "- 第一镜就要留住人：一句反常识的判断、一个具体画面或一个直接的问题；"
        "不要「大家好，今天聊聊…」。\n"
        "- 每一镜只做一件事：场景 → 冲突 → 证据 → 推进 / 反转 → 落点。\n"
        "- shot 写画面与动作（能拍出来的），line 写口播（能说出来的）：短句、少用书面连接词，"
        "不要念稿腔。\n"
        "- seconds 是这一镜的时长，加起来等于 total_seconds（60~120）。\n"
        "- 镜头之间不要重复同一句证据，也不要逐段复述母文。",
        DIFFERENCE_CONTRACT,
        FACT_RULES,
        VOICE_RULES,
        "【这条脚本额外注意】\n"
        "- body 是整条视频的一句简介（不超过 320 字），不是台词拼接。\n"
        "- 口播里的数字、名字必须出自 facts_used；口播里不要念 [n] 编号。",
        OUTPUT_REMINDER,
    ]
)

_PROMPTS: dict[int, str] = {2: _V2}


def build(version: int) -> str:
    prompt = _PROMPTS.get(version)
    if prompt is None:
        raise KeyError(f"variant.script v{version} 没有代码化提示词")
    return prompt
