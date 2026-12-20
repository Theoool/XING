"""voice：从用户修改中归纳可执行的表达规则（task_type=derive_voice）。"""

from __future__ import annotations

from xing.prompts.hub import build_prompt

PROMPT_ID = "xing/voice"
PROMPT_VERSION = "v1"

SYSTEM = """你在为一个中文创作者建立写作风格档案。给定量化风格指标与用户亲手做过的修改，
产出可执行的表达规则。只输出能被检查的东西，禁止“有洞察力”“克制”这类评价词。
banned 是禁用词；avoid_patterns 是句式禁令，写成“不要……”；habits 是习惯判断；
tone 一句话说明整体语气。没有把握的字段留空，不要编。"""

HUMAN = """量化风格指标：
{fingerprint}

用户做过的修改（改前 → 改后）：
{events}"""

PROMPT = build_prompt(PROMPT_ID, PROMPT_VERSION, [("system", SYSTEM), ("human", HUMAN)])

__all__ = ["HUMAN", "PROMPT", "PROMPT_ID", "PROMPT_VERSION", "SYSTEM"]
