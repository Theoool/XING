"""控制面的数据形状：门禁结果、任务快照、运行状态投影。

全是不可变值对象。服务层每读取一次就重建一份，不做缓存 —— 缓存会让
「卡在哪」这个问题有两个答案。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from uuid import UUID


@dataclass(frozen=True, slots=True)
class GateFinding:
    code: str
    severity: str
    detail: str

    def as_dict(self) -> dict[str, Any]:
        return {"code": self.code, "severity": self.severity, "detail": self.detail}


@dataclass(frozen=True, slots=True)
class GateResult:
    name: str
    passed: bool
    blocking: bool = False
    repairable: bool = False
    summary: str = ""
    repair_action: str | None = None
    findings: tuple[GateFinding, ...] = ()
    #: 规则判不了、但还没到必须找人的程度：交给 Managing Editor 一次。
    #: 只在两种情况下为真（G6 仅 LOW_BANDWIDTH / G3 仅 NO_COUNTER）。
    edge: bool = False

    @classmethod
    def ok(cls, name: str, summary: str = "") -> GateResult:
        return cls(name=name, passed=True, summary=summary)

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "passed": self.passed,
            "blocking": self.blocking,
            "repairable": self.repairable,
            "summary": self.summary,
            "repair_action": self.repair_action,
            "edge": self.edge,
            "findings": [item.as_dict() for item in self.findings],
        }


@dataclass(frozen=True, slots=True)
class TaskView:
    id: UUID
    task_type: str
    status: str
    error: dict[str, Any] | None = None
    output: dict[str, Any] = field(default_factory=dict)

    @property
    def active(self) -> bool:
        return self.status in {"PENDING", "READY", "RUNNING"}


@dataclass(frozen=True, slots=True)
class EditorialState:
    """一次决策需要的全部事实。"""

    run_id: UUID
    origin: str
    stage: str
    attempt: int
    max_rounds: int
    gate: GateResult
    task: TaskView | None = None
    #: 人工终审的结论：True=通过，False=驳回，None=还在等。
    human_approved: bool | None = None
    #: 人工驳回时写的理由。修订 prompt 直接用它，比「机检未通过」有用得多。
    human_comment: str | None = None
    #: 本 run 已经问过 Managing Editor 几次。上限由 ``consult_limit`` 决定，
    #: 计数落在 ``run.state``（无新表），这样重启/重放都不会把上限丢掉。
    consult_count: int = 0
    consult_limit: int = 2
    #: 开关的开/关是「当前配置」，不是历史事实 —— 关掉后 edge 走保守分支。
    editor_enabled: bool = True

    @property
    def active(self) -> bool:
        return bool(self.task and self.task.active)


__all__ = ["EditorialState", "GateFinding", "GateResult", "TaskView"]
