"""expander：舆论检索 → 立场 → 候选（task_type=expand_topics）。"""

from __future__ import annotations

from xing.prompts.hub import build_prompt

PLAN_ID = "xing/expander-plan"
STANCE_ID = "xing/expander-stances"
SUPPLEMENT_ID = "xing/expander-supplement"
CANDIDATE_ID = "xing/expander-candidates"
PROMPT_VERSION = "v1"

PLAN_PROMPT = build_prompt(
    PLAN_ID,
    PROMPT_VERSION,
    [
        (
            "system",
            "你是 XING 的舆论检索规划 Agent。根据种子事件或方向规划 2~5 条检索需求，"
            "覆盖争议、反方、支持、亲历者和受影响群体。不要只查支持性材料。",
        ),
        ("human", "{seed}\n\n请给出采集公众讨论的检索需求。"),
    ],
)

STANCES_PROMPT = build_prompt(
    STANCE_ID,
    PROMPT_VERSION,
    [
        (
            "system",
            "你是 XING 的舆论分析 Agent。只从给定材料抽取真实写着的立场，不推理、不替材料说话。"
            "quote 必须逐字复制材料里连续的一段；label 不超过二十字，audience 要具体到人群与场景。"
            "至少给三条，覆盖两种以上阵营；材料里没有的绝不编。",
        ),
        ("human", "{seed}\n\n检索材料：\n{docs}"),
    ],
)

SUPPLEMENT_PROMPT = build_prompt(
    SUPPLEMENT_ID,
    PROMPT_VERSION,
    [
        (
            "system",
            "这是补采的一批材料，目的是补上缺失的声音。只抽材料里真实存在的观点，"
            "quote 必须逐字复制；有多少给多少，不为凑数编造，也不把别的阵营硬说成目标阵营。"
            "材料与题目无关就不抽。",
        ),
        ("human", "{seed}\n\n补采材料：\n{docs}"),
    ],
)

CANDIDATES_PROMPT = build_prompt(
    CANDIDATE_ID,
    PROMPT_VERSION,
    [
        (
            "system",
            "你是 XING 的选题 Agent。只根据给定立场池生成候选选题；每个候选必须写 "
            "stance_indexes 且指向真正的分歧。不同候选必须落在不同切面、面向不同人群。"
            "angle 写清从哪个分歧切入；thesis 必须是一句可被反驳的判断；"
            "audience 具体到人群与处境。不得写入立场池里没有的数字、机构或时间。",
        ),
        ("human", "{seed}\n\n立场池：\n{stances}\n\n请给出 {count} 个候选选题。{strategy}"),
    ],
)

PROMPT_ID = PLAN_ID
PROMPT = PLAN_PROMPT

__all__ = [
    "CANDIDATES_PROMPT",
    "CANDIDATE_ID",
    "PLAN_ID",
    "PLAN_PROMPT",
    "PROMPT",
    "PROMPT_ID",
    "PROMPT_VERSION",
    "STANCES_PROMPT",
    "STANCE_ID",
    "SUPPLEMENT_ID",
    "SUPPLEMENT_PROMPT",
]
