"""deepener：检索计划 → 证据与 brief（task_type=deepen_topic）。"""

from __future__ import annotations

from xing.prompts.hub import build_prompt

PLAN_ID = "xing/deepener-plan"
DIGEST_ID = "xing/deepener-digest"
PROMPT_VERSION = "v1"

PLAN_PROMPT = build_prompt(
    PLAN_ID,
    PROMPT_VERSION,
    [
        (
            "system",
            "你是 XING 的检索规划 Agent。给定一个选题，写出核查它的事实材料检索需求。"
            "给 2~5 条 query，每条只查一件事。"
            "query 要像人在搜索框里输入的话，并优先补上一阶段缺失的立场。",
        ),
        ("human", "{pack}\n\n请给出检索需求。"),
    ],
)

DIGEST_PROMPT = build_prompt(
    DIGEST_ID,
    PROMPT_VERSION,
    [
        (
            "system",
            "你是 XING 的深挖 Agent。根据选题和检索材料，提炼核心论点、差异点、正文结构、"
            "可回应的反例（材料里有才写，没有就留空）和可用证据。"
            "证据 quote 必须逐字来自对应材料，不能改写、不能拼接；"
            "doc_index 指向材料编号；每条证据说明角色与它支撑的判断。不要编造材料里没有的事实。",
        ),
        ("human", "选题：{title}\n角度：{angle}\n受众：{audience}\n\n检索材料：\n{docs}"),
    ],
)

PROMPT_ID = PLAN_ID
PROMPT = PLAN_PROMPT

__all__ = [
    "DIGEST_ID",
    "DIGEST_PROMPT",
    "PLAN_ID",
    "PLAN_PROMPT",
    "PROMPT",
    "PROMPT_ID",
    "PROMPT_VERSION",
]
