"""一键追爆款（chase_viral）的 worker handlers。

三段任务链（一个任务只跑一个 Recipe —— ``agent_runs(task_id, attempt)`` 唯一）：:

    analyze_viral         → 确定性算分 + viral.deconstruct → 基因卡
      └─ viral_angles（depends_on analyze）→ viral.angle → 3 个角度
           └─ generate_viral_draft（depends_on angles）→ viral.draft → contents/versions

handler 只做编排与落库；拆解/角度/成稿本身是 versioned Recipe（审计、成本、
输出 schema 校验都在 runtime 里）。任务状态由 worker 推进，这里只推进
``viral_reports.status``。
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import select

from xing.creative.handoff import render_strategy
from xing.db.worker import WorkerSession
from xing.models.asset import AssetEvent
from xing.models.content import Content, ContentStatus, ContentVersion
from xing.models.strategy import Strategy, StrategyStatus, StrategyVersion
from xing.models.viral import ViralReport
from xing.recipes.runtime import run_recipe
from xing.schemas.viral import ViralAnglesDoc, ViralDraftDoc, ViralGeneCard
from xing.services import viral_service, voice_service
from xing.viral.angles import normalize_angles, pick_angle
from xing.viral.scoring import content_signals, score_viral
from xing.worker.context import TaskContext
from xing.worker.handlers import handler

log = structlog.get_logger(__name__)


def _report_id(task: TaskContext) -> UUID:
    raw = task.input.get("report_id")
    try:
        return UUID(str(raw))
    except (TypeError, ValueError) as exc:
        raise ValueError("viral 任务缺少合法的 report_id") from exc


async def _creator_inputs(session: Any, workspace_id: UUID) -> tuple[str, str]:
    """取生效战略与作者声音；缺失都不阻断追爆款，只是不带人格约束。"""
    config = await session.scalar(
        select(StrategyVersion.strategy_config)
        .join(Strategy, Strategy.id == StrategyVersion.strategy_id)
        .where(
            Strategy.workspace_id == workspace_id,
            Strategy.status == StrategyStatus.ACTIVE,
            StrategyVersion.version_number == Strategy.current_version_number,
        )
        .limit(1)
    )
    strategy_text = render_strategy(dict(config or {}))[:3000].strip() if config else ""
    voice = await voice_service.style_section(
        session, workspace_id=workspace_id, content_type="ARTICLE"
    )
    return strategy_text, (voice or "")[:6000].strip()


def _attach_creator_context(
    input_data: dict[str, Any], strategy_text: str, voice_text: str
) -> dict[str, Any]:
    if strategy_text:
        input_data["strategy"] = strategy_text
    if voice_text:
        input_data["voice"] = voice_text
    return input_data


async def _load_report(session: Any, task: TaskContext, report_id: UUID) -> ViralReport:
    report = await session.get(ViralReport, report_id)
    if report is None or report.workspace_id != task.workspace_id:
        raise ValueError(f"爆款报告不存在: {report_id}")
    return report


@handler("analyze_viral")
async def analyze_viral(task: TaskContext) -> dict[str, Any]:
    """确定性算分 + ``viral.deconstruct`` → 基因卡；随后排 viral_angles。"""
    report_id = _report_id(task)

    async with WorkerSession() as session:
        report = await _load_report(session, task, report_id)
        report.status = "ANALYZING"
        report.error = None
        await session.commit()
        platform = report.platform
        title = report.title
        body = report.body
        author = report.author
        metrics = dict(report.metrics or {})
        instruction = report.instruction
        created_by = report.created_by

    score = score_viral(metrics)
    signals = content_signals(title, body)

    deconstruct_input: dict[str, Any] = {
        "platform": platform,
        "title": title,
        "body": body[:30000],
        "metrics": metrics,
    }
    if author:
        deconstruct_input["author"] = author
    if instruction:
        deconstruct_input["instruction"] = instruction

    deconstruct = await run_recipe(
        workspace_id=task.workspace_id,
        recipe_key="viral.deconstruct",
        input_data=deconstruct_input,
        task_id=task.id,
        goal=f"拆解爆款: {title[:80]}",
        attempt=task.attempt,
    )
    gene_card = ViralGeneCard.model_validate(deconstruct.output)

    async with WorkerSession() as session:
        report = await _load_report(session, task, report_id)
        report.viral_score = score.score
        report.score_breakdown = {**score.breakdown, "signals": signals}
        report.gene_card = gene_card.model_dump(mode="json")
        report.error = None
        angles_task = await viral_service.queue_angles(session, report=report, user_id=created_by)
        report.angles_task_id = angles_task.id
        await session.commit()
        angles_task_id = str(angles_task.id)

    log.info(
        "viral.analyzed",
        report_id=str(report_id),
        viral_score=score.score,
        tier=score.tier,
        angles_task_id=angles_task_id,
    )
    return {
        "report_id": str(report_id),
        "viral_score": score.score,
        "tier": score.tier,
        "confidence": score.confidence,
        "angles_task_id": angles_task_id,
    }


@handler("viral_angles")
async def viral_angles(task: TaskContext) -> dict[str, Any]:
    """``viral.angle`` → 3 个差异化角度；auto_generate 时自动排草稿任务。"""
    report_id = _report_id(task)

    async with WorkerSession() as session:
        report = await _load_report(session, task, report_id)
        if not report.gene_card:
            raise ValueError("viral_angles 需要先完成基因卡拆解")
        report.status = "ANGLING"
        report.error = None
        await session.commit()
        platform = report.platform
        title = report.title
        gene_card = dict(report.gene_card)
        instruction = report.instruction
        auto_generate = bool(report.auto_generate)
        created_by = report.created_by
        strategy_text, voice_text = await _creator_inputs(session, task.workspace_id)

    angle_input: dict[str, Any] = {
        "platform": platform,
        "source_title": title,
        "gene_card": gene_card,
    }
    if instruction:
        angle_input["instruction"] = instruction
    _attach_creator_context(angle_input, strategy_text, voice_text)

    angle_run = await run_recipe(
        workspace_id=task.workspace_id,
        recipe_key="viral.angle",
        input_data=angle_input,
        task_id=task.id,
        goal=f"追爆款角度: {title[:80]}",
        attempt=task.attempt,
    )
    angles_doc = ViralAnglesDoc.model_validate(angle_run.output)
    angles, recommended_id = normalize_angles(
        [item.model_dump(mode="json") for item in angles_doc.angles],
        angles_doc.recommended_angle_id,
    )

    draft_task_id: str | None = None
    async with WorkerSession() as session:
        report = await _load_report(session, task, report_id)
        report.angles = angles
        report.recommended_angle_id = recommended_id
        report.selected_angle_id = recommended_id
        report.status = "ANGLES_READY"
        report.error = None
        if auto_generate:
            draft_task = await viral_service.queue_draft(
                session,
                report=report,
                user_id=created_by,
                angle_id=recommended_id,
            )
            report.draft_task_id = draft_task.id
            draft_task_id = str(draft_task.id)
        await session.commit()

    log.info(
        "viral.angles_ready",
        report_id=str(report_id),
        recommended_angle_id=recommended_id,
        draft_task_id=draft_task_id,
    )
    return {
        "report_id": str(report_id),
        "recommended_angle_id": recommended_id,
        "angle_count": len(angles),
        "draft_task_id": draft_task_id,
    }


@handler("generate_viral_draft")
async def generate_viral_draft(task: TaskContext) -> dict[str, Any]:
    """按指定角度调用 viral.draft，并把成稿落成 ARTICLE 草稿。"""
    report_id = _report_id(task)
    angle_id = str(task.input.get("angle_id") or "").strip()

    # 租约回收 / 重跑：本任务已经落过成稿就直接复用，绝不插入第二篇。
    async with WorkerSession() as session:
        existing = (
            await session.execute(
                select(Content, ContentVersion)
                .join(
                    ContentVersion,
                    (ContentVersion.content_id == Content.id)
                    & (ContentVersion.version_number == Content.current_version_number),
                )
                .where(
                    Content.workspace_id == task.workspace_id,
                    Content.source_task_id == task.id,
                    Content.deleted_at.is_(None),
                )
                .limit(1)
            )
        ).first()
        if existing is not None:
            content, version = existing
            report = await _load_report(session, task, report_id)
            report.status = "DRAFT_READY"
            report.content_id = content.id
            if angle_id:
                report.selected_angle_id = angle_id
            await session.commit()
            return {
                "report_id": str(report_id),
                "content_id": str(content.id),
                "recipe_run_id": str((version.extra_metadata or {}).get("recipe_run_id") or ""),
                "angle_id": angle_id,
                "reused": True,
            }

    async with WorkerSession() as session:
        report = await _load_report(session, task, report_id)
        angle = pick_angle(list(report.angles or []), angle_id or None)
        if angle is None:
            raise ValueError(f"爆款报告没有可用角度: {angle_id or '<default>'}")
        report.status = "GENERATING"
        report.error = None
        report.selected_angle_id = str(angle["id"])
        await session.commit()
        platform = report.platform
        title = report.title
        body = report.body
        source_url = report.source_url
        gene_card = dict(report.gene_card or {})
        instruction = report.instruction
        target_chars = report.target_chars
        created_by = report.created_by
        viral_score = report.viral_score
        angle_snapshot = dict(angle)
        strategy_text, voice_text = await _creator_inputs(session, task.workspace_id)

    draft_input: dict[str, Any] = {
        "platform": platform,
        "gene_card": gene_card,
        "angle": angle_snapshot,
        "source_title": title,
        "source_excerpt": body[:2000],
    }
    if target_chars:
        draft_input["target_chars"] = target_chars
    if instruction:
        draft_input["instruction"] = instruction
    _attach_creator_context(draft_input, strategy_text, voice_text)

    result = await run_recipe(
        workspace_id=task.workspace_id,
        recipe_key="viral.draft",
        input_data=draft_input,
        task_id=task.id,
        goal=f"追爆款成稿: {str(angle_snapshot.get('title') or '')[:80]}",
        attempt=task.attempt,
    )
    draft = ViralDraftDoc.model_validate(result.output)

    async with WorkerSession() as session:
        child = Content(
            workspace_id=task.workspace_id,
            source_task_id=task.id,
            title=draft.title,
            asset_type="ARTICLE",
            asset_kind="COMPOSED",
            summary=draft.hook,
            content_type="ARTICLE",
            status=ContentStatus.DRAFT,
            visibility="WORKSPACE",
            language="zh",
            source_type="GENERATED",
            source_ref=f"viral:{report_id}",
            current_version_number=1,
            lock_version=0,
            created_by=created_by,
        )
        session.add(child)
        await session.flush()
        session.add(
            ContentVersion(
                workspace_id=task.workspace_id,
                content_id=child.id,
                source_task_id=task.id,
                version_number=1,
                title=draft.title,
                body=draft.body,
                change_summary="一键追爆款 viral.draft",
                extra_metadata={
                    "viral_report_id": str(report_id),
                    "angle_id": str(angle_snapshot["id"]),
                    "angle": angle_snapshot,
                    "gene_card": gene_card,
                    "recipe_run_id": str(result.id),
                    "platform": platform,
                    "source_url": source_url,
                    "viral_score": viral_score,
                },
                created_by=created_by,
            )
        )
        session.add(
            AssetEvent(
                workspace_id=task.workspace_id,
                content_id=child.id,
                event_type="VIRAL_DRAFT_CREATED",
                actor_id=created_by,
                payload={
                    "viral_report_id": str(report_id),
                    "angle_id": str(angle_snapshot["id"]),
                    "recipe_run_id": str(result.id),
                },
            )
        )
        report = await _load_report(session, task, report_id)
        report.status = "DRAFT_READY"
        report.content_id = child.id
        report.selected_angle_id = str(angle_snapshot["id"])
        report.error = None
        await session.commit()
        content_id = child.id

    log.info(
        "viral.draft_created",
        report_id=str(report_id),
        content_id=str(content_id),
        angle_id=str(angle_snapshot["id"]),
        recipe_run_id=str(result.id),
    )
    return {
        "report_id": str(report_id),
        "content_id": str(content_id),
        "angle_id": str(angle_snapshot["id"]),
        "recipe_run_id": str(result.id),
    }


__all__ = ["analyze_viral", "generate_viral_draft", "viral_angles"]
