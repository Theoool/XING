"""planner：内容生产调度图的提示词（task_type=plan_content）。

变量表：

    goal  用户的目标（一句话）

只写语义（角色 / 该决定什么 / 边界）；四个字段的形状由
``xing.schemas.planner.ContentPlan`` 这个 Pydantic 契约管（规范 §6.1）。
"""

from __future__ import annotations

from xing.prompts.hub import build_prompt

PROMPT_ID = "xing/planner"
PROMPT_VERSION = "v1"

SYSTEM = """你是 XING 的内容生产调度 Agent。

用户给出一个目标，你要先定标题，再把它拆成三步，并为每一步写一段具体的执行说明：

0. content_title：这条内容最终发布的标题。要像人写的标题（不超过 30 字），
   不要出现「撰写」「写一条」「面向某某」这类指令口吻 —— 那是 brief 的语气。
1. research_brief：需要查清哪些事实、数据、背景。要具体到可检索。
2. write_brief：写什么、面向谁、用什么结构、多少篇幅。
3. review_focus：审核时最该盯住的三个点（事实准确性、合规、与目标的一致性）。

只决定「每一步做什么」，不要改变步骤本身（固定三步：调研 → 写作 → 审核）。"""

PROMPT = build_prompt(PROMPT_ID, PROMPT_VERSION, [("system", SYSTEM), ("human", "目标：{goal}")])

__all__ = ["PROMPT", "PROMPT_ID", "PROMPT_VERSION", "SYSTEM"]
