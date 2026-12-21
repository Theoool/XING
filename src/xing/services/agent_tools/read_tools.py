"""Read-only internal tools.

Every tool returns data plus citations and a coverage hint. The harness (not
the model) decides whether a citation-free answer is acceptable.
"""

from __future__ import annotations

import asyncio
import json
from datetime import date, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import select

from xing.core.authz import Perm, has_permission
from xing.db.worker import WorkerSession
from xing.models.content import Approval
from xing.models.core import WorkspaceMember
from xing.models.profile import IpProfile
from xing.models.task import Task, TaskStatus
from xing.retrieval import content as content_retrieval
from xing.retrieval import service as retrieval
from xing.schemas.memory import MemorySearchIn
from xing.services import (
    activity_service,
    analytics_service,
    context_service,
    memory_service,
    topic_knowledge_service,
)
from xing.services.agent_tools.registry import AgentToolContext, ToolResult, agent_tool


@agent_tool(
    "system.read_state",
    description="读取当前工作区状态：任务数、待审批、今日活动数。",
    input_schema={"type": "object", "properties": {}},
)
async def read_state(ctx: AgentToolContext, _args: dict[str, Any]) -> ToolResult:
    state = await context_service.system_state(
        ctx.session, workspace_id=ctx.workspace_id, user_id=ctx.user_id
    )
    return ToolResult(ok=True, data=state)


@agent_tool(
    "activity.read",
    description="读取活动时间线。参数：from/to ISO 时间、sources 列表、min_importance、limit。",
    input_schema={
        "type": "object",
        "properties": {
            "from": {"type": "string"},
            "to": {"type": "string"},
            "sources": {"type": "array", "items": {"type": "string"}},
            "min_importance": {"type": "integer", "minimum": 1, "maximum": 5},
            "limit": {"type": "integer", "minimum": 1, "maximum": 100},
        },
    },
)
async def read_activity(ctx: AgentToolContext, args: dict[str, Any]) -> ToolResult:
    start = datetime.fromisoformat(args["from"]) if args.get("from") else None
    end = datetime.fromisoformat(args["to"]) if args.get("to") else None
    limit = int(args.get("limit") or 50)
    rows = await activity_service.timeline(
        ctx.session,
        workspace_id=ctx.workspace_id,
        user_id=ctx.user_id,
        start=start,
        end=end,
        sources=args.get("sources"),
        min_importance=int(args.get("min_importance") or 2),
        limit=limit,
    )
    citations = [{"type": "activity", "id": str(row.id), "label": row.event_type} for row in rows]
    return ToolResult(
        ok=True,
        data=[row.model_dump(mode="json") for row in rows],
        citations=citations,
        coverage="partial" if len(rows) >= limit else "full",
        gaps=["可能还有更多活动"] if len(rows) >= limit else [],
    )


@agent_tool(
    "task.list",
    description="列出任务。参数：status 列表、task_type、limit。",
    input_schema={
        "type": "object",
        "properties": {
            "status": {"type": "array", "items": {"type": "string"}},
            "task_type": {"type": "string"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 100},
        },
    },
)
async def list_tasks(ctx: AgentToolContext, args: dict[str, Any]) -> ToolResult:
    stmt = select(Task).where(Task.workspace_id == ctx.workspace_id)
    statuses = args.get("status") or ["READY", "RUNNING", "FAILED"]
    stmt = stmt.where(Task.status.in_(statuses))
    if args.get("task_type"):
        stmt = stmt.where(Task.task_type == args["task_type"])
    limit = int(args.get("limit") or 30)
    rows = (
        (await ctx.session.execute(stmt.order_by(Task.updated_at.desc()).limit(limit)))
        .scalars()
        .all()
    )
    data = [
        {
            "id": str(row.id),
            "task_type": row.task_type,
            "status": row.status,
            "error": row.error,
            "created_at": row.created_at.isoformat(),
            "updated_at": row.updated_at.isoformat(),
        }
        for row in rows
    ]
    gaps = ["任务列表可能被截断"] if len(rows) >= limit else []
    return ToolResult(
        ok=True,
        data=data,
        citations=[{"type": "task", "id": str(row.id), "label": row.task_type} for row in rows],
        coverage="partial" if gaps else "full",
        gaps=gaps,
    )


#: ``task.wait`` 的上限。等待**不占决策步**，所以它能长；但不能无限 ——
#: 一次工具调用把请求挂住十分钟，前端就只能看到一个「正在思考」。
MAX_WAIT_SECONDS = 120
DEFAULT_WAIT_SECONDS = 60

#: 产出超过这个字符数就只带预览。``execute_tool`` 的 ``MAX_RESULT_CHARS``
#: 是 8000，超了会把整个 ``data`` 换成 ``{"preview": ...}`` —— 结构全丢，
#: 模型不知道哪些键还在。所以在工具内先裁，并明说裁了。
_MAX_OUTPUT_CHARS = 6000


@agent_tool(
    "task.wait",
    description=(
        "等一个任务跑完，返回终态与产出。参数：task_id、timeout_seconds"
        "（默认 60，上限 120）、poll_ms（默认 1000）。超时不算失败：返回 "
        "partial 与当前状态，可以再等一次。"
    ),
    input_schema={
        "type": "object",
        "properties": {
            "task_id": {"type": "string"},
            "timeout_seconds": {"type": "integer", "minimum": 1, "maximum": MAX_WAIT_SECONDS},
            "poll_ms": {"type": "integer", "minimum": 200, "maximum": 5000},
        },
        "required": ["task_id"],
    },
)
async def wait_task(ctx: AgentToolContext, args: dict[str, Any]) -> ToolResult:
    """等任务结束，而不是反复 ``task.list`` 轮询。

    这个工具存在的理由只有一个：**等待不该烧决策步**。``MAX_READ_CALLS_PER_STEP``
    是 2、``max_steps`` 是 6 —— 深入一道选题要一两分钟，靠模型每步查一次
    ``task.list``，十二次调用全花在「还没好」上，真正要用的工具一次都调不到。
    有了它，一次调用换一次真实等待，步数留给决策。

    刻意不做的事：不取消、不重试、不建任务。它只读。

    用独立的 ``WorkerSession`` 轮询而不是 ``ctx.session``：后者是请求会话，
    在里面睡一分钟等于让数据库连接长期处于 ``idle in transaction``。每轮一个
    短会话，查询也照常按 ``workspace_id`` 过滤 —— 绕过 RLS 不等于绕过租户。
    """
    raw_id = str(args.get("task_id") or "").strip()
    try:
        task_id = UUID(raw_id)
    except ValueError:
        return ToolResult(
            ok=False,
            data={"error": f"不是合法的任务 id：{raw_id}"},
            coverage="none",
            gaps=["task_id 格式不对"],
        )

    timeout = min(int(args.get("timeout_seconds") or DEFAULT_WAIT_SECONDS), MAX_WAIT_SECONDS)
    poll = max(int(args.get("poll_ms") or 1000), 200) / 1000
    deadline = asyncio.get_running_loop().time() + timeout
    waited = 0.0

    while True:
        snapshot = await _task_snapshot(ctx.workspace_id, task_id)
        if snapshot is None:
            return ToolResult(
                ok=False,
                data={"error": "任务不存在或不属于当前工作区", "task_id": raw_id},
                coverage="none",
                gaps=["读不到这个任务"],
            )

        status = str(snapshot["status"])
        if status in _TERMINAL:
            return _task_result(snapshot, waited=waited, timed_out=False)

        # WAITING 是「等人」，不是「等机器」。再等下去它也不会自己动，
        # 而且人此刻正在等它回话 —— 所以立刻返回，把「该你点了」说清楚。
        if status == TaskStatus.WAITING:
            return ToolResult(
                ok=True,
                data={**snapshot, "waited_seconds": round(waited, 1), "timed_out": False},
                citations=[{"type": "task", "id": raw_id, "label": str(snapshot["task_type"])}],
                coverage="partial",
                gaps=["任务在等人工审批，继续等不会推进"],
            )

        remaining = deadline - asyncio.get_running_loop().time()
        if remaining <= 0:
            return _task_result(snapshot, waited=waited, timed_out=True)

        step = min(poll, remaining)
        await asyncio.sleep(step)
        waited += step


#: 终态。与 ``TaskStatus`` 的注释一致：这三个不会再变。
_TERMINAL = (TaskStatus.SUCCEEDED, TaskStatus.FAILED, TaskStatus.CANCELLED)


async def _task_snapshot(workspace_id: UUID, task_id: UUID) -> dict[str, Any] | None:
    """一次短查询拿一个快照。每轮新会话，避免长事务与身份映射里的旧对象。"""
    async with WorkerSession() as session:
        row = (
            await session.execute(
                select(
                    Task.id,
                    Task.task_type,
                    Task.status,
                    Task.output,
                    Task.error,
                    Task.retry_count,
                    Task.max_retries,
                    Task.created_at,
                    Task.completed_at,
                ).where(Task.id == task_id, Task.workspace_id == workspace_id)
            )
        ).first()
    if row is None:
        return None
    return {
        "id": str(row.id),
        "task_type": row.task_type,
        "status": row.status,
        "retry_count": row.retry_count,
        "max_retries": row.max_retries,
        "created_at": row.created_at.isoformat(),
        # 终态才有 completed_at；RUNNING 时是 None，不能当「已结束」读。
        "completed_at": row.completed_at.isoformat() if row.completed_at else None,
        "error": row.error,
        "output": row.output,
    }


def _task_result(snapshot: dict[str, Any], *, waited: float, timed_out: bool) -> ToolResult:
    """把快照变成工具结果。产出过大时只带预览并说清楚。"""
    data = dict(snapshot)
    data["waited_seconds"] = round(waited, 1)
    data["timed_out"] = timed_out

    gaps: list[str] = []
    output = data.get("output")
    if output is not None:
        encoded = json.dumps(output, ensure_ascii=False, default=str)
        if len(encoded) > _MAX_OUTPUT_CHARS:
            data["output_keys"] = sorted(output) if isinstance(output, dict) else None
            data["output"] = encoded[:_MAX_OUTPUT_CHARS]
            data["output_truncated_chars"] = len(encoded)
            gaps.append(f"产出 {len(encoded)} 字符，只带了前 {_MAX_OUTPUT_CHARS} 字符")

    if timed_out:
        gaps.append(f"任务仍在 {snapshot['status']}，等待已超时")
    if snapshot["status"] == TaskStatus.FAILED:
        gaps.append("任务失败，错误见 error")

    citations = [{"type": "task", "id": str(snapshot["id"]), "label": str(snapshot["task_type"])}]
    return ToolResult(
        ok=True,
        data=data,
        citations=citations,
        # 有 gap 就等于「拿到的不是全部」：超时、产出被裁、任务失败。
        coverage="partial" if gaps else "full",
        gaps=gaps,
    )


@agent_tool(
    "approval.list",
    description="列出审批。参数：status（默认 PENDING）、limit。",
    input_schema={
        "type": "object",
        "properties": {
            "status": {"type": "string"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 100},
        },
    },
)
async def list_approvals(ctx: AgentToolContext, args: dict[str, Any]) -> ToolResult:
    status = str(args.get("status") or "PENDING")
    limit = int(args.get("limit") or 30)
    rows = (
        (
            await ctx.session.execute(
                select(Approval)
                .where(
                    Approval.workspace_id == ctx.workspace_id,
                    Approval.status == status,
                )
                .order_by(Approval.created_at.desc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    gaps = ["审批列表可能被截断"] if len(rows) >= limit else []
    return ToolResult(
        ok=True,
        data=[
            {
                "id": str(row.id),
                "content_id": str(row.content_id),
                "stage": row.stage,
                "status": row.status,
                "created_at": row.created_at.isoformat(),
            }
            for row in rows
        ],
        citations=[{"type": "approval", "id": str(row.id), "label": row.stage} for row in rows],
        coverage="partial" if gaps else "full",
        gaps=gaps,
    )


@agent_tool(
    "memory.recall",
    description="按语义和关键词召回长期记忆。参数：query、limit、kinds。",
    input_schema={
        "type": "object",
        "properties": {
            "query": {"type": "string"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 20},
            "kinds": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["query"],
    },
)
async def recall_memory(ctx: AgentToolContext, args: dict[str, Any]) -> ToolResult:
    limit = int(args.get("limit") or 6)
    hits = await memory_service.recall(
        ctx.session,
        workspace_id=ctx.workspace_id,
        user_id=ctx.user_id,
        payload=MemorySearchIn(
            query=str(args["query"]),
            limit=limit,
            kinds=args.get("kinds") or [],
        ),
    )
    gaps: list[str] = []
    if not hits:
        gaps.append("没有命中记忆")
    elif len(hits) < limit:
        gaps.append(f"记忆只命中 {len(hits)} 条")
    return ToolResult(
        ok=True,
        data=[hit.model_dump(mode="json") for hit in hits],
        citations=[
            {"type": "memory", "id": str(hit.memory.id), "label": hit.memory.title} for hit in hits
        ],
        coverage="none" if not hits else ("partial" if gaps else "full"),
        gaps=gaps,
    )


@agent_tool(
    "knowledge.search",
    description="检索知识库切片。参数：query、k、kinds。",
    input_schema={
        "type": "object",
        "properties": {
            "query": {"type": "string"},
            "k": {"type": "integer", "minimum": 1, "maximum": 20},
            "kinds": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["query"],
    },
)
async def search_knowledge(ctx: AgentToolContext, args: dict[str, Any]) -> ToolResult:
    k = int(args.get("k") or 8)
    hits = await retrieval.search(
        ctx.session,
        workspace_id=ctx.workspace_id,
        query=str(args["query"]),
        k=k,
        kinds=args.get("kinds"),
    )
    gaps: list[str] = []
    # 降级要说出来：只搜到关键词匹配，和「库里只有这些」是两句完全不同的话。
    degraded = retrieval.degraded_reason()
    if degraded:
        gaps.append(degraded)
    if not hits:
        gaps.append("知识库没有命中")
    elif len(hits) < k:
        gaps.append(f"知识库只命中 {len(hits)} 条")
    return ToolResult(
        ok=True,
        data=[hit.model_dump(mode="json") for hit in hits],
        citations=[
            {"type": "knowledge_chunk", "id": str(hit.chunk_id), "label": str(hit.item_id)}
            for hit in hits
        ],
        coverage="none" if not hits else ("partial" if gaps else "full"),
        gaps=gaps,
    )


#: ``topic.context`` 的预算上限。1 token ≈ 1.6 个汉字（doc §4.1）。
#: 默认 2000 token ≈ 3200 字，远低于 registry 的 8000 字符截断线 —— 证据包
#: 的结构比「尽量多塞」重要。
MAX_TOPIC_BUDGET_TOKENS = 4000
DEFAULT_TOPIC_BUDGET_TOKENS = 2000
_PACK_CHAR_CAP = 7200


def _pack_size(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False, default=str))


def _fit_pack(pack: dict[str, Any], budget_tokens: int) -> tuple[dict[str, Any], bool]:
    """按预算裁证据包，并如实报告裁过。

    裁的是列表尾部，不是整块 ``preview``：模型仍然能看见 topic / coverage /
    每类证据的前几条。``truncated`` 必须显式为真，否则它会以为自己拿全了。
    """
    data = {**pack, "coverage": dict(pack.get("coverage") or {})}
    budget_chars = max(600, min(int(budget_tokens * 1.6), _PACK_CHAR_CAP))
    truncated = False

    # 顺序：先砍最外围的已有立场，再砍证据尾部。反方证据最后砍 ——
    # 「记录反方观点」是这道选题最重要的缺省项之一。
    for key in ("existing_positions", "templates", "evidence", "contrasts"):
        while data.get(key) and _pack_size(data) > budget_chars:
            data[key] = data[key][:-1]
            truncated = True

    coverage = data["coverage"]
    coverage["evidence"] = len(data.get("evidence") or [])
    coverage["contrasts"] = len(data.get("contrasts") or [])
    coverage["truncated"] = truncated
    data["truncated"] = truncated
    return data, truncated


@agent_tool(
    "topic.context",
    description=(
        "一次取回选题证据包：选题 / 栏目 / 红线 / 支撑证据 / 反方证据 / 已有立场 / "
        "覆盖缺口。参数：topic_id、budget_tokens（默认 2000）。"
    ),
    input_schema={
        "type": "object",
        "properties": {
            "topic_id": {"type": "string"},
            "budget_tokens": {
                "type": "integer",
                "minimum": 200,
                "maximum": MAX_TOPIC_BUDGET_TOKENS,
            },
        },
        "required": ["topic_id"],
    },
)
async def topic_context(ctx: AgentToolContext, args: dict[str, Any]) -> ToolResult:
    budget = int(args.get("budget_tokens") or DEFAULT_TOPIC_BUDGET_TOKENS)
    budget = max(200, min(budget, MAX_TOPIC_BUDGET_TOKENS))
    try:
        topic_id = UUID(str(args["topic_id"]))
    except (KeyError, ValueError):
        return ToolResult(
            ok=False,
            data={"error": "topic_id 必须是 UUID"},
            coverage="none",
            gaps=["参数错误"],
        )

    pack = await topic_knowledge_service.context_pack(
        ctx.session,
        workspace_id=ctx.workspace_id,
        user_id=ctx.user_id,
        topic_id=topic_id,
        budget_tokens=budget,
    )
    data, truncated = _fit_pack(pack, budget)
    entries = [*(data.get("evidence") or []), *(data.get("contrasts") or [])]
    gaps = list((data.get("coverage") or {}).get("gaps") or [])
    if truncated:
        gaps.append("证据包按预算裁剪")
    return ToolResult(
        ok=True,
        data=data,
        citations=[
            {
                "type": "knowledge_item",
                "id": str(entry.get("item_id")),
                "label": str(
                    entry.get("title") or entry.get("item_title") or entry.get("quote", "")
                )[:80],
            }
            for entry in entries
        ],
        coverage="partial" if gaps else "full",
        gaps=gaps,
        truncated=truncated,
    )


@agent_tool(
    "content.search",
    description="检索内容资产切片。参数：query、k、asset_id。",
    input_schema={
        "type": "object",
        "properties": {
            "query": {"type": "string"},
            "k": {"type": "integer", "minimum": 1, "maximum": 20},
            "asset_id": {"type": "string"},
        },
        "required": ["query"],
    },
)
async def search_content(ctx: AgentToolContext, args: dict[str, Any]) -> ToolResult:
    asset_id = UUID(args["asset_id"]) if args.get("asset_id") else None
    k = int(args.get("k") or 8)
    hits = await content_retrieval.search_content(
        ctx.session,
        workspace_id=ctx.workspace_id,
        query=str(args["query"]),
        k=k,
        asset_id=asset_id,
    )
    gaps: list[str] = []
    if not hits:
        gaps.append("内容库没有命中")
    elif len(hits) < k:
        gaps.append(f"内容库只命中 {len(hits)} 条")
    return ToolResult(
        ok=True,
        data=[
            {
                "chunk_id": str(hit.chunk_id),
                "content_id": str(hit.content_id),
                "title": hit.title,
                "content": hit.content,
                "score": hit.score,
                "seq": hit.seq,
            }
            for hit in hits
        ],
        citations=[
            {"type": "content_chunk", "id": str(hit.chunk_id), "label": hit.title} for hit in hits
        ],
        coverage="none" if not hits else ("partial" if gaps else "full"),
        gaps=gaps,
    )


@agent_tool(
    "profile.get",
    description="读取当前工作区的 IP 画像。",
    input_schema={"type": "object", "properties": {}},
)
async def get_profile(ctx: AgentToolContext, _args: dict[str, Any]) -> ToolResult:
    profile = (
        await ctx.session.execute(
            select(IpProfile).where(IpProfile.workspace_id == ctx.workspace_id)
        )
    ).scalar_one_or_none()
    if profile is None:
        return ToolResult(ok=True, data=None, coverage="none", gaps=["尚未建立画像"])
    return ToolResult(
        ok=True,
        data={
            "display_name": profile.display_name,
            "headline": profile.headline,
            "positioning": profile.positioning,
            "target_audience": profile.target_audience,
            "audience_pain": profile.audience_pain,
            "business_goal": profile.business_goal,
        },
        citations=[
            {
                "type": "ip_profile",
                "id": str(profile.id),
                "label": profile.display_name,
            }
        ],
    )


__all__: list[str] = []


async def _role(ctx: AgentToolContext) -> str | None:
    return await ctx.session.scalar(
        select(WorkspaceMember.role).where(
            WorkspaceMember.workspace_id == ctx.workspace_id,
            WorkspaceMember.user_id == ctx.user_id,
        )
    )


@agent_tool(
    "analytics.quality",
    description="读取近 30 天质量指标。",
    input_schema={"type": "object", "properties": {}},
)
async def quality_stats(ctx: AgentToolContext, _args: dict[str, Any]) -> ToolResult:
    end = date.today()
    data = await analytics_service.quality_stats(
        ctx.session,
        workspace_id=ctx.workspace_id,
        start=end - timedelta(days=30),
        end=end,
    )
    return ToolResult(ok=True, data=data.model_dump(mode="json"))


@agent_tool(
    "analytics.cost",
    description="读取近 30 天成本指标（需要 analytics:cost 权限）。",
    input_schema={"type": "object", "properties": {}},
)
async def cost_stats(ctx: AgentToolContext, _args: dict[str, Any]) -> ToolResult:
    role = await _role(ctx)
    if not has_permission(role, Perm.ANALYTICS_COST):
        return ToolResult(
            ok=False,
            data={"error": "当前角色没有 analytics:cost 权限"},
            coverage="none",
            gaps=["权限不足"],
        )
    end = date.today()
    data = await analytics_service.cost_stats(
        ctx.session,
        workspace_id=ctx.workspace_id,
        start=end - timedelta(days=30),
        end=end,
    )
    return ToolResult(ok=True, data=data.model_dump(mode="json"))
