"""Managing Editor：受限判断的边界（consult 的降级语义）。

模型调用走 ``graphs/managing_editor.py`` 的单节点图；这里把 ``invoke_graph`` 换成
脚本化的假函数，只测 consult 自己的「合法 / 越权 / 失败 / 超时 / 预算」分支。
节点本身见 ``tests/graphs/test_managing_editor.py``。
"""

from __future__ import annotations

import asyncio
from decimal import Decimal
from uuid import UUID, uuid4

from xing.editorial import managing_editor
from xing.editorial.managing_editor import EditorChoice, EditorVerdict, build_prompt, consult
from xing.editorial.state import GateFinding, GateResult
from xing.llm.ledger import BudgetExceeded


def _gate(**kwargs) -> GateResult:
    base = dict(
        name="G6",
        passed=False,
        blocking=True,
        repairable=True,
        repair_action="revise",
        summary="证据带宽偏低",
        findings=(GateFinding("LOW_BANDWIDTH", "MAJOR", "带宽 8% 低于 15%"),),
        edge=True,
    )
    base.update(kwargs)
    return GateResult(**base)


def _patch_graph(
    monkeypatch, *, choice=None, error: Exception | None = None, delay: float = 0.0
) -> dict[str, object]:
    calls: dict[str, object] = {"calls": 0}

    async def fake_invoke_graph(graph, task=None, **kwargs):
        calls["calls"] = int(calls["calls"]) + 1
        for key in ("agent_name", "goal", "max_steps", "max_cost", "input", "workspace_id"):
            calls[key] = kwargs.get(key)
        if delay:
            await asyncio.sleep(delay)
        if error is not None:
            raise error
        payload = (
            choice.model_dump() if choice is not None else {"action": "ask_human", "reason": ""}
        )
        return {"choice": payload, "run_id": str(uuid4())}

    monkeypatch.setattr(managing_editor, "invoke_graph", fake_invoke_graph)
    return calls


async def _run_consult(**overrides) -> EditorVerdict:
    params = dict(
        workspace_id=uuid4(),
        editorial_run_id=uuid4(),
        stage="draft",
        gate=_gate(),
        attempt=0,
        max_rounds=2,
        allowed=("revise", "ask_human"),
    )
    params.update(overrides)
    return await consult(**params)


async def test_legal_action_is_accepted(monkeypatch):
    calls = _patch_graph(
        monkeypatch, choice=EditorChoice(action="revise", reason="补引证即可")
    )
    verdict = await _run_consult()
    assert verdict.action == "revise"
    assert verdict.consulted is True
    assert verdict.degraded is False
    assert calls["agent_name"] == "managing_editor"
    assert calls["max_steps"] == 1
    assert calls["max_cost"] == Decimal("0.10")
    assert isinstance(calls["workspace_id"], UUID)


async def test_action_outside_allowed_is_rejected(monkeypatch):
    _patch_graph(monkeypatch, choice=EditorChoice(action="finish", reason="我觉得可以"))
    verdict = await _run_consult()
    assert verdict.action == "ask_human"
    assert verdict.degraded is True


async def test_parse_failure_degrades(monkeypatch):
    _patch_graph(monkeypatch, error=ValueError("bad json"))
    verdict = await _run_consult()
    assert verdict.action == "ask_human"
    assert verdict.degraded is True


async def test_timeout_degrades(monkeypatch):
    _patch_graph(monkeypatch, choice=EditorChoice(action="revise", reason=""), delay=0.5)
    monkeypatch.setattr(managing_editor, "CONSULT_TIMEOUT_SECONDS", 0.01)
    verdict = await _run_consult()
    assert verdict.action == "ask_human"
    assert verdict.degraded is True


async def test_budget_exceeded_degrades(monkeypatch):
    _patch_graph(monkeypatch, error=BudgetExceeded("budget"))
    verdict = await _run_consult()
    assert verdict.action == "ask_human"
    assert verdict.degraded is True


async def test_no_allowed_actions_skips_model(monkeypatch):
    calls = _patch_graph(monkeypatch, choice=EditorChoice(action="revise", reason=""))
    verdict = await _run_consult(allowed=())
    assert verdict.action == "ask_human"
    assert verdict.consulted is False
    assert calls["calls"] == 0


def test_prompt_carries_gate_and_options_only():
    prompt = build_prompt(
        stage="draft",
        gate=_gate(),
        attempt=1,
        max_rounds=2,
        allowed=("revise", "ask_human"),
    )
    assert "LOW_BANDWIDTH" in prompt
    assert "revise、ask_human" in prompt
    assert "1/2" in prompt
    # 不注入正文：输入只有阶段、门禁、findings、轮次与候选动作。
    assert "正文" not in prompt
