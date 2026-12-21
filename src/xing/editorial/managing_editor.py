"""Managing Editor：只在规则判不了的 edge 上做一次受限判断。

它不是编排器，也不看正文。输入只有「阶段、门禁摘要、findings、轮次、允许的
动作」—— 判断的是「该修、该补研究、还是该找人」，不是「这篇写得好不好」。
把它限制到这个尺寸，有三个直接好处：

1. 提示词短，错一次的成本接近零（单次 FAST 档、max_cost 0.1）；
2. 允许动作由调用方给出，模型说 ``finish`` 这类没被授权的话会被直接拒绝；
3. 超时 / 超预算 / 解析失败一律降级 ``ask_human`` —— 宁可多问人一次，
   也不让一个坏判断把流程推向错误的分支。

真正的规则判断在 :mod:`xing.editorial.control`，这里只补两种 edge：
G6 只有 LOW_BANDWIDTH、G3 只有 NO_COUNTER。
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID

import structlog
from pydantic import BaseModel

from xing.editorial.state import GateResult
from xing.llm import task_runtime as runtime
from xing.models.runtime import LlmPurpose

log = structlog.get_logger(__name__)

AGENT_NAME = "managing_editor"

#: 一次咨询的硬上限。超过就转人工：等一个慢模型不是「流程在推进」。
CONSULT_TIMEOUT_SECONDS = 60.0
#: 单次咨询的金额上限。结构化小输出的真实成本远低于此，这里只是护栏。
MAX_CONSULT_COST = Decimal("0.10")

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

只输出 JSON：{"action": "revise", "reason": "..."}
不要输出解释、不要 Markdown 代码块。"""


class EditorChoice(BaseModel):
    action: str
    reason: str = ""


@dataclass(frozen=True, slots=True)
class EditorVerdict:
    action: str
    reason: str
    consulted: bool
    degraded: bool = False


def build_prompt(
    *,
    stage: str,
    gate: GateResult,
    attempt: int,
    max_rounds: int,
    allowed: Sequence[str],
) -> str:
    findings = (
        "\n".join(f"- {item.code}（{item.severity}）：{item.detail}" for item in gate.findings)
        or "-（无明细）"
    )
    options = "、".join(allowed)
    return (
        f"阶段：{stage}\n"
        f"门禁：{gate.name} 未通过 —— {gate.summary or '（无摘要）'}\n"
        f"findings：\n{findings}\n"
        f"当前轮次：{attempt}/{max_rounds}\n"
        f"允许的动作：{options}\n"
        "请只从允许的动作里选一个。"
    )


async def consult(
    *,
    workspace_id: UUID,
    editorial_run_id: UUID,
    stage: str,
    gate: GateResult,
    attempt: int,
    max_rounds: int,
    allowed: Sequence[str],
) -> EditorVerdict:
    """问一次 Managing Editor。任何异常都降级为 ``ask_human``。"""
    if not allowed:
        return EditorVerdict("ask_human", "没有可执行的动作，转人工", consulted=False)

    run_id = await runtime.start_run(
        runtime.RunSpec(
            workspace_id=workspace_id,
            agent_name=AGENT_NAME,
            goal=f"编辑判断：{stage}/{gate.name}"[:2000],
            max_steps=1,
            max_cost=MAX_CONSULT_COST,
        )
    )
    prompt = build_prompt(
        stage=stage,
        gate=gate,
        attempt=attempt,
        max_rounds=max_rounds,
        allowed=allowed,
    )
    try:
        step_no = await runtime.begin_step(run_id)
        choice = await asyncio.wait_for(
            runtime.call_structured(
                run_id,
                purpose=LlmPurpose.TOOL_DECISION,
                step_no=step_no,
                system=SYSTEM_PROMPT,
                prompt=prompt,
                schema=EditorChoice,
                max_output_tokens=300,
            ),
            timeout=CONSULT_TIMEOUT_SECONDS,
        )
    except Exception as exc:  # noqa: BLE001 —— 任何失败都不该把流程卡死
        await runtime.close_run_safely(run_id, exc)
        log.warning(
            "editor.consult_failed",
            editorial_run_id=str(editorial_run_id),
            stage=stage,
            gate=gate.name,
            error=f"{type(exc).__name__}: {str(exc)[:160]}",
        )
        return EditorVerdict(
            "ask_human",
            f"编辑判断不可用（{type(exc).__name__}），转人工",
            consulted=True,
            degraded=True,
        )

    action = choice.action.strip().lower()
    reason = choice.reason.strip()[:200]
    if action not in allowed:
        await runtime.finish_run(
            run_id,
            output={"action": choice.action, "reason": reason, "accepted": False},
        )
        log.warning(
            "editor.consult_invalid_action",
            editorial_run_id=str(editorial_run_id),
            stage=stage,
            action=choice.action,
        )
        return EditorVerdict(
            "ask_human",
            f"编辑给出的动作 {choice.action!r} 不在允许范围内，转人工",
            consulted=True,
            degraded=True,
        )

    await runtime.finish_run(
        run_id,
        output={"action": action, "reason": reason, "accepted": True},
    )
    log.info(
        "editor.consulted",
        editorial_run_id=str(editorial_run_id),
        stage=stage,
        gate=gate.name,
        action=action,
    )
    return EditorVerdict(action, reason or "编辑选择了下一步", consulted=True)


__all__ = ["AGENT_NAME", "EditorChoice", "EditorVerdict", "build_prompt", "consult"]
