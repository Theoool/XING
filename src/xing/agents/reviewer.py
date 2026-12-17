"""Reviewer：给内容做一次规则化的自检，然后把决定权交回给人。

它**不做通过/驳回的决定**。产出只有两样：

1. ``agent_runs.output`` 里的结构化判定（verdict / score / issues）—— 这是
   审计意义上的「Agent 当时怎么想」。
2. 一条 ``approvals(stage=CONTENT, status=PENDING)`` —— 这是给人处理的待办。

内容状态**不由这里推进**。草案在审批通过前一直是 ``DRAFT``，通过后由
``sync_content_status_from_approval`` 触发器写成 ``READY`` 并落署名时间。
（0022 之后没有 ``REVIEW`` 这个状态：「待审」这件事只存在于 approvals 表里。
早先这里会把 DRAFT 改成 REVIEW，那是把同一件事记在了两个地方。）

幂等靠 ``approvals_one_pending_per_stage``（部分唯一索引）：同一内容同一阶段
只允许一条 PENDING。重跑要么复用既有的那条，要么插一条新的 —— 两条路径都
由唯一索引裁决，不靠先查后插的窗口。
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from xing.agents import runtime, schemas, upstream
from xing.content.length import length_guide
from xing.core.errors import NonRetryableError
from xing.db.worker import WorkerSession
from xing.editorial.compiler import compile_review_pack
from xing.editorial.packs import ReviewPack
from xing.models.content import (
    Approval,
    ApprovalStage,
    ApprovalStatus,
    Content,
    ContentVersion,
)
from xing.models.runtime import LlmPurpose
from xing.models.task import Task
from xing.services import voice_service
from xing.worker.context import TaskContext
from xing.worker.handlers import handler

log = structlog.get_logger(__name__)

AGENT_NAME = "reviewer"

#: 送审正文的截断长度。审核要的是判断力，不是把全文塞进窗口；
#: 超长内容的分段审核是 Phase 3 的事，现在截断并显式告知模型。
MAX_BODY_CHARS = 6000

SYSTEM_PROMPT = """你是 XING 的内容审核 Agent。

对照审核要点检查内容，从四个维度打分：事实准确性、合规风险、与目标的一致性、标题承诺兑现。
评审口径从宽：只拦截必须修改的硬问题；风格、措辞、结构偏好只记建议，不因此判 FAIL。
- verdict：PASS 表示可以进入人工终审，FAIL 表示存在必须修改的问题。
- score：0-100，50 以下一律 FAIL。
- issues：逐条列出具体问题，没有就给空数组。不要评价文风偏好。

标题承诺兑现：如果提供了标题候选，检查「推荐标题 + 它的 promise」是否被正文兑现。
正文没有支撑、只靠标题过度承诺，就是 issue；title_promise_ok 置 false，并扣分。

事实准确性按下面的口径判，不要"看起来合理"就放行：
1. 正文里出现的具体数据、报告名、机构结论，必须在「事实基线」里有对应表述；
   基线里没有，就算 issue（编造），不论它听起来多可信。
2. 语气被加强也算失真：基线说「预测/尚未发布」，正文写成「指出/已证明」，
   记一条 issue 并扣分 —— 结论强度是事实的一部分。
3. 基线本身为空时，正文仍可以写，但凡出现出处与数字一律记 issue。
4. 基线带 [编号] 时，正文里标的编号必须是基线里存在的；引用的意思要与原文一致 ——
   把「预测」写成「已证实」、把个案写成普遍现象，都算失真。

只输出 JSON：{"verdict": "PASS", "score": 85, "issues": [], "
 "title_promise_ok": true, "title_promise_note": ""}
不要输出任何解释、不要 Markdown 代码块。
"""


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


@handler("review_content")
async def review_content(task: TaskContext) -> dict[str, Any]:
    content_id = await _resolve_content_id(task)
    snapshot = await _load_content(task, content_id)

    run_id = await runtime.start_run(
        runtime.RunSpec(
            workspace_id=task.workspace_id,
            agent_name=AGENT_NAME,
            goal=f"审核内容：{snapshot.title}"[:2000],
            task_id=task.id,
            attempt=task.attempt,
            parent_run_id=_uuid_or_none(task.input.get("parent_run_id")),
            max_cost=_decimal(task.input.get("max_cost"), "0.2"),
        )
    )

    try:
        step_no = await runtime.begin_step(run_id)
        verdict = await runtime.call_structured(
            run_id,
            purpose=LlmPurpose.SELF_CHECK,
            step_no=step_no,
            system=SYSTEM_PROMPT,
            prompt=_build_prompt(
                await compile_review_pack(
                    workspace_id=task.workspace_id,
                    title=snapshot.title,
                    content_type=snapshot.content_type,
                    body=snapshot.body,
                    meta=snapshot.meta,
                    topic_id=snapshot.topic_id,
                    research_task_id=_uuid_or_none(task.input.get("research_task_id")),
                    focus=str(task.input.get("focus") or ""),
                    title_candidates=await _load_title_candidates(task, snapshot.id),
                    checks=_check_view(snapshot.meta),
                )
            ),
            schema=schemas.ReviewVerdict,
            shape=schemas.REVIEW_SHAPE,
            max_output_tokens=1000,
        )
        verdict = _title_gate(verdict)
        # 机检在模型之后：字数是硬事实，模型判 PASS 也改不了它。
        verdict = _length_gate(verdict, snapshot)
        # 第五维：风格。只做建议，不改 verdict/score —— 文档要求先离线校准，
        # 在吻合率没被验证之前，它没有资格决定一篇稿子的生死。
        style_report = await _style_gate(task, snapshot)
        verdict = _style_note(verdict, style_report)
        approval_id = await _request_approval(task, content_id=snapshot.id)
        await runtime.finish_run(
            run_id,
            output={
                "content_id": str(snapshot.id),
                "approval_id": str(approval_id),
                "verdict": verdict.verdict,
                "score": verdict.score,
                "issues": verdict.issues,
                "title_promise_ok": verdict.title_promise_ok,
                "title_promise_note": verdict.title_promise_note,
                "style": style_report,
                "chars": len("".join(snapshot.body.split())),
            },
        )
    except BaseException as exc:
        await runtime.close_run_safely(run_id, exc)
        raise

    log.info(
        "agent.review_done",
        task_id=str(task.id),
        content_id=str(snapshot.id),
        verdict=verdict.verdict,
        score=verdict.score,
        chars=len("".join(snapshot.body.split())),
    )
    return {
        "content_id": str(snapshot.id),
        "approval_id": str(approval_id),
        "verdict": verdict.verdict,
        "score": verdict.score,
        # issues 也必须进 task.output：run.output 只有内部审计能读，
        # 而接口对外暴露的是 task.output。少了它，界面只能看到 FAIL
        # 却不知道要改什么，人工返工就无从下手。
        "issues": verdict.issues,
        "title_promise_ok": verdict.title_promise_ok,
        "title_promise_note": verdict.title_promise_note,
        "style": style_report,
        "chars": len("".join(snapshot.body.split())),
        "run_id": str(run_id),
    }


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
            async with WorkerSession() as session:
                row = await session.get(Task, title_task_id)
            if row is not None and (
                row.workspace_id != task.workspace_id or not row.output
            ):
                row = None
    if row is None:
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
    """拿当前稿跟作者自己的包络比。没有档案时直接返回 None，不做无意义的计算。"""
    try:
        async with WorkerSession() as session:
            voice = await voice_service.get_voice(
                session,
                workspace_id=task.workspace_id,
                kind="BODY",
                content_type=snapshot.content_type,
            )
            if voice is None:
                return None
            return await voice_service.evaluate_text(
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


def _style_note(
    verdict: schemas.ReviewVerdict, report: dict[str, Any] | None
) -> schemas.ReviewVerdict:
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


def _title_gate(verdict: schemas.ReviewVerdict) -> schemas.ReviewVerdict:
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


def _length_gate(verdict: schemas.ReviewVerdict, snapshot: Snapshot) -> schemas.ReviewVerdict:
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

        await session.commit()
        return approval_id


def _decimal(raw: Any, default: str) -> Decimal:
    return Decimal(str(raw)) if raw is not None else Decimal(default)


def _uuid_or_none(value: Any) -> UUID | None:
    return UUID(str(value)) if value else None


__all__ = ["AGENT_NAME", "review_content"]
