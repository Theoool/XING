"""``agent.delegate``：把后台任务交给工作流执行（规范 §7 / E3）。

写工具只能是「投任务」或写 PENDING —— 这里投任务，并把 ``parent_run_id`` 写进
任务输入：子任务的 handler 建 ``agent_runs`` 时会把它挂到父 run 下
（``agent_runs.parent_run_id``），父子成本因此可以一起看。

挂在 :class:`ToolBridge` 外面而不是塞进旧注册表：``agents/`` 是冻结目录，
而这个工具是图时代的（G1 之后它是 ``graphs/tools`` 的原生成员）。
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from typing import Any

from xing.graphs.tools import ToolBridge, ToolSpec
from xing.schemas.task import TaskCreate
from xing.services import task_service

DELEGATE_TOOL = "agent.delegate"

#: 允许 Agent 委派的后台任务类型（与旧 ``write_tools.ALLOWED_TASK_TYPES`` 同一张白名单）。
ALLOWED_TASK_TYPES: frozenset[str] = frozenset(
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

DELEGATE_SPEC = ToolSpec(
    name=DELEGATE_TOOL,
    description=(
        "把一个后台任务交给工作流执行；返回 task_id 与状态。"
        "参数：task_type（白名单内的任务类型）、input（该任务的输入）。"
    ),
    side_effect="write",
    input_schema={
        "type": "object",
        "properties": {
            "task_type": {"type": "string", "description": "要执行的后台任务类型"},
            "input": {"type": "object", "description": "该任务的输入"},
        },
        "required": ["task_type"],
    },
)


def _dedup_key(run_id: Any, task_type: str, payload: dict[str, Any]) -> str:
    digest = hashlib.sha1(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str).encode()
    ).hexdigest()[:12]
    return f"agent:{run_id}:{task_type}:{digest}"


async def run_delegate(context: Any, args: dict[str, Any]) -> dict[str, Any]:
    """投一个子任务，并把父子关系写进任务输入。"""
    task_type = str(args.get("task_type") or "")
    if task_type not in ALLOWED_TASK_TYPES:
        return {
            "ok": False,
            "data": {"error": f"task_type 不允许由 Agent 委派: {task_type}"},
            "citations": [],
            "coverage": "none",
            "gaps": ["未授权的任务类型"],
            "truncated": False,
        }
    payload = dict(args.get("input") or {})
    payload.setdefault("parent_run_id", str(context.run_id))
    async with context.session() as session:
        task = await task_service.create_task(
            session,
            workspace_id=context.workspace_id,
            payload=TaskCreate(
                task_type=task_type,
                input=payload,
                dedup_key=_dedup_key(context.run_id, task_type, payload),
            ),
            created_by=getattr(context, "user_id", None),
            agent_run_id=context.run_id,
            action_kind="agent_delegate",
        )
        await session.commit()
    return {
        "ok": True,
        "data": {
            "task_id": str(task.id),
            "task_type": task.task_type,
            "status": task.status,
        },
        "citations": [{"type": "task", "id": str(task.id), "label": task.task_type}],
        "coverage": "full",
        "gaps": [],
        "truncated": False,
    }


class DelegatingToolBridge:
    """在任意 :class:`ToolBridge` 上叠一个 ``agent.delegate``（只在允许写时出现）。"""

    def __init__(self, inner: ToolBridge) -> None:
        self._inner = inner

    def specs(self, *, allow_write: bool) -> Sequence[ToolSpec]:
        specs = list(self._inner.specs(allow_write=allow_write))
        if allow_write:
            specs.append(DELEGATE_SPEC)
        return specs

    async def execute(self, context: Any, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == DELEGATE_TOOL:
            return await run_delegate(context, args)
        return await self._inner.execute(context, name, args)


__all__ = [
    "ALLOWED_TASK_TYPES",
    "DELEGATE_SPEC",
    "DELEGATE_TOOL",
    "DelegatingToolBridge",
    "run_delegate",
]
