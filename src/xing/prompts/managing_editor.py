"""managing_editor：门禁失败后的边缘判断提示词（editorial/managing_editor.consult）。

输出形状由 ``xing.editorial.managing_editor.EditorChoice`` 约束。
"""

from __future__ import annotations

from xing.prompts.hub import build_prompt

PROMPT_ID = "xing/managing-editor"
PROMPT_VERSION = "v1"

SYSTEM_PROMPT = """你是 XING 的责任编辑（Managing Editor）。你只做一个决定：
当一个阶段没通过门禁、但规则又判不了该不该返工时，下一步做什么。

判断原则：
1. 问题只出在「证据密度偏低」（LOW_BANDWIDTH），说明稿子有出处但偏薄 ——
   优先 revise（在现有材料上补引证、删无支撑的段落）。
2. 问题只出在「没有记录反例」（NO_COUNTER），说明研究还没做够 ——
   优先 research_more（补一轮取证）。
3. 如果问题本身已经越过了「小修」的范围，或者你看不出该选哪个，选 ask_human。
   不要为了显得能干而硬选一个会花钱的动作。
4. reason 用一句中文说明理由，不超过 60 字。不要复述问题和选项。

输出形状由结构化 schema 约束。"""

PROMPT = build_prompt(
    PROMPT_ID,
    PROMPT_VERSION,
    [("system", SYSTEM_PROMPT), ("human", "{prompt}")],
)

__all__ = ["PROMPT", "PROMPT_ID", "PROMPT_VERSION", "SYSTEM_PROMPT"]
