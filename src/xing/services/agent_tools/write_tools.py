"""Write tools: agents request work; they never write business tables directly.

Every write becomes a task. Deduplication, retries, leases, budgets and audit
are inherited from the existing queue.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from xing.schemas.knowledge import TopicKnowledgeCreate
from xing.schemas.task import TaskCreate
from xing.services import task_service, topic_knowledge_service
from xing.services.agent_tools.registry import AgentToolContext, ToolResult, agent_tool

#: Only internal production tasks. Publishing/external writes stay behind
#: approvals and are intentionally not exposed to the agent yet.
ALLOWED_TASK_TYPES = frozenset(
    {
        "plan_content",
        "research_topic",
        "expand_topics",
        "check_opinion",
        "score_topics",
        "deepen_topic",
        "write_content",
        "rewrite_content",
        "rewrite_segment",
        "humanize_content",
        "review_content",
        "generate_brief",
        "write_article_brief",
        "write_article_draft",
        "write_variant",
        "mine_signals",
        "generate_ideas",
        "run_recipe",
    }
)


def _dedup_key(ctx: AgentToolContext, task_type: str, payload: dict[str, Any]) -> str:
    digest = hashlib.sha1(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str).encode()
    ).hexdigest()[:12]
    return f"agent:{ctx.run_id}:{task_type}:{digest}"


@agent_tool(
    "task.create",
    description="创建一个后台任务。参数：task_type（白名单内）、input、priority。",
    side_effect="write",
    input_schema={
        "type": "object",
        "properties": {
            "task_type": {"type": "string"},
            "input": {"type": "object"},
            "priority": {"type": "integer"},
        },
        "required": ["task_type"],
    },
)
async def create_task(ctx: AgentToolContext, args: dict[str, Any]) -> ToolResult:
    task_type = str(args.get("task_type") or "")
    if task_type not in ALLOWED_TASK_TYPES:
        return ToolResult(
            ok=False,
            data={"error": f"task_type 不允许由 Agent 创建: {task_type}"},
            coverage="none",
            gaps=["未授权的任务类型"],
        )
    payload = args.get("input") or {}
    task = await task_service.create_task(
        ctx.session,
        workspace_id=ctx.workspace_id,
        payload=TaskCreate(
            task_type=task_type,
            input=payload,
            priority=int(args.get("priority") or 0),
            dedup_key=_dedup_key(ctx, task_type, payload),
        ),
        created_by=ctx.user_id,
        agent_run_id=ctx.run_id,
        action_kind="agent_task_create",
    )
    return ToolResult(
        ok=True,
        data=task.model_dump(mode="json"),
        citations=[{"type": "task", "id": str(task.id), "label": task.task_type}],
    )


@agent_tool(
    "knowledge.link",
    description=(
        "把一条知识挂到选题上（SUPPORTS / CONTRASTS / CONTEXT / SOURCE）。"
        "参数：topic_id、item_id、relation、weight（0~1）、note。写入是 PENDING，"
        "等人确认；重复挂同一关系只更新权重与备注。"
    ),
    side_effect="write",
    input_schema={
        "type": "object",
        "properties": {
            "topic_id": {"type": "string"},
            "item_id": {"type": "string"},
            "relation": {
                "type": "string",
                "enum": ["SUPPORTS", "CONTRASTS", "CONTEXT", "SOURCE"],
            },
            "weight": {"type": "number", "minimum": 0, "maximum": 1},
            "note": {"type": "string"},
        },
        "required": ["topic_id", "item_id"],
    },
)
async def link_knowledge(ctx: AgentToolContext, args: dict[str, Any]) -> ToolResult:
    from uuid import UUID

    payload = TopicKnowledgeCreate(
        item_id=UUID(str(args["item_id"])),
        relation=str(args.get("relation") or "SUPPORTS"),  # type: ignore[arg-type]
        weight=float(args.get("weight", 1.0)),
        note=args.get("note"),
    )
    link = await topic_knowledge_service.link(
        ctx.session,
        workspace_id=ctx.workspace_id,
        topic_id=UUID(str(args["topic_id"])),
        payload=payload,
        created_by=ctx.user_id,
    )
    return ToolResult(
        ok=True,
        data=link.model_dump(mode="json"),
        citations=[
            {
                "type": "knowledge_item",
                "id": str(link.item_id),
                "label": str(link.item_title or "")[:80],
            }
        ],
    )


@agent_tool(
    "task.retry",
    description="重试一个失败或已取消的任务。参数：task_id、reason。",
    side_effect="write",
    input_schema={
        "type": "object",
        "properties": {
            "task_id": {"type": "string"},
            "reason": {"type": "string"},
        },
        "required": ["task_id"],
    },
)
async def retry_task(ctx: AgentToolContext, args: dict[str, Any]) -> ToolResult:
    from uuid import UUID

    task = await task_service.retry_task(
        ctx.session,
        workspace_id=ctx.workspace_id,
        task_id=UUID(str(args["task_id"])),
        user_id=ctx.user_id,
        reason=str(args.get("reason") or "agent retry"),
    )
    return ToolResult(
        ok=True,
        data=task.model_dump(mode="json"),
        citations=[{"type": "task", "id": str(task.id), "label": task.task_type}],
    )


@agent_tool(
    "task.cancel",
    description="取消一个排队或执行中的任务。参数：task_id、reason。",
    side_effect="write",
    input_schema={
        "type": "object",
        "properties": {
            "task_id": {"type": "string"},
            "reason": {"type": "string"},
        },
        "required": ["task_id"],
    },
)
async def cancel_task(ctx: AgentToolContext, args: dict[str, Any]) -> ToolResult:
    from uuid import UUID

    task = await task_service.cancel_task(
        ctx.session,
        workspace_id=ctx.workspace_id,
        task_id=UUID(str(args["task_id"])),
        reason=str(args.get("reason") or "agent cancel"),
    )
    return ToolResult(
        ok=True,
        data=task.model_dump(mode="json"),
        citations=[{"type": "task", "id": str(task.id), "label": task.task_type}],
    )


__all__ = [
    "ALLOWED_TASK_TYPES",
    "cancel_task",
    "create_task",
    "link_knowledge",
    "retry_task",
]
