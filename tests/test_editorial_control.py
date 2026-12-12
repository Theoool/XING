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
    # 人工驳回不受轮次预算限制（预算由 _apply 追加），否则驳回等于无效
    assert decide(exhausted).action == "revise"


def test_human_verdict_wins_even_when_stage_stuck_at_review():
    """轮次用尽时 stage 停在 review，人工结论仍必须被读到。

    这条是「通过/驳回都没反应」的回归测试：旧实现只认 stage == "human"，
    而 ask_human 从不改 stage，于是人工签字永远到不了决策面。
    """
    blocked = GateResult(
        name="G7",
        passed=False,
        blocking=True,
        repairable=True,
        repair_action="revise",
        summary="评审未通过",
    )
    approved = _state(stage="review", gate=blocked, human_approved=True, attempt=2)
    assert decide(approved).action == "finish"

    rejected = _state(
        stage="review",
        gate=blocked,
        human_approved=False,
        human_comment="第二段论据不成立，重写",
        attempt=0,
    )
    decision = decide(rejected)
    assert decision.action == "revise"
    assert decision.note == "第二段论据不成立，重写"
    assert "第二段论据不成立" in decision.reason


def test_done_finishes():
    assert decide(_state(stage="done")).action == "finish"


def _edge_gate(
    *, name: str = "G6", code: str = "LOW_BANDWIDTH", repair: str = "revise"
) -> GateResult:
    return GateResult(
        name=name,
        passed=False,
        blocking=True,
        repairable=True,
        repair_action=repair,
        summary="只差一个指标",
        findings=(GateFinding(code, "MAJOR", "低于阈值"),),
        edge=True,
    )


def test_edge_with_editor_consults_once():
    task = TaskView(id=uuid4(), task_type="write_content", status="SUCCEEDED")
    decision = decide(_state(gate=_edge_gate(), task=task))
    assert decision.action == "consult_editor"


def test_editor_disabled_uses_conservative_branch():
    task = TaskView(id=uuid4(), task_type="write_content", status="SUCCEEDED")
    draft = decide(_state(gate=_edge_gate(), task=task, editor_enabled=False))
    assert draft.action == "revise"
    research = decide(
        _state(
            stage="research",
            gate=_edge_gate(name="G3", code="NO_COUNTER", repair="research_more"),
            task=TaskView(id=uuid4(), task_type="deepen_topic", status="SUCCEEDED"),
            editor_enabled=False,
        )
    )
    assert research.action == "research_more"


def test_consult_limit_exhausted_asks_human():
    task = TaskView(id=uuid4(), task_type="write_content", status="SUCCEEDED")
    decision = decide(_state(gate=_edge_gate(), task=task, consult_count=2, consult_limit=2))
    assert decision.action == "ask_human"
    assert "用尽" in decision.reason


def test_multiple_findings_never_consult():
    gate = GateResult(
        name="G6",
        passed=False,
        blocking=True,
        repairable=True,
        repair_action="revise",
        findings=(
            GateFinding("ZERO_ANCHORS", "BLOCKING", "没有锚点"),
            GateFinding("LOW_BANDWIDTH", "MAJOR", "带宽偏低"),
        ),
        edge=False,
    )
    task = TaskView(id=uuid4(), task_type="write_content", status="SUCCEEDED")
    assert decide(_state(gate=gate, task=task)).action == "revise"

def test_auto_revision_no_change_advances_when_gate_is_ok():
    task = TaskView(
        id=uuid4(),
        task_type="rewrite_content",
        status="SUCCEEDED",
        output={"no_change": True, "version_number": 1},
    )
    decision = decide(_state(stage="revise", task=task))
    assert decision.action == "run_stage"
    assert "没有产生变化" in decision.reason


def test_auto_revision_no_change_asks_human_when_gate_blocks():
    task = TaskView(
        id=uuid4(),
        task_type="rewrite_content",
        status="SUCCEEDED",
        output={"no_change": True, "version_number": 1},
    )
    gate = GateResult(name="G6", passed=False, blocking=True, summary="仍无证据")
    decision = decide(_state(stage="revise", task=task, gate=gate))
    assert decision.action == "ask_human"

