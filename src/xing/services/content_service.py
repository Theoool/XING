"""内容服务（ORM 版）。

审批的唯一写入口是 approvals 表：
    approve / reject 只插入审批记录，``contents.status`` 由数据库触发器推导。
    这条规则由 0003 迁移里的触发器 + 守卫函数强制，服务层不重复实现，
    所以这里看不到「顺便把 status 改一下」的代码 —— 那是双写的开始。

因此 approve 之后必须 ``populate_existing=True`` 重查一次才能拿到新状态：
会话是 ``expire_on_commit=False``，commit 不会让对象失效，
不强制刷新的话你读到的还是审批前的 status，接口会返回过期的值。

``add_version`` 是唯一例外：它主动把 READY 退回 DRAFT，因为审批是针对
某一版做的，换了版本原审批就失效了（0022 之后状态只剩 3 个值，见那条迁移）。
"""

from __future__ import annotations

import hashlib
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import lazyload

from xing.content import segments as segment_tools
from xing.core.errors import ApiError
from xing.models.content import (
    Approval,
    ApprovalStage,
    ApprovalStatus,
    Content,
    ContentStatus,
    ContentVersion,
)
from xing.models.task import Task, TaskStatus
from xing.schemas.content import (
    ApprovalOut,
    ContentCreate,
    ContentOut,
    ContentRevise,
    ContentVersionOut,
)
from xing.schemas.conversation import TaskRef
from xing.schemas.task import TaskCreate
from xing.services import task_service


def _to_out(content: Content) -> ContentOut:
    """详情用：带当前版本（joined eager load 已就绪，不会触发懒加载）。"""
    return ContentOut.model_validate(content)


def _to_summary(content: Content, *, pending: bool = False) -> ContentOut:
    """列表用：不带正文。

    ``current_version`` 显式给 None，而不是靠 loader option 把关系属性变成 None。
    后者在 SQLAlchemy 2.1 已被标记为「会返回错误结果」，且会持续告警；
    而「列表不返回正文」本来就是接口契约（见 docs/API.md），显式表达更准确。
    """
    return ContentOut(
        id=content.id,
        topic_id=content.topic_id,
        decision_id=content.decision_id,
        title=content.title,
        content_type=content.content_type,
        status=content.status,
        current_version_number=content.current_version_number,
        lock_version=content.lock_version,
        created_at=content.created_at,
        updated_at=content.updated_at,
        pending_approval=pending,
        current_version=None,
    )


async def create_content(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    payload: ContentCreate,
) -> ContentOut:
    content = Content(
        workspace_id=workspace_id,
        topic_id=payload.topic_id,
        decision_id=payload.decision_id,
        title=payload.title,
        content_type=payload.content_type,
        status=ContentStatus.DRAFT,
        current_version_number=1,
        lock_version=0,
        created_by=user_id,
    )
    session.add(content)
    await session.flush()

    # 有正文就同时落 v1，避免出现「有内容没版本」的中间态
    if payload.body:
        session.add(
            ContentVersion(
                workspace_id=workspace_id,
                content_id=content.id,
                version_number=1,
                title=payload.title,
                body=payload.body,
                change_summary="initial",
                created_by=user_id,
            )
        )

    await session.commit()
    return await get_content(session, workspace_id=workspace_id, content_id=content.id)


async def get_content(session: AsyncSession, *, workspace_id: UUID, content_id: UUID) -> ContentOut:
    content = (
        await session.execute(
            select(Content)
            .where(Content.id == content_id, Content.workspace_id == workspace_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()

    if content is None:
        raise ApiError(404, "CONTENT_NOT_FOUND", "内容不存在")

    # 详情也要给这个布尔：只给列表的话，同一份内容在列表里显示「待审」、
    # 点进去却没有，用户会以为自己看错了。
    pending = await session.scalar(
        select(func.count())
        .select_from(Approval)
        .where(
            Approval.workspace_id == workspace_id,
            Approval.content_id == content_id,
            Approval.stage == ApprovalStage.CONTENT,
            Approval.status == ApprovalStatus.PENDING,
        )
    )
    out = _to_out(content)
    if pending:
        out = out.model_copy(update={"pending_approval": True})
    return _with_derived_segments(out)


def _with_derived_segments(out: ContentOut) -> ContentOut:
    """老稿子没有分段快照时，按当前正文即时切一份随响应返回。

    为什么要派生而不是回填：切分规则以后可能调整，把派生结果写进库等于
    「用当时那版规则把历史冻住」；而只读派生永远跟着当前实现走。第一次真正
    改写时，rewriter 会把快照落进新版本，从此那条版本就有真快照了。

    不写库还有一个实际原因：详情是 GET，读接口产生写操作会让缓存、权限审计
    和并发读都变得难以解释。
    """
    version = out.current_version
    if version is None:
        return out
    metadata = version.metadata or {}
    if isinstance(metadata.get("segments"), list):
        return out
    parsed = segment_tools.split(version.body)
    if not parsed:
        return out
    # 赋一个新 dict，而不是在原地改：原地改会碰到 ORM 那一份 metadata，
    # 后续 flush 可能把派生结果当成用户的修改写回去。
    version.metadata = {
        **metadata,
        "segments": [
            {"index": seg.index, "kind": seg.kind, "hash": seg.hash, "text": seg.text}
            for seg in parsed
        ],
        "segments_derived": True,
    }
    return out


async def revise_content(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    content_id: UUID,
    payload: ContentRevise,
    conversation_id: UUID | None = None,
) -> TaskRef:
    """排一个「整篇改写」任务。

    为什么不在这里同步生成：一整篇是几十秒到几分钟的调用，HTTP 等不起；
    更重要的是它必须和其它 Agent 一样留下 run、token 与成本记录，走旁路
    同步调用就会产生一批「没进账的生成」。

    ``conversation_id`` 只在「从对话里发起的改写」时传入：改写完成后 worker
    会往这条对话里留一句「已存为 v2」，用户不用自己去内容库找。从内容详情页
    直接点改写时不传 —— 那里没有对话可留。
    """
    content = (
        await session.execute(
            select(Content).where(Content.id == content_id, Content.workspace_id == workspace_id)
        )
    ).scalar_one_or_none()
    if content is None:
        raise ApiError(404, "CONTENT_NOT_FOUND", "内容不存在")

    base_version = payload.base_version or content.current_version_number
    exists = await session.scalar(
        select(ContentVersion.id).where(
            ContentVersion.content_id == content_id,
            ContentVersion.workspace_id == workspace_id,
            ContentVersion.version_number == base_version,
        )
    )
    if exists is None:
        raise ApiError(409, "VERSION_NOT_FOUND", f"第 {base_version} 版不存在")

    digest = hashlib.sha256(payload.instruction.strip().encode()).hexdigest()[:12]
    task = await task_service.create_task(
        session,
        workspace_id=workspace_id,
        payload=TaskCreate(
            task_type="rewrite_content",
            input={
                "content_id": str(content_id),
                "base_version": base_version,
                "instruction": payload.instruction.strip(),
                "actor_id": str(user_id),
                "conversation_id": str(conversation_id) if conversation_id else None,
            },
            dedup_key=await _retry_aware_key(
                session,
                workspace_id=workspace_id,
                base=f"revise:{content_id}:{base_version}:{digest}",
            ),
            assigned_agent="rewriter",
        ),
    )
    return TaskRef(task_id=task.id, dedup_key=task.dedup_key)


async def _retry_aware_key(session: AsyncSession, *, workspace_id: UUID, base: str) -> str:
    """同一句话重试要能真的再跑一次。

    ``dedup_key`` 是唯一索引，``create_task`` 撞键直接返回既有行且不看状态，
    失败的那条会把后来的请求永久吃掉。所以只有「已有任务已经死了」才换键。
    """
    attempt = 0
    candidate = base
    while True:
        status = await session.scalar(
            select(Task.status).where(
                Task.workspace_id == workspace_id, Task.dedup_key == candidate
            )
        )
        if status is None or status not in (TaskStatus.FAILED, TaskStatus.CANCELLED):
            return candidate
        attempt += 1
        candidate = f"{base}#r{attempt}"


async def list_contents(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    status: str | None,
    topic_id: UUID | None,
    limit: int,
) -> list[ContentOut]:
    stmt = (
        select(Content)
        # 列表刻意不带当前版本：正文可能有几十 KB，列表页不需要。
        # lazyload 把默认的 joined eager load 降级，避免把 content_versions 拖进来；
        # 下面用 _to_summary 显式构造，不碰关系属性，所以不会触发懒加载。
        .options(lazyload(Content.current_version))
        .where(Content.workspace_id == workspace_id)
        .order_by(Content.updated_at.desc())
        .limit(limit)
    )
    if status:
        stmt = stmt.where(Content.status == status)
    if topic_id:
        stmt = stmt.where(Content.topic_id == topic_id)

    contents = (await session.execute(stmt)).scalars().all()

    # 「谁在等我审」是列表页最该出现的信息，但它不属于 ``status``。
    # 一次批量查（而不是逐条 EXISTS）是为了列表页只多一次往返：
    # N 条内容的多一次查询，与 1 条内容的多一次查询，代价完全不同。
    pending_ids: set[UUID] = set()
    if contents:
        pending_ids = set(
            (
                await session.execute(
                    select(Approval.content_id).where(
                        Approval.workspace_id == workspace_id,
                        Approval.content_id.in_([content.id for content in contents]),
                        Approval.stage == ApprovalStage.CONTENT,
                        Approval.status == ApprovalStatus.PENDING,
                    )
                )
            )
            .scalars()
            .all()
        )

    return [
        _to_summary(content, pending=content.id in pending_ids) for content in contents
    ]


async def add_version(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    content_id: UUID,
    user_id: UUID,
    body: str,
    title: str | None,
    change_summary: str | None,
    extra_metadata: dict[str, Any] | None = None,
) -> ContentOut:
    """新增一版。**这是唯一写 ``content_versions`` 的入口。**

    ``extra_metadata`` 是给调用方标注「这一版怎么来的」用的
    （``source`` / ``source_detail`` / ``changed_by_role``，见 ``schemas/content.py``）。
    它默认 ``None``，此时行为与引入它之前逐字节一致 —— 现有调用方不需要改。

    为什么不让调用方自己插 ``ContentVersion``：版本号在行锁内递增，
    绕过这条路径就是让 ``UNIQUE(content_id, version_number)`` 去处理并发，
    而那时已经有两个事务各自读过 ``current_version_number`` 了。
    """
    content = (
        await session.execute(
            select(Content)
            # 同 strategy：FOR UPDATE 不能作用在 LEFT JOIN 的可空侧
            .options(lazyload(Content.current_version))
            .where(Content.id == content_id, Content.workspace_id == workspace_id)
            .with_for_update()
        )
    ).scalar_one_or_none()

    if content is None:
        raise ApiError(404, "CONTENT_NOT_FOUND", "内容不存在")
    if content.status == ContentStatus.ARCHIVED:
        raise ApiError(409, "CONTENT_ARCHIVED", "已归档的内容不能新增版本")

    next_version = content.current_version_number + 1
    next_title = title or content.title

    session.add(
        ContentVersion(
            workspace_id=workspace_id,
            content_id=content_id,
            version_number=next_version,
            title=next_title,
            body=body,
            # 显式给 {} 而不是不传：列有 server_default，但「这一版没有来源标注」
            # 与「忘了传」在库里长得一样，而前者是合法状态、后者是 bug。
            extra_metadata=dict(extra_metadata or {}),
            change_summary=change_summary,
            created_by=user_id,
        )
    )

    # 已定稿的内容被改动后必须退回 DRAFT：定稿是针对某一版做的，换了版本，
    # 原来的确认就失效了。署名一并作废 —— 否则列表里会出现「READY 但内容已改」
    # 的自相矛盾状态（与 asset_service.add_version 的处理保持一致）。
    if content.status == ContentStatus.READY:
        content.status = ContentStatus.DRAFT
        content.ready_at = None
        content.ready_by = None

    content.current_version_number = next_version
    content.title = next_title
    content.lock_version = Content.lock_version + 1

    await session.commit()
    return await get_content(session, workspace_id=workspace_id, content_id=content_id)


async def _lock_content(session: AsyncSession, workspace_id: UUID, content_id: UUID) -> Content:
    content = (
        await session.execute(
            select(Content)
            .options(lazyload(Content.current_version))
            .where(Content.id == content_id, Content.workspace_id == workspace_id)
            .with_for_update()
        )
    ).scalar_one_or_none()

    if content is None:
        raise ApiError(404, "CONTENT_NOT_FOUND", "内容不存在")
    if content.status == ContentStatus.ARCHIVED:
        raise ApiError(409, "CONTENT_ARCHIVED", "已归档的内容不能审核")
    return content


async def _record_approval(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    content_id: UUID,
    user_id: UUID,
    approve: bool,
    comment: str | None,
) -> None:
    # 先作废还在等的那张单，避免 PENDING 与新结论并存
    # （approvals_one_pending_per_stage 是部分唯一索引，两条 PENDING 会直接撞）
    await session.execute(
        update(Approval)
        .where(
            Approval.content_id == content_id,
            Approval.stage == ApprovalStage.CONTENT,
            Approval.status == ApprovalStatus.PENDING,
        )
        .values(status=ApprovalStatus.CANCELLED, decided_at=func.now())
        .execution_options(synchronize_session=False)
    )

    session.add(
        Approval(
            workspace_id=workspace_id,
            content_id=content_id,
            stage=ApprovalStage.CONTENT,
            status=ApprovalStatus.APPROVED if approve else ApprovalStatus.REJECTED,
            reviewer_id=user_id,
            comment=comment,
            decided_at=func.now(),
        )
    )


async def approve_content(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    content_id: UUID,
    user_id: UUID,
    comment: str | None,
) -> ContentOut:
    content = await _lock_content(session, workspace_id, content_id)
    if content.status == ContentStatus.READY:
        raise ApiError(409, "CONTENT_ALREADY_READY", "内容已定稿")

    await _record_approval(
        session,
        workspace_id=workspace_id,
        content_id=content_id,
        user_id=user_id,
        approve=True,
        comment=comment,
    )
    await session.commit()
    # 提交后 contents.status 已由触发器改成 APPROVED，必须强制重查才能读到
    return await get_content(session, workspace_id=workspace_id, content_id=content_id)


async def reject_content(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    content_id: UUID,
    user_id: UUID,
    comment: str | None,
) -> ContentOut:
    await _lock_content(session, workspace_id, content_id)

    await _record_approval(
        session,
        workspace_id=workspace_id,
        content_id=content_id,
        user_id=user_id,
        approve=False,
        comment=comment,
    )
    await session.commit()
    return await get_content(session, workspace_id=workspace_id, content_id=content_id)


async def list_versions(
    session: AsyncSession, *, workspace_id: UUID, content_id: UUID
) -> list[ContentVersionOut]:
    versions = (
        (
            await session.execute(
                select(ContentVersion)
                .where(
                    ContentVersion.content_id == content_id,
                    ContentVersion.workspace_id == workspace_id,
                )
                .order_by(ContentVersion.version_number.desc())
            )
        )
        .scalars()
        .all()
    )
    return [ContentVersionOut.model_validate(version) for version in versions]


async def list_approvals(
    session: AsyncSession, *, workspace_id: UUID, content_id: UUID
) -> list[ApprovalOut]:
    approvals = (
        (
            await session.execute(
                select(Approval)
                .where(
                    Approval.content_id == content_id,
                    Approval.workspace_id == workspace_id,
                )
                .order_by(Approval.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    return [ApprovalOut.model_validate(approval) for approval in approvals]
