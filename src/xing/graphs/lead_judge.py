"""lead_judge：线索判定（``services/lead_service.py`` 的 judge_events / judge_event_on_demand）。

每个事件一次结构化判定，事件之间用 ``Send`` 扇出并行：

    START ─(Send ×N)→ judge[每个事件一次] → END

节点只做「给 prompt → ``structured(LeadJudge)``」；证据是否逐字可核、pillar 是否
存在、clue_index 之类的机检与 ORM 落库留在 ``lead_service`` 的纯函数 / 事务里。

单条事件失败（非 ``RunError``）吞掉并记日志 —— 一条供应商失败不该拖垮整批；
``RunError``（预算 / 步数耗尽）继续上抛，让整批停手。
"""

from __future__ import annotations

import operator
from typing import Annotated, Any, TypedDict

import structlog
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime
from langgraph.types import Send

from xing.graphs.state import GraphContext
from xing.llm.ledger import RunError
from xing.llm.structured import structured
from xing.models.runtime import LlmPurpose
from xing.prompts.lead_judge import PROMPT
from xing.schemas.lead import LeadJudge

log = structlog.get_logger(__name__)

AGENT_NAME = "lead_judge"
MAX_OUTPUT_TOKENS = 900


class LeadJudgeState(TypedDict, total=False):
    #: [{"event_id": str, "prompt": str}] —— prompt 由 service 按 brief + event 拼好
    items: list[dict[str, str]]
    #: [{"event_id": str, "judge": dict}] —— judge 是 LeadJudge 的 model_dump
    judged: Annotated[list[dict[str, Any]], operator.add]


def fan_out(state: LeadJudgeState) -> list[Send]:
    """每个事件一个 Send。Send 的载荷就是 judge 节点的入参（不是整份 state）。"""
    return [
        Send(
            "judge",
            {
                "event_id": str(item.get("event_id") or ""),
                "prompt": str(item.get("prompt") or ""),
            },
        )
        for item in state.get("items") or []
    ]


async def judge_event(state: LeadJudgeState, runtime: Runtime[GraphContext]) -> dict[str, Any]:
    """一次结构化判定：prompt → LeadJudge。单条异常吞掉（RunError 除外）。"""
    event_id = str(state.get("event_id") or "")
    prompt = str(state.get("prompt") or "")
    chat = runtime.context.model(
        LlmPurpose.ANALYZE, max_output_tokens=MAX_OUTPUT_TOKENS, prompt=PROMPT
    )
    llm = structured(chat, LeadJudge, prompt=PROMPT)
    prompt_value = await PROMPT.ainvoke({"prompt": prompt})
    try:
        result = await llm.ainvoke(prompt_value)
    except RunError:
        # 预算 / 步数耗尽必须让整批停手，不能伪装成「这条没线索」。
        raise
    except Exception as exc:  # noqa: BLE001 —— 单条供应商失败不该拖垮整批
        log.warning("lead.judge_failed", event_id=event_id, error=str(exc)[:160])
        return {"judged": []}
    return {
        "judged": [
            {
                "event_id": event_id,
                "judge": result.model_dump(exclude_none=True, exclude_unset=True),
            }
        ]
    }


def build() -> CompiledStateGraph[LeadJudgeState, GraphContext, LeadJudgeState, LeadJudgeState]:
    graph: StateGraph[LeadJudgeState, GraphContext, LeadJudgeState, LeadJudgeState] = StateGraph(
        LeadJudgeState, context_schema=GraphContext
    )
    graph.add_node("judge", judge_event)
    graph.add_conditional_edges(START, fan_out, ["judge"])
    graph.add_edge("judge", END)
    return graph.compile()


GRAPH = build()

__all__ = ["AGENT_NAME", "GRAPH", "LeadJudgeState", "build", "fan_out", "judge_event"]
