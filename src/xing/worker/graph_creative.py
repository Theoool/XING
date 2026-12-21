"""B 泳道洞察/知识/记忆单发图的 worker handler（C2）。

统一模式：既有 helper 准备输入 → ``invoke_graph`` → 既有校验/落库 helper 应用。
G1 收口后这些 handler 直接注册；仅当同 task_type 仍有旧 handler 时
由 get_handler 优先选旧实现。
"""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

import structlog

from xing.core.errors import NonRetryableError
from xing.creative import ideas as legacy_ideas
from xing.creative import signals as legacy_signals
from xing.graphs.idea_generator import AGENT_NAME as IDEA_AGENT
from xing.graphs.idea_generator import GRAPH as IDEA_GRAPH
from xing.graphs.runtime import invoke_graph
from xing.graphs.signal_miner import AGENT_NAME as SIGNAL_AGENT
from xing.graphs.signal_miner import GRAPH as SIGNAL_GRAPH
from xing.schemas.creative import IdeaBatch, SignalBatch
from xing.worker.context import TaskContext
from xing.worker.handlers import graph_handler

log = structlog.get_logger(__name__)


@graph_handler("mine_signals")
async def handle_mine_signals(task: TaskContext) -> dict[str, Any]:
    raw_id = task.input.get("session_id")
    if not raw_id:
        raise NonRetryableError("mine_signals 需要 input.session_id", code="INVALID_INPUT")
    session_id = UUID(str(raw_id))
    context, status, asset_ids, topic_id = await legacy_signals._load_session(
        session_id, task.workspace_id
    )
    if status not in ("MINING", "SIGNALS_READY"):
        if status == "DRAFT" and task.attempt > 1:
            await legacy_signals._resume_mining(session_id)
        else:
            raise NonRetryableError(
                f"会话当前状态是 {status}，不接受挖掘", code="SESSION_STATE_INVALID"
            )
    carry = await legacy_signals.load_handoff(task.workspace_id, topic_id)
    atoms, titles, covered = await legacy_signals._load_atoms(task.workspace_id, asset_ids)
    if topic_id is not None:
        extra_atoms, extra_titles, extra_covered = await legacy_signals._load_topic_evidence(
            task.workspace_id, topic_id
        )
        atoms.extend(extra_atoms)
        titles.update(extra_titles)
        covered.extend(item for item in extra_covered if item not in covered)
    if not atoms:
        await legacy_signals._reset_to_draft(session_id)
        raise NonRetryableError(
            "没有可用证据：先导入资产并提取原子，或先完成一次选题调研", code="NO_EVIDENCE"
        )
    prompt, truncated = legacy_signals._build_prompt(context, atoms, titles, carry=carry)
    try:
        out = await invoke_graph(
            SIGNAL_GRAPH,
            task,
            agent_name=SIGNAL_AGENT,
            input={
                "context": json.dumps(context, ensure_ascii=False),
                "atoms": prompt,
                "carry": "（已包含在材料中）",
            },
            goal=f"挖掘信号：{context['goal'][:60]}",
            max_steps=2,
            max_cost=legacy_signals.MAX_COST,
        )
        batch = SignalBatch.model_validate(out["batch"])
        kept, stats = legacy_signals.verify_signals(atoms, batch.signals)  # type: ignore[arg-type]
        if not kept:
            raise NonRetryableError(
                "模型没有产出可核验的信号；请调整方向或补充材料后重试",
                code="NO_VERIFIED_SIGNALS",
            )
        await legacy_signals._store(
            workspace_id=task.workspace_id, session_id=session_id, signals=kept
        )
    except BaseException:
        await legacy_signals._reset_to_draft(session_id)
        raise
    return {
        "session_id": str(session_id),
        "count": len(kept),
        "assets": len(covered),
        "truncated": truncated,
        "run_id": str(out["run_id"]),
        **stats,
    }


@graph_handler("generate_ideas")
async def handle_generate_ideas(task: TaskContext) -> dict[str, Any]:
    raw_id = task.input.get("session_id")
    if not raw_id:
        raise NonRetryableError("generate_ideas 需要 input.session_id", code="INVALID_INPUT")
    session_id = UUID(str(raw_id))
    from_status = str(task.input.get("from_status") or "SIGNALS_READY")
    context, status, asset_ids, topic_id = await legacy_ideas._load_session(
        session_id, task.workspace_id
    )
    if status not in ("GENERATING", "IDEAS_READY"):
        if status == from_status and task.attempt > 1:
            await legacy_ideas._resume_generating(session_id)
        else:
            raise NonRetryableError(
                f"会话当前状态是 {status}，不接受出题", code="SESSION_STATE_INVALID"
            )
    signals, titles = await legacy_ideas._load_signals(task.workspace_id, session_id)
    if not signals:
        await legacy_ideas._reset(session_id, from_status)
        raise NonRetryableError("这次会话还没有信号，先挖掘信号", code="NO_SIGNALS")
    rejected = await legacy_ideas._load_rejected(task.workspace_id, session_id)
    carry = await legacy_ideas.load_handoff(task.workspace_id, topic_id)
    prompt = legacy_ideas._build_prompt(context, signals, titles, rejected, carry=carry)
    try:
        out = await invoke_graph(
            IDEA_GRAPH,
            task,
            agent_name=IDEA_AGENT,
            input={
                "context": json.dumps(context, ensure_ascii=False),
                "signals": prompt,
                "rejected": json.dumps(rejected, ensure_ascii=False)[:4000],
                "carry": "（已包含在材料中）",
            },
            goal=f"出题：{context['goal'][:60]}",
            max_steps=3,
            max_cost=legacy_ideas.MAX_COST,
        )
        batch = IdeaBatch.model_validate(out["batch"])
        kept, stats = legacy_ideas.verify_ideas(signals, batch.ideas)  # type: ignore[arg-type]
        if not kept:
            raise NonRetryableError(
                "没有一条创意通过机检（字段不全、引文对不上或全是主题复述）",
                code="NO_VALID_IDEAS",
            )
        run_id = UUID(str(out["run_id"]))
        kept, dedup_stats = await legacy_ideas._score_and_dedup(
            run_id, task.workspace_id, session_id, kept
        )
        if not kept:
            raise NonRetryableError(
                "这一批创意和近 90 天的旧创意几乎一样，没有可入库的新题",
                code="ALL_DUPLICATE",
            )
        await legacy_ideas._store(workspace_id=task.workspace_id, session_id=session_id, ideas=kept)
    except BaseException:
        await legacy_ideas._reset(session_id, from_status)
        raise
    return {
        "session_id": str(session_id),
        "count": len(kept),
        "signals": len(signals),
        "assets": len(asset_ids),
        "top_fit": max(idea.fit_score for idea in kept),
        "run_id": str(out["run_id"]),
        **stats,
        **dedup_stats,
    }
