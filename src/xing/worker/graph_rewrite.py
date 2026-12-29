"""B 泳道产线单发图的 worker handler（C1）。

每个 handler 只做三件事：调用既有取数/落库 helper 准备输入 → ``invoke_graph``
→ 复用既有业务 helper 落结果。节点本身不碰 DB；G1 收口后这些
图的 handler 直接注册，不再走配置开关。
"""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

import structlog

from xing.content.evidence import strip_citation_markers
from xing.core.errors import NonRetryableError
from xing.graphs.rewriter import AGENT_NAME as REWRITER_AGENT
from xing.graphs.rewriter import GRAPH as REWRITER_GRAPH
from xing.graphs.runtime import invoke_graph
from xing.prompts.formats import format_block
from xing.schemas.rewrite import RewriteDraft
from xing.worker import graph_rewrite_support as legacy_rewriter
from xing.worker.context import TaskContext
from xing.worker.handlers import graph_handler

log = structlog.get_logger(__name__)


@graph_handler("rewrite_segment")
async def handle_rewrite_segment(task: TaskContext) -> dict[str, Any]:
    content_id = legacy_rewriter._uuid(task.input.get("content_id"))
    if content_id is None:
        raise NonRetryableError("rewrite_segment 需要 input.content_id", code="MISSING_CONTENT")
    base_version = legacy_rewriter._int(task.input.get("base_version"))
    index = legacy_rewriter._int(task.input.get("segment_index"))
    expect_hash = str(task.input.get("segment_hash") or "").strip() or None
    instruction = str(task.input.get("instruction") or "").strip()
    if not instruction:
        raise NonRetryableError(
            "rewrite_segment 需要 input.instruction", code="MISSING_INSTRUCTION"
        )
    reused = await legacy_rewriter._existing_rewrite(
        task, content_id=content_id, segment_index=index
    )
    if reused is not None:
        return reused
    version, content_type = await legacy_rewriter._load_snapshot(
        task, content_id=content_id, version_number=base_version
    )
    parsed = legacy_rewriter._split(body=version.body, content_id=content_id)
    if not 0 <= index < len(parsed):
        raise NonRetryableError(f"段落下标越界: {index} / {len(parsed)}", code="SEGMENT_NOT_FOUND")
    target = parsed[index]
    if expect_hash is not None and target.hash != expect_hash:
        raise NonRetryableError(
            f"段落已变化（期望 {expect_hash}，实际 {target.hash}）", code="SEGMENT_DRIFT"
        )
    actor_id = await legacy_rewriter._resolve_actor(task)
    style = await legacy_rewriter._style_block(task, content_type)
    shape = await legacy_rewriter._voice_shape(task, content_type)
    brief = legacy_rewriter._brief_of(version)
    out = await invoke_graph(
        REWRITER_GRAPH,
        task,
        agent_name=REWRITER_AGENT,
        input={
            "mode": "segment",
            "position": f"第 {index + 1} / {len(parsed)} 段",
            "instruction": instruction,
            "brief": brief.model_dump_json() if brief else "",
            "style": style,
            "format_rules": format_block(content_type, shape=shape),
            "evidence": "",
            "body": target.text,
        },
        goal=f"改写第 {index + 1} 段：{instruction}"[:500],
        max_steps=2,
        max_cost=legacy_rewriter._decimal(task.input.get("max_cost"), "0.3"),
    )
    draft = RewriteDraft.model_validate(out["draft"])
    text = strip_citation_markers(draft.body).strip()
    merged = legacy_rewriter._merge(
        body=version.body, index=index, text=text, expect_hash=target.hash
    )
    if merged == version.body:
        raise NonRetryableError("改写结果与原文相同，没有产生新版本", code="NO_CHANGE")
    run_id = UUID(str(out["run_id"]))
    version_number = await legacy_rewriter._save_version(
        task,
        content_id=content_id,
        body=merged,
        actor_id=actor_id,
        run_id=run_id,
        index=index,
        instruction=instruction,
        previous=version,
    )
    await legacy_rewriter._capture_rewrite_style(
        task,
        content_id=content_id,
        actor_id=actor_id,
        base_version=int(version.version_number),
        new_version=version_number,
    )
    await legacy_rewriter._note_in_conversation(
        task,
        content_id=content_id,
        version_number=version_number,
        index=index,
        text=text,
        ordinal=legacy_rewriter._ordinal_of(parsed, index),
    )
    return {
        "content_id": str(content_id),
        "version_number": version_number,
        "segment_index": index,
        "run_id": str(run_id),
    }


@graph_handler("rewrite_content")
async def handle_rewrite_content(task: TaskContext) -> dict[str, Any]:
    content_id = legacy_rewriter._uuid(task.input.get("content_id"))
    if content_id is None:
        raise NonRetryableError("rewrite_content 需要 input.content_id", code="MISSING_CONTENT")
    base_version = legacy_rewriter._int(task.input.get("base_version"))
    instruction = str(task.input.get("instruction") or "").strip()
    if not instruction:
        raise NonRetryableError(
            "rewrite_content 需要 input.instruction", code="MISSING_INSTRUCTION"
        )
    reused = await legacy_rewriter._existing_rewrite(
        task, content_id=content_id, segment_index=None
    )
    if reused is not None:
        return reused
    version, content_type = await legacy_rewriter._load_snapshot(
        task, content_id=content_id, version_number=base_version
    )
    if not version.body.strip():
        raise NonRetryableError("正文是空的，没有可改的内容", code="EMPTY_BODY")
    brief = legacy_rewriter._brief_of(version)
    evidence = await legacy_rewriter._citable_evidence(task, content_id=content_id)
    actor_id = await legacy_rewriter._resolve_actor(task)
    shape = await legacy_rewriter._voice_shape(task, content_type)
    out = await invoke_graph(
        REWRITER_GRAPH,
        task,
        agent_name=REWRITER_AGENT,
        input={
            "mode": "content",
            "position": "整篇",
            "instruction": instruction,
            "brief": brief.model_dump_json() if brief else "",
            "style": await legacy_rewriter._style_block(task, content_type),
            "format_rules": format_block(content_type, shape=shape),
            "evidence": json.dumps(evidence, ensure_ascii=False, default=str)[:4000],
            "body": version.body,
        },
        goal=f"整篇改写：{instruction}"[:500],
        max_steps=2,
        max_cost=legacy_rewriter._decimal(task.input.get("max_cost"), "1.0"),
    )
    draft = RewriteDraft.model_validate(out["draft"])
    rewritten = strip_citation_markers(draft.body).strip()
    if rewritten == version.body.strip():
        if task.input.get("auto_revision"):
            return {
                "content_id": str(content_id),
                "version_number": int(version.version_number),
                "changed": False,
                "no_change": True,
                "reason": "本轮修订未产生变化",
                "run_id": str(out["run_id"]),
            }
        raise NonRetryableError("改写结果与原文相同，没有产生新版本", code="NO_CHANGE")
    run_id = UUID(str(out["run_id"]))
    version_number = await legacy_rewriter._save_revised(
        task,
        content_id=content_id,
        body=rewritten,
        actor_id=actor_id,
        run_id=run_id,
        instruction=instruction,
        previous=version,
        content_type=content_type,
    )
    await legacy_rewriter._capture_rewrite_style(
        task,
        content_id=content_id,
        actor_id=actor_id,
        base_version=int(version.version_number),
        new_version=version_number,
    )
    await legacy_rewriter._note_in_conversation(
        task, content_id=content_id, version_number=version_number, index=None, text=rewritten
    )
    return {"content_id": str(content_id), "version_number": version_number, "run_id": str(run_id)}
