"""审核域的 helper（原 ``agents/reviewer.py`` 的 helper 部分，G1 搬到这里）。

``review_content`` 只剩图实现（``worker/graph_authoring.py`` 的 handle_review_content）；
本模块是它仍要用到的取数 / 闸门 / 落库 helper。
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from xing.content.length import length_guide
from xing.core.errors import NonRetryableError
from xing.db.worker import WorkerSession, bind_worker_tenant
from xing.editorial.packs import ReviewPack
from xing.models.content import (
    Approval,
    ApprovalStage,
    ApprovalStatus,
    Content,
    ContentVersion,
)
from xing.models.task import Task
from xing.schemas.review import ReviewVerdict
from xing.services import voice_service
from xing.worker import upstream
from xing.worker.context import TaskContext

log = structlog.get_logger(__name__)

AGENT_NAME = "reviewer"

#: 送审正文的截断长度。审核要的是判断力，不是把全文塞进窗口；
#: 超长内容的分段审核是 Phase 3 的事，现在截断并显式告知模型。
MAX_BODY_CHARS = 6000

@dataclass(frozen=True, slots=True)
class Snapshot:
    """送审需要的全部字段。一次性取完，不在 handler 里持有 ORM 对象。

    持有 ORM 对象然后在 session 之外读关系属性，在 async 下会抛
    ``MissingGreenlet``；这正是把「取数」和「判断」分开的理由。
    """

    id: UUID
    title: str
    content_type: str
    status: str
    body: str
    #: 写作时写进 ``content_versions.metadata`` 的篇幅档。审核按**当时**的
    #: 标准判，而不是当前代码里的标准 —— 改了档位不该让旧稿追溯性变短。
    meta: dict[str, Any]
    #: 稿件所属选题。创意链在 P0 之后也会挂选题，评审据此拿到反例与论点。
    topic_id: UUID | None = None


async def _resolve_content_id(task: TaskContext) -> UUID:
    """内容 id 优先取上游写作任务的输出。

    上游是权威来源：审核的是「这次生产出来的那一篇」，而不是某个调用方
    在 ``input`` 里塞的 id。入参只作为没有上游时的显式指定。
    """
    if task.depends_on:
        tasks = await upstream.load(task)
        # 首次送审的上游是 write_content；被判驳回后的自动复审，上游是
        # rewrite_content。只认 write_content 会让复审任务在依赖解析这一步
        # 就 FAILED，用户看到的却是「重写完没有评审」。
        for task_type in ("write_content", "rewrite_content"):
            try:
                found = upstream.pick(tasks, task_type).get("content_id")
            except NonRetryableError:
                continue
            if found:
                return UUID(str(found))

    raw = task.input.get("content_id")
    if not raw:
        raise NonRetryableError("找不到要审核的内容 id", code="MISSING_CONTENT")
    return UUID(str(raw))


async def _load_content(task: TaskContext, content_id: UUID) -> Snapshot:
    with bind_worker_tenant(workspace_id=task.workspace_id, user_id=task.created_by):
        async with WorkerSession() as session:
            row = (
                await session.execute(
                    select(Content).where(
                        Content.id == content_id,
                        Content.workspace_id == task.workspace_id,
                        Content.deleted_at.is_(None),
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                raise NonRetryableError(
                    f"内容不存在、不属于该 workspace 或已进回收站: {content_id}",
                    code="CROSS_TENANT_REFERENCE",
                )

            version = (
                await session.execute(
                    select(ContentVersion.body, ContentVersion.extra_metadata).where(
                        ContentVersion.content_id == content_id,
                        ContentVersion.version_number == row.current_version_number,
                    )
                )
            ).first()
            if version is None:
                raise NonRetryableError(f"内容没有正文版本: {content_id}", code="MISSING_BODY")
            body, meta = version

            return Snapshot(
                id=row.id,
                title=row.title,
                content_type=row.content_type,
                meta=dict(meta or {}),
                status=row.status,
                body=body,
                topic_id=row.topic_id,
            )


def _check_view(meta: dict[str, Any]) -> dict[str, Any]:
    """把写作时落库的机检结果压成评审要看的一行。

    只挑四个数：模型不需要知道 token 预算、段落快照这些实现细节。
    """
    grounding = meta.get("grounding") or {}
    view: dict[str, Any] = {}
    for key in (
        "anchors",
        "anchor_per_kchar",
        "bandwidth",
        "citation_range_ok",
        "unsupported_ratio",
    ):
        if key in grounding:
            view[key] = grounding[key]
    if grounding.get("degraded"):
        view["degraded"] = True
    for key in ("char_count", "length_floor", "length_target", "length_ceiling"):
        if meta.get(key) is not None:
            view[key] = meta[key]
    return view


def _build_prompt(pack: ReviewPack) -> str:
    """评审 prompt 由 ReviewPack 渲染。

    P1 之前这里只有标题/类型/focus/事实基线/正文 —— 而 focus 里写着
    「论点是否被反例拆掉却没有回应」，反例本身却从未进过 prompt。
    """
    return pack.render()


async def _load_title_candidates(task: TaskContext, content_id: UUID) -> str:
    """读取标题候选，供评审检查「标题承诺是否被正文兑现」。

    优先用入参指定的 ``title_task_id``；没有时按 ``content_id`` 找这篇内容
    最新一条成功的标题任务 —— 编辑流程里标题任务与评审任务并行排产，
    评审启动时不一定拿得到 id。
    """
    row: Task | None = None
    raw = task.input.get("title_task_id")
    if raw:
        try:
            title_task_id = UUID(str(raw))
        except ValueError:
            title_task_id = None
        if title_task_id is not None:
            with bind_worker_tenant(workspace_id=task.workspace_id, user_id=task.created_by):
                async with WorkerSession() as session:
                    row = await session.get(Task, title_task_id)
            if row is not None and (
                row.workspace_id != task.workspace_id or not row.output
            ):
                row = None
    if row is None:
        with bind_worker_tenant(workspace_id=task.workspace_id, user_id=task.created_by):
            async with WorkerSession() as session:
                rows = list(
                    (
                        await session.execute(
                            select(Task)
                            .where(
                                Task.workspace_id == task.workspace_id,
                                Task.task_type == "generate_titles",
                                Task.status == "SUCCEEDED",
                                Task.input["content_id"].astext == str(content_id),
                            )
                            .order_by(Task.created_at.desc())
                            .limit(5)
                        )
                    )
                    .scalars()
                    .all()
                )
        candidates = [
            item
            for item in rows
            if isinstance(item.output, dict) and item.output.get("titles")
        ]
        if candidates:
            row = next(
                (item for item in candidates if not (item.output or {}).get("degraded")),
                candidates[0],
            )
    if row is None or not row.output:
        return ""
    titles = row.output.get("titles") or []
    recommended = row.output.get("recommended_title") or ""
    lines = [f"推荐：{recommended}" if recommended else ""]
    for index, item in enumerate(titles):
        if not isinstance(item, dict):
            continue
        lines.append(
            f"{index + 1}. [{item.get('style', '')}] {item.get('title', '')} "
            f"（承诺：{item.get('promise', '')}；风险：{item.get('risk', '')}）"
        )
    return "\n".join(line for line in lines if line)


async def _style_gate(task: TaskContext, snapshot: Snapshot) -> dict[str, Any] | None:
    """拿当前稿跟作者自己的包络比。没有可比较档案时返回 None。

    这里不先做精确 content_type 的 ``get_voice``：写作链与其他消费方都会在缺少
    文体专属档案时回退 GENERAL，评测也必须走同一套回退，否则常见情况是正文用
    GENERAL 学出来的声音在写，审核却因为 ARTICLE 档不存在而直接跳过。
    """
    try:
        with bind_worker_tenant(workspace_id=task.workspace_id, user_id=task.created_by):
            async with WorkerSession() as session:
                report = await voice_service.evaluate_text(
                    session,
                    workspace_id=task.workspace_id,
                    text=snapshot.body,
                    content_type=snapshot.content_type,
                )
    except Exception as exc:  # noqa: BLE001 —— 风格只是建议
        log.warning(
            "agent.review_style_unavailable",
            task_id=str(task.id),
            error=str(exc)[:200],
        )
        return None
    if report.get("verdict") == "UNKNOWN" and not report.get("version_number"):
        return None
    return report


def _style_note(
    verdict: ReviewVerdict, report: dict[str, Any] | None
) -> ReviewVerdict:
    """DRIFTED 时追加一条建议，不改分数与结论。"""
    if not report or report.get("verdict") != "DRIFTED":
        return verdict
    percentile = report.get("percentile")
    detail = ""
    issues = report.get("issues") or []
    if issues:
        detail = str(issues[0].get("description") or "")
    head = f"风格提示（建议，不影响结论）：落在作者自己的 {float(percentile or 0):.0%} 分位"
    note = f"{head}。{detail}"[:500]
    return verdict.model_copy(update={"issues": [*verdict.issues, note]})


def _title_gate(verdict: ReviewVerdict) -> ReviewVerdict:
    if verdict.title_promise_ok:
        return verdict
    issue = "标题承诺未被正文兑现"
    if verdict.title_promise_note:
        issue += f"：{verdict.title_promise_note}"
    score = max(0, verdict.score - 8)
    return verdict.model_copy(
        update={
            "verdict": "PASS" if score >= 50 else "FAIL",
            "score": score,
            "issues": [*verdict.issues, issue],
        }
    )


def _length_gate(verdict: ReviewVerdict, snapshot: Snapshot) -> ReviewVerdict:
    """篇幅机检：字数算得出来，不该交给 judge 估。

    规则刻意轻于旧版：低于下限的 70% 才直接 FAIL；只是收尾偏短只扣 8 分。
    如果写作时记录了用户设定的上限，超限记 issue；超过上限 20% 才 FAIL。
    """
    guide = length_guide(snapshot.content_type)
    raw_floor = snapshot.meta.get("length_floor")
    floor = raw_floor if isinstance(raw_floor, int) and raw_floor > 0 else guide.floor
    raw_ceiling = snapshot.meta.get("length_ceiling")
    ceiling = raw_ceiling if isinstance(raw_ceiling, int) and raw_ceiling > 0 else None
    chars = len("".join(snapshot.body.split()))

    issues = list(verdict.issues)
    score = verdict.score
    failed = False

    if chars < floor:
        hard = chars < int(floor * 0.7)
        issues.append(
            f"篇幅不足：正文 {chars} 字，{guide.label}下限 {floor} 字"
            + ("，明显没写完" if hard else "，收尾偏仓促")
        )
        score = 0 if hard else max(0, score - 8)
        failed = hard or score < 50

    if ceiling is not None and chars > ceiling:
        # 超上限只提醒、扣分，不判 FAIL。旧实现把「1614 字 / 上限 1300」
        # 直接判 0 分，系统于是陷入「篇幅超限 → 只改受影响段落 → 字数没变
        # → 再判 FAIL」的死循环，直到轮次用尽。
        issues.append(f"篇幅超出上限：正文 {chars} 字，上限 {ceiling} 字，建议压缩")
        score = max(0, score - 8)
        failed = failed or score < 50

    if not issues:
        return verdict
    return verdict.model_copy(
        update={
            "verdict": "FAIL" if failed else verdict.verdict,
            "score": score,
            "issues": issues,
        }
    )


async def _request_approval(task: TaskContext, *, content_id: UUID) -> UUID:
    """建一条待审记录，并把内容推进到 REVIEW。

    顺序是「先 approvals 再 contents」：万一只完成了前一半，内容是 DRAFT 但已有
    待审记录，重跑会复用那条记录并补上状态推进；反过来则会留下一条 REVIEW
    状态却没有待办的内容，没人看得见。
    """
    with bind_worker_tenant(workspace_id=task.workspace_id, user_id=task.created_by):
        async with WorkerSession() as session:
            approval_id = await session.scalar(
                pg_insert(Approval)
                .values(
                    workspace_id=task.workspace_id,
                    content_id=content_id,
                    stage=ApprovalStage.CONTENT,
                    status=ApprovalStatus.PENDING,
                )
                .on_conflict_do_nothing(
                    index_elements=["content_id", "stage"],
                    index_where=text("status = 'PENDING'"),
                )
                .returning(Approval.id)
            )
            if approval_id is None:
                approval_id = await session.scalar(
                    select(Approval.id).where(
                        Approval.content_id == content_id,
                        Approval.stage == ApprovalStage.CONTENT,
                        Approval.status == ApprovalStatus.PENDING,
                    )
                )
            if approval_id is None:
                # 插入被冲突挡下却查不到 PENDING：说明并发下别人正好把它批了。
                # 这不是错误，但本次执行也不该谎报成功。
                raise NonRetryableError(
                    f"待审记录状态已变化，未建立新的待审: {content_id}", code="APPROVAL_RACED"
                )

            await session.flush()
            return approval_id


def _decimal(raw: Any, default: str) -> Decimal:
    return Decimal(str(raw)) if raw is not None else Decimal(default)


def _uuid_or_none(value: Any) -> UUID | None:
    return UUID(str(value)) if value else None


__all__ = ["AGENT_NAME", "Snapshot"]
