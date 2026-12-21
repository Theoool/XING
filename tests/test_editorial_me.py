"""Managing Editor：受限判断的边界。"""

from __future__ import annotations

import asyncio
from decimal import Decimal
from uuid import uuid4

from xing.editorial import managing_editor
from xing.editorial.managing_editor import EditorChoice, EditorVerdict, build_prompt, consult
from xing.editorial.state import GateFinding, GateResult
from xing.llm.legacy_runtime import BudgetExceeded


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


def _patch_runtime(monkeypatch, *, choice=None, error: Exception | None = None):
    calls: dict[str, object] = {"closed": None, "finished": None}

    async def start_run(spec):
        calls["goal"] = spec.goal
        calls["max_steps"] = spec.max_steps
        calls["max_cost"] = spec.max_cost
        return uuid4()

    async def begin_step(run_id):
        return 1

    async def call_structured(run_id, **kwargs):
        calls["schema"] = kwargs.get("schema")
        calls["purpose"] = kwargs.get("purpose")
        if error is not None:
            raise error
        return choice

    async def finish_run(run_id, output=None, **kwargs):
        calls["finished"] = output

    async def close_run_safely(run_id, exc):
        calls["closed"] = exc

    monkeypatch.setattr(managing_editor.runtime, "start_run", start_run)
    monkeypatch.setattr(managing_editor.runtime, "begin_step", begin_step)
    monkeypatch.setattr(managing_editor.runtime, "call_structured", call_structured)
    monkeypatch.setattr(managing_editor.runtime, "finish_run", finish_run)
    monkeypatch.setattr(managing_editor.runtime, "close_run_safely", close_run_safely)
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
    calls = _patch_runtime(monkeypatch, choice=EditorChoice(action="revise", reason="补引证即可"))
    verdict = await _run_consult()
    assert verdict.action == "revise"
    assert verdict.consulted is True
    assert verdict.degraded is False
    assert calls["max_steps"] == 1
    assert calls["max_cost"] == Decimal("0.10")
    assert calls["finished"]["accepted"] is True


async def test_action_outside_allowed_is_rejected(monkeypatch):
    calls = _patch_runtime(monkeypatch, choice=EditorChoice(action="finish", reason="我觉得可以"))
    verdict = await _run_consult()
    assert verdict.action == "ask_human"
    assert verdict.degraded is True
    assert calls["finished"]["accepted"] is False


async def test_parse_failure_degrades(monkeypatch):
    calls = _patch_runtime(monkeypatch, error=ValueError("bad json"))
    verdict = await _run_consult()
    assert verdict.action == "ask_human"
    assert verdict.degraded is True
    assert isinstance(calls["closed"], ValueError)


async def test_timeout_degrades(monkeypatch):
    async def slow(run_id, **kwargs):
        await asyncio.sleep(0.5)

    calls = _patch_runtime(monkeypatch, choice=EditorChoice(action="revise", reason=""))
    monkeypatch.setattr(managing_editor.runtime, "call_structured", slow)
    monkeypatch.setattr(managing_editor, "CONSULT_TIMEOUT_SECONDS", 0.01)
    verdict = await _run_consult()
    assert verdict.action == "ask_human"
    assert calls["closed"] is not None


async def test_budget_exceeded_degrades(monkeypatch):
    calls = _patch_runtime(monkeypatch, error=BudgetExceeded("budget"))
    verdict = await _run_consult()
    assert verdict.action == "ask_human"
    assert calls["closed"] is not None


async def test_no_allowed_actions_skips_model(monkeypatch):
    calls = _patch_runtime(monkeypatch, choice=EditorChoice(action="revise", reason=""))
    verdict = await _run_consult(allowed=())
    assert verdict.action == "ask_human"
    assert verdict.consulted is False
    assert "goal" not in calls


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
