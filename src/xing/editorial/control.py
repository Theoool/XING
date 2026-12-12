"""Router：给定状态与门禁，决定下一步做什么（纯函数）。

九种动作，全部可单测。模型不参与这里的判断：``consult_editor`` 只是
「规则判不了，去问一次 Managing Editor」的占位。判断本身发生在
``agents/managing_editor.py``，且只在两种 edge 上被允许（见 TDD §8.2）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from xing.editorial.state import EditorialState

Action = Literal[
    "wait",  # 当前阶段任务还在跑
    "run_stage",  # 正常推进
    "research_more",  # 证据不足，重跑研究
    "revise",  # 未过门禁，修订
    "replan",  # 假设被推翻（P2 暂与 research_more 同义）
    "ask_human",  # 规则判不了 / 超轮次 / 高风险
    "consult_editor",  # edge：规则判不了，交给受限的编辑判断
    "finish",  # 通过
]

ACTION_LABELS: dict[str, str] = {
    "wait": "等待当前阶段完成",
    "run_stage": "推进到下一阶段",
    "research_more": "补齐研究（重跑取证）",
    "revise": "修订后重新评审",
    "replan": "重新规划",
    "ask_human": "需要人工处理",
    "consult_editor": "询问编辑判断",
    "finish": "流程完成",
}


@dataclass(frozen=True, slots=True)
class Decision:
    action: Action
    reason: str
    stage: str
    #: 交给排产任务的补充说明（目前用于人工驳回理由）。空则走默认文案。
    note: str = ""

    @property
    def label(self) -> str:
        return ACTION_LABELS.get(self.action, self.action)


def decide(state: EditorialState) -> Decision:
    """规则优先，且顺序不可换。

    顺序的理由：先看「有没有人在跑」（避免重复排产），再看「跑完了没」，
    最后才看质量。质量判断放在最后，是因为它对一个还在跑的任务没有意义。
    """
    if state.stage == "done":
        return Decision("finish", "流程已完成", state.stage)

    if state.task is not None and state.task.active:
        return Decision("wait", "当前阶段任务正在执行", state.stage)

    if state.task is not None and state.task.status == "FAILED":
        code = str((state.task.error or {}).get("code") or "TASK_FAILED")
        return Decision("ask_human", f"任务失败：{code}", state.stage)

    if (
        state.task is not None
        and state.task.status == "SUCCEEDED"
        and bool((state.task.output or {}).get("no_change"))
    ):
        if not state.gate.blocking:
            return Decision(
                "run_stage", "本轮修订没有产生变化，按现状进入下一阶段", state.stage
            )
        return Decision("ask_human", "本轮修订没有产生变化，且门禁仍未通过", state.stage)

    # 人工裁决优先于一切机检：签了字就该过，驳回了就该改。
    # 这里**不再**要求 stage == "human"：轮次用尽时 stage 停在 review、
    # status 是 WAITING_HUMAN，旧代码因此永远读不到人工结论，
    # 表现就是「通过没反应，驳回也没反应」。
    if state.human_approved is True:
        return Decision("finish", "人工已通过，强制放行", state.stage)
    if state.human_approved is False:
        # 人工驳回不受机检轮次限制：轮次是给自动修订用的预算，而这是人的
        # 明确指令。若在这里因为 attempt 用尽就转 ask_human，用户会看到
        # 「驳回之后又回到待处理」，等于驳回无效。追加的轮次由 _apply 记账。
        return Decision(
            "revise",
            state.human_comment or "人工驳回，进入修订",
            state.stage,
            note=state.human_comment or "",
        )

    if state.stage == "human":
        return Decision("ask_human", "等待人工终审", state.stage)

    gate = state.gate
    if gate.blocking:
        if gate.repairable and state.attempt < state.max_rounds and gate.repair_action:
            if gate.edge and state.editor_enabled:
                if state.consult_count >= state.consult_limit:
                    return Decision("ask_human", "编辑咨询次数已用尽，请人工决定", state.stage)
                return Decision(
                    "consult_editor",
                    gate.summary or f"{gate.name} 需要编辑判断",
                    state.stage,
                )
            action = gate.repair_action
            return Decision(action, gate.summary or f"{gate.name} 未通过", state.stage)  # type: ignore[arg-type]
        summary = gate.summary or f"{gate.name} 未通过且不可自动修复"
        return Decision("ask_human", summary, state.stage)

    return Decision("run_stage", f"{gate.name} 通过" if gate.name else "可以推进", state.stage)


__all__ = ["ACTION_LABELS", "Action", "Decision", "decide"]
