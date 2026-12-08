"""Read-only internal tools.

Every tool returns data plus citations and a coverage hint. The harness (not
the model) decides whether a citation-free answer is acceptable.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import select

from xing.agents.tools.registry import AgentToolContext, ToolResult, agent_tool
from xing.core.authz import Perm, has_permission
from xing.models.content import Approval
from xing.models.core import WorkspaceMember
from xing.models.profile import IpProfile
from xing.models.task import Task
from xing.retrieval import content as content_retrieval
from xing.retrieval import service as retrieval
from xing.schemas.memory import MemorySearchIn
from xing.services import activity_service, analytics_service, context_service, memory_service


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
    citations = [
        {"type": "activity", "id": str(row.id), "label": row.event_type} for row in rows
    ]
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
    return ToolResult(
        ok=True,
        data=data,
        citations=[
            {"type": "task", "id": str(row.id), "label": row.task_type} for row in rows
        ],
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
        citations=[
            {"type": "approval", "id": str(row.id), "label": row.stage} for row in rows
        ],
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
    hits = await memory_service.recall(
        ctx.session,
        workspace_id=ctx.workspace_id,
        user_id=ctx.user_id,
        payload=MemorySearchIn(
            query=str(args["query"]),
            limit=int(args.get("limit") or 6),
            kinds=args.get("kinds") or [],
        ),
    )
    return ToolResult(
        ok=True,
        data=[hit.model_dump(mode="json") for hit in hits],
        citations=[
            {"type": "memory", "id": str(hit.memory.id), "label": hit.memory.title}
            for hit in hits
        ],
        coverage="full" if hits else "none",
        gaps=[] if hits else ["没有命中记忆"],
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
    hits = await retrieval.search(
        ctx.session,
        workspace_id=ctx.workspace_id,
        query=str(args["query"]),
        k=int(args.get("k") or 8),
        kinds=args.get("kinds"),
    )
    return ToolResult(
        ok=True,
        data=[hit.model_dump(mode="json") for hit in hits],
        citations=[
            {"type": "knowledge_chunk", "id": str(hit.chunk_id), "label": str(hit.item_id)}
            for hit in hits
        ],
        coverage="full" if hits else "none",
        gaps=[] if hits else ["知识库没有命中"],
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
    hits = await content_retrieval.search_content(
        ctx.session,
        workspace_id=ctx.workspace_id,
        query=str(args["query"]),
        k=int(args.get("k") or 8),
        asset_id=asset_id,
    )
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
            {"type": "content_chunk", "id": str(hit.chunk_id), "label": hit.title}
            for hit in hits
        ],
        coverage="full" if hits else "none",
        gaps=[] if hits else ["内容库没有命中"],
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
