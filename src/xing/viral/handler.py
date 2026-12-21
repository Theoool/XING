"""一键追爆款（chase_viral）的 worker handlers。

文本链路（一个任务只跑一个 Recipe —— ``agent_runs(task_id, attempt)`` 唯一）：:

    analyze_viral         → 确定性算分 + viral.deconstruct → 基因卡
      └─ viral_angles（depends_on analyze）→ viral.angle → 3 个角度
           └─ generate_viral_draft（depends_on angles）→ viral.draft → contents/versions

视频链路（本地上传）在前两步多一段，之后汇入同一条链：

    transcribe_viral_video → 字幕（faster-whisper）→ transcript / video_stats
      └─ viral_video_structure → viral.video_deconstruct → 视频结构卡
           └─ analyze_viral（带 transcript + video_structure）→ …

handler 只做编排与落库；拆解/角度/成稿本身是 versioned Recipe（审计、成本、
输出 schema 校验都在 runtime 里）。任务状态由 worker 推进，这里只推进
``viral_reports.status``。
"""

from __future__ import annotations

import contextlib
import tempfile
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import structlog
from sqlalchemy import select

from xing.core.errors import NonRetryableError
from xing.creative.handoff import render_strategy
from xing.db.worker import WorkerSession
from xing.models.asset import AssetEvent
from xing.models.author import AuthorWork
from xing.models.content import Content, ContentStatus, ContentVersion
from xing.models.strategy import Strategy, StrategyStatus, StrategyVersion
from xing.models.viral import ViralReport
from xing.recipes.runtime import run_recipe
from xing.schemas.viral import (
    ViralAnglesDoc,
    ViralDraftDoc,
    ViralGeneCard,
    ViralVideoStructure,
)
from xing.services import viral_service, voice_service
from xing.storage import ObjectNotFound, get_storage
from xing.style.reuse import reuse_report
from xing.style.slop import scan as scan_slop
from xing.viral.angles import normalize_angles, pick_angle
from xing.viral.media import MediaDownloadError, download_author_work_video
from xing.viral.scoring import content_signals, score_viral
from xing.viral.transcribe import (
    ViralAsrError,
    compute_video_stats,
    transcribe_video_file,
)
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


_MEDIA_SUFFIX = {
    "video/mp4": ".mp4",
    "video/quicktime": ".mov",
    "video/x-m4v": ".m4v",
    "video/webm": ".webm",
    "video/x-matroska": ".mkv",
    "audio/mpeg": ".mp3",
    "audio/mp4": ".m4a",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/flac": ".flac",
    "audio/aac": ".aac",
    "audio/ogg": ".ogg",
}


def _media_suffix(media_key: str) -> str:
    suffix = Path(media_key).suffix.lower()
    return suffix if suffix else ".bin"


def _transcript_lines(transcript: dict[str, Any]) -> str:
    """把 transcript.segments 拼成 ``[0.0-2.5s] 台词`` 的逐行文本（给结构卡 recipe）。"""
    segments = transcript.get("segments") or []
    lines: list[str] = []
    for seg in segments:
        if not isinstance(seg, dict):
            continue
        text = str(seg.get("text") or "").strip()
        if not text:
            continue
        start = float(seg.get("start_ms") or 0) / 1000.0
        end = float(seg.get("end_ms") or 0) / 1000.0
        lines.append(f"[{start:.1f}-{end:.1f}s] {text}")
    return "\n".join(lines)


@handler("ingest_author_work")
async def ingest_author_work(task: TaskContext) -> dict[str, Any]:
    """作者作品追爆款第一步：下载作品视频 → MinIO → 排 ``transcribe_viral_video``。"""
    report_id = _report_id(task)
    async with WorkerSession() as session:
        report = await _load_report(session, task, report_id)
        if report.media_kind != "VIDEO":
            raise ValueError("ingest_author_work 只能处理 VIDEO 报告")
        # 幂等：已经下载过并排了转写（重试/重放）→ 直接复用
        if report.media_key and report.video_task_id and report.video_task_id != task.id:
            return {
                "report_id": str(report_id),
                "reused": True,
                "video_task_id": str(report.video_task_id),
            }
        work_id = report.author_work_id
        if work_id is None:
            raise NonRetryableError("作者作品报告缺少 author_work_id", code="AUTHOR_WORK_MISSING")
        work = await session.get(AuthorWork, work_id)
        if work is None:
            raise NonRetryableError("作者作品不存在（可能已被删除）", code="AUTHOR_WORK_MISSING")
        media = dict(work.media_urls or {})
        urls: list[str] = []
        raw_urls = [media.get("video_url"), *(media.get("video_urls") or [])]
        for candidate in raw_urls:
            if isinstance(candidate, str) and candidate and candidate not in urls:
                urls.append(candidate)
        workspace_id = report.workspace_id
        created_by = report.created_by

    if not urls:
        raise NonRetryableError("作者作品没有可下载的视频直链", code="AUTHOR_WORK_MEDIA_MISSING")
    try:
        data, mime = await download_author_work_video(urls)
    except MediaDownloadError as exc:
        raise RuntimeError(str(exc)) from exc

    key = f"viral-video/{workspace_id}/{uuid4().hex}.mp4"
    await get_storage().put(key, data, content_type=mime)

    async with WorkerSession() as session:
        report = await _load_report(session, task, report_id)
        report.media_key = key
        report.media_mime = mime
        report.media_size = len(data)
        report.status = "QUEUED"
        report.error = None
        transcribe_task = await viral_service.queue_video_transcribe(
            session, report=report, user_id=created_by
        )
        report.video_task_id = transcribe_task.id
        await session.commit()
        transcribe_task_id = str(transcribe_task.id)

    log.info(
        "viral.author_work_ingested",
        report_id=str(report_id),
        media_size=len(data),
        video_task_id=transcribe_task_id,
    )
    return {
        "report_id": str(report_id),
        "video_task_id": transcribe_task_id,
        "media_size": len(data),
    }


@handler("transcribe_viral_video")
async def transcribe_viral_video(task: TaskContext) -> dict[str, Any]:
    """视频字幕提取：MinIO 取视频 → faster-whisper → transcript / video_stats。"""
    report_id = _report_id(task)
    async with WorkerSession() as session:
        report = await _load_report(session, task, report_id)
        if report.media_kind != "VIDEO":
            raise ValueError("transcribe_viral_video 只能处理 VIDEO 报告")
        created_by = report.created_by
        # 幂等：租约回收重跑时已经转写过就直接复用，不重复跑 ASR
        if report.transcript and report.structure_task_id is not None:
            return {
                "report_id": str(report_id),
                "reused": True,
                "structure_task_id": str(report.structure_task_id),
            }
        media_key = report.media_key
        if not media_key:
            raise ValueError("视频报告缺少 media_key")
        report.status = "TRANSCRIBING"
        report.error = None
        await session.commit()

    try:
        data = await get_storage().get(media_key)
    except ObjectNotFound as exc:
        raise ValueError("上传的视频对象不存在（可能已被清理）") from exc

    tmp_path = ""
    try:
        with tempfile.NamedTemporaryFile(suffix=_media_suffix(media_key), delete=False) as handle:
            handle.write(data)
            tmp_path = handle.name
        result = await transcribe_video_file(tmp_path)
    except ViralAsrError as exc:
        raise NonRetryableError(str(exc), code=exc.code) from exc
    finally:
        if tmp_path:
            with contextlib.suppress(OSError):
                Path(tmp_path).unlink(missing_ok=True)

    stats = compute_video_stats(result)
    transcript = result.to_dict()
    text = result.text.strip() or "（视频里没有可识别的字幕）"

    async with WorkerSession() as session:
        report = await _load_report(session, task, report_id)
        report.transcript = transcript
        report.video_stats = stats
        report.media_duration_ms = result.duration_ms
        report.body = text[:30000]
        report.status = "TRANSCRIBING"
        report.error = None
        structure_task = await viral_service.queue_structure(
            session, report=report, user_id=created_by
        )
        report.structure_task_id = structure_task.id
        await session.commit()
        structure_task_id = str(structure_task.id)

    try:
        await get_storage().delete(media_key)
    except Exception:  # noqa: BLE001 - 对象清理失败不影响主流程
        log.warning("viral.video_cleanup_failed", report_id=str(report_id))

    log.info(
        "viral.transcribed",
        report_id=str(report_id),
        segments=len(result.segments),
        duration_ms=result.duration_ms,
        structure_task_id=structure_task_id,
    )
    return {
        "report_id": str(report_id),
        "segment_count": len(result.segments),
        "duration_ms": result.duration_ms,
        "structure_task_id": structure_task_id,
    }


@handler("viral_video_structure")
async def viral_video_structure(task: TaskContext) -> dict[str, Any]:
    """视频结构卡：viral.video_deconstruct，输出后进入既有 analyze_viral 链。"""
    report_id = _report_id(task)
    async with WorkerSession() as session:
        report = await _load_report(session, task, report_id)
        if not report.transcript:
            raise ValueError("视频字幕尚未就绪，不能生成视频结构卡")
        report.status = "STRUCTURING"
        report.error = None
        await session.commit()
        platform = report.platform
        title = report.title
        transcript = dict(report.transcript)
        stats = dict(report.video_stats or {})
        instruction = report.instruction
        created_by = report.created_by

    lines = _transcript_lines(transcript)
    duration_s = float(stats.get("duration_s") or (transcript.get("duration_ms") or 0) / 1000.0)
    structure_input: dict[str, Any] = {
        "platform": platform,
        "title": title,
        "duration_s": max(0.0, round(duration_s, 2)),
        "transcript": (lines or str(transcript.get("text") or ""))[:24000],
        "stats": stats,
    }
    if instruction:
        structure_input["instruction"] = instruction

    result = await run_recipe(
        workspace_id=task.workspace_id,
        task_type=task.task_type,
        created_by=task.created_by,
        recipe_key="viral.video_deconstruct",
        input_data=structure_input,
        task_id=task.id,
        goal=f"视频结构拆解: {title[:80]}",
        attempt=task.attempt,
    )
    structure = ViralVideoStructure.model_validate(result.output)

    async with WorkerSession() as session:
        report = await _load_report(session, task, report_id)
        report.video_structure = structure.model_dump(mode="json")
        report.status = "STRUCTURING"
        report.error = None
        analyze_task = await viral_service.enqueue_analyze_task(
            session, report=report, user_id=created_by
        )
        report.analyze_task_id = analyze_task.id
        await session.commit()
        analyze_task_id = str(analyze_task.id)

    log.info(
        "viral.video_structured",
        report_id=str(report_id),
        beats=len(structure.beats),
        analyze_task_id=analyze_task_id,
    )
    return {
        "report_id": str(report_id),
        "beat_count": len(structure.beats),
        "analyze_task_id": analyze_task_id,
    }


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
        media_kind = report.media_kind
        transcript = dict(report.transcript) if report.transcript else None
        video_structure = dict(report.video_structure) if report.video_structure else None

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
    if media_kind == "VIDEO":
        transcript_text = str((transcript or {}).get("text") or "").strip() or body
        if transcript_text:
            deconstruct_input["transcript"] = transcript_text[:24000]
        if video_structure:
            deconstruct_input["video_structure"] = video_structure

    deconstruct = await run_recipe(
        workspace_id=task.workspace_id,
        task_type=task.task_type,
        created_by=task.created_by,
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
        task_type=task.task_type,
        created_by=task.created_by,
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


def _validate_viral_draft(draft: Any, *, source_body: str) -> tuple[dict[str, Any], str | None]:
    """成稿后验：原创自检 + 母文复用 + AI 腔扫描；返回可落库报告与拒绝原因。"""
    reuse = reuse_report(source=source_body, variant=draft.body)
    slop = scan_slop(draft.body)
    originality = draft.originality_check.model_dump()
    report = {
        "reuse": reuse,
        "slop": {
            "score": int(slop["score"]),
            "risk": str(slop["risk"]),
            "hits": len(slop.get("hits") or []),
        },
        "structure_beats": len(draft.structure),
        "originality_check": originality,
    }
    failure: str | None = None
    if reuse["level"] == "COPY":
        failure = f"与原文连续相同 {reuse['longest_common_run']} 字"
    elif not draft.originality_check.rewritten_not_copied:
        failure = "模型自检未通过 rewritten_not_copied"
    elif not draft.originality_check.new_angle_added:
        failure = "模型自检未通过 new_angle_added"
    elif len(draft.structure) < 3:
        failure = "structure 节拍少于 3 条"
    return report, failure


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
        task_type=task.task_type,
        created_by=task.created_by,
        recipe_key="viral.draft",
        input_data=draft_input,
        task_id=task.id,
        goal=f"追爆款成稿: {str(angle_snapshot.get('title') or '')[:80]}",
        attempt=task.attempt,
    )
    draft = ViralDraftDoc.model_validate(result.output)
    guard_report, guard_failure = _validate_viral_draft(draft, source_body=body)
    if guard_failure:
        raise ValueError(f"viral.draft 后验守卫未通过：{guard_failure}")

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
                    "guard_report": guard_report,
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


__all__ = [
    "analyze_viral",
    "generate_viral_draft",
    "transcribe_viral_video",
    "viral_angles",
    "viral_video_structure",
]
