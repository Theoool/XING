"""控制面决策的纯函数契约。"""

from __future__ import annotations

from uuid import uuid4

from xing.editorial.control import decide
from xing.editorial.state import EditorialState, GateFinding, GateResult, TaskView


def _state(**kwargs) -> EditorialState:
    base = dict(
        run_id=uuid4(),
        origin="TOPIC",
        stage="draft",
        attempt=0,
        max_rounds=2,
        gate=GateResult.ok("G6"),
        task=None,
        human_approved=None,
    )
    base.update(kwargs)
    return EditorialState(**base)


def test_new_run_starts_the_stage():
    assert decide(_state()).action == "run_stage"


def test_active_task_means_wait():
    task = TaskView(id=uuid4(), task_type="write_content", status="RUNNING")
    assert decide(_state(task=task)).action == "wait"


def test_failed_task_asks_human():
    task = TaskView(
        id=uuid4(), task_type="write_content", status="FAILED", error={"code": "BUDGET"}
    )
    decision = decide(_state(task=task))
    assert decision.action == "ask_human"
    assert "BUDGET" in decision.reason


def test_repairable_gate_revises_while_rounds_left():
    gate = GateResult(
        name="G6",
        passed=False,
        blocking=True,
        repairable=True,
        repair_action="revise",
        summary="接地未过关",
        findings=(GateFinding("ZERO_ANCHORS", "BLOCKING", "没有任何引用"),),
    )
    task = TaskView(id=uuid4(), task_type="write_content", status="SUCCEEDED")
    decision = decide(_state(gate=gate, task=task, attempt=0))
    assert decision.action == "revise"


def test_gate_escalates_when_rounds_exhausted():
    gate = GateResult(
        name="G6", passed=False, blocking=True, repairable=True, repair_action="revise"
    )
    task = TaskView(id=uuid4(), task_type="write_content", status="SUCCEEDED")
    assert decide(_state(gate=gate, task=task, attempt=2, max_rounds=2)).action == "ask_human"


def test_unrepairable_gate_asks_human():
    gate = GateResult(name="G7", passed=False, blocking=True, repairable=False)
    task = TaskView(id=uuid4(), task_type="review_content", status="SUCCEEDED")
    assert decide(_state(stage="review", gate=gate, task=task)).action == "ask_human"


def test_human_stage_uses_approval_verdict():
    assert decide(_state(stage="human", human_approved=None)).action == "ask_human"
    assert decide(_state(stage="human", human_approved=True)).action == "finish"
    rejected = _state(stage="human", human_approved=False, attempt=0)
    assert decide(rejected).action == "revise"
    exhausted = _state(stage="human", human_approved=False, attempt=2, max_rounds=2)
    assert decide(exhausted).action == "ask_human"


def test_done_finishes():
    assert decide(_state(stage="done")).action == "finish"
