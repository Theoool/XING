"""一键追爆款（chase_viral）的应用服务：创建、读模型、指定角度重出。"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.errors import ApiError
from xing.models.author import AuthorWork, TrackedAuthor
from xing.models.task import Task
from xing.models.viral import ViralReport
from xing.schemas.task import TaskCreate, TaskOut
from xing.schemas.viral import (
    ViralAngle,
    ViralGeneCard,
    ViralGenerateRequest,
    ViralLinkFetchOut,
    ViralLinkFetchRequest,
    ViralReportCreate,
    ViralReportOut,
    ViralReportSummary,
    ViralVideoStructure,
)
from xing.services import task_service
from xing.storage import get_storage
from xing.viral import pick_angle
from xing.viral.fetcher import FetchedViralLink, ViralLinkError, fetch_viral_link
from xing.viral.scoring import content_signals

_TERMINAL_FAILURE = ("FAILED", "CANCELLED")

_VIDEO_EXTENSIONS = {
    ".mp4",
    ".mov",
    ".m4v",
    ".webm",
    ".mkv",
    ".avi",
    ".flv",
    ".mp3",
    ".m4a",
    ".wav",
    ".flac",
    ".aac",
    ".ogg",
}
_VIDEO_MIME_TO_EXT = {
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


async def _task_map(session: AsyncSession, reports: list[ViralReport]) -> dict[UUID, Task]:
    ids = {
        task_id
        for report in reports
        for task_id in (
            report.video_task_id,
            report.structure_task_id,
            report.analyze_task_id,
            report.angles_task_id,
            report.draft_task_id,
        )
        if task_id is not None
    }
    if not ids:
        return {}
    rows = (await session.execute(select(Task).where(Task.id.in_(ids)))).scalars().all()
    return {task.id: task for task in rows}


def _task_error(task: Task, stage: str) -> dict:
    detail = dict(task.error) if isinstance(task.error, dict) else {}
    detail.update({"stage": stage, "task_id": str(task.id), "task_status": task.status})
    return detail


def _effective_status(report: ViralReport, tasks: dict[UUID, Task]) -> tuple[str, dict | None]:
    """持久状态 + 关联任务终态 → 对外状态。

    handler 没机会写 FAILED（重试耗尽由 runner 落终态），所以读取时看任务：
    分析阶段的任务失败 → 整份报告 FAILED；草稿任务失败 → 同样 FAILED 并标 stage=draft。
    """
    status = report.status
    error = report.error

    def _failed(task_id: UUID | None, stage: str) -> tuple[str, dict] | None:
        if task_id is None:
            return None
        task = tasks.get(task_id)
        if task is not None and task.status in _TERMINAL_FAILURE:
            return "FAILED", _task_error(task, stage)
        return None

    if status in ("QUEUED", "TRANSCRIBING"):
        hit = _failed(report.video_task_id, "transcribe") or _failed(
            report.structure_task_id, "structure"
        )
        if hit is not None:
            return hit
    if status == "STRUCTURING":
        hit = _failed(report.structure_task_id, "structure")
        if hit is not None:
            return hit
    if status in ("QUEUED", "ANALYZING"):
        # ANALYZING 同时覆盖「拆解任务在跑」与「拆解完成、角度任务在排队」两段。
        hit = _failed(report.analyze_task_id, "analyze") or _failed(report.angles_task_id, "angles")
        if hit is not None:
            return hit
    if status == "ANGLING":
        hit = _failed(report.angles_task_id, "angles")
        if hit is not None:
            return hit
    if status in ("ANGLES_READY", "GENERATING"):
        hit = _failed(report.draft_task_id, "draft")
        if hit is not None:
            return hit
    return status, error


def _out(report: ViralReport, tasks: dict[UUID, Task]) -> ViralReportOut:
    status, error = _effective_status(report, tasks)
    breakdown = dict(report.score_breakdown or {})
    gene_card = ViralGeneCard.model_validate(report.gene_card) if report.gene_card else None
    angles = [ViralAngle.model_validate(item) for item in (report.angles or [])]
    video_structure = (
        ViralVideoStructure.model_validate(report.video_structure)
        if report.video_structure
        else None
    )
    return ViralReportOut(
        id=report.id,
        workspace_id=report.workspace_id,
        status=status,  # type: ignore[arg-type]
        media_kind=report.media_kind,  # type: ignore[arg-type]
        platform=report.platform,
        source_url=report.source_url,
        title=report.title,
        body=report.body,
        author=report.author,
        metrics=dict(report.metrics or {}),
        viral_score=float(report.viral_score) if report.viral_score is not None else None,
        tier=breakdown.get("tier"),
        score_breakdown=breakdown,
        signals=content_signals(report.title, report.body),
        gene_card=gene_card,
        angles=angles,
        recommended_angle_id=report.recommended_angle_id,
        selected_angle_id=report.selected_angle_id,
        auto_generate=report.auto_generate,
        content_id=report.content_id,
        video_task_id=report.video_task_id,
        structure_task_id=report.structure_task_id,
        analyze_task_id=report.analyze_task_id,
        angles_task_id=report.angles_task_id,
        draft_task_id=report.draft_task_id,
        error=error,
        media_mime=report.media_mime,
        media_size=report.media_size,
        media_duration_ms=report.media_duration_ms,
        transcript=dict(report.transcript) if report.transcript else None,
        video_stats=dict(report.video_stats) if report.video_stats else None,
        video_structure=video_structure,
        created_at=report.created_at,
        updated_at=report.updated_at,
    )


def _summary(report: ViralReport, tasks: dict[UUID, Task]) -> ViralReportSummary:
    status, _error = _effective_status(report, tasks)
    breakdown = report.score_breakdown or {}
    return ViralReportSummary(
        id=report.id,
        status=status,  # type: ignore[arg-type]
        media_kind=report.media_kind,  # type: ignore[arg-type]
        platform=report.platform,
        title=report.title,
        author=report.author,
        viral_score=float(report.viral_score) if report.viral_score is not None else None,
        tier=breakdown.get("tier"),
        content_id=report.content_id,
        angles_count=len(report.angles or []),
        created_at=report.created_at,
        updated_at=report.updated_at,
    )


async def _load_report(
    session: AsyncSession, *, workspace_id: UUID, report_id: UUID
) -> ViralReport:
    report = await session.scalar(
        select(ViralReport).where(
            ViralReport.id == report_id,
            ViralReport.workspace_id == workspace_id,
        )
    )
    if report is None:
        raise ApiError(404, "VIRAL_REPORT_NOT_FOUND", "爆款报告不存在")
    return report


def _link_out(fetched: FetchedViralLink) -> ViralLinkFetchOut:
    return ViralLinkFetchOut(
        platform=fetched.platform,
        source_url=fetched.source_url,
        final_url=fetched.final_url,
        title=fetched.title,
        body=fetched.body,
        author=fetched.author,
        metrics=dict(fetched.metrics),
        published_at=fetched.published_at,
        confidence=fetched.confidence,
        warnings=list(fetched.warnings),
        adapter=fetched.adapter,
    )


async def fetch_link_preview(payload: ViralLinkFetchRequest) -> ViralLinkFetchOut:
    """读取一条爆款链接并返回预览（不落库）；失败抛 422 problem。"""
    try:
        fetched = await fetch_viral_link(payload.url)
    except ViralLinkError as exc:
        raise ApiError(422, exc.code, str(exc)) from exc
    return _link_out(fetched)


async def create_report(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    payload: ViralReportCreate,
) -> ViralReportOut:
    """一键追爆款入口：落报告 + 排 analyze_viral 任务（分析完自动排草稿）。

    只给 ``source_url`` 时先抓取链接补齐标题/正文/作者/指标；标题正文已给但没给
    ``metrics`` 时也会尝试抓一次补指标（失败不阻塞创建）。
    """
    title = payload.title
    body = payload.body
    author = payload.author
    platform = payload.platform
    metrics = payload.metrics.model_dump(exclude_none=True) if payload.metrics else {}

    if payload.source_url and (not (title and body) or payload.metrics is None):
        fetched: FetchedViralLink | None = None
        try:
            fetched = await fetch_viral_link(payload.source_url)
        except ViralLinkError as exc:
            if not (title and body):
                raise ApiError(422, exc.code, str(exc)) from exc
        if fetched is not None:
            title = title or fetched.title
            body = body or fetched.body
            author = author or fetched.author
            if platform == "generic" and fetched.platform != "generic":
                platform = fetched.platform
            if not metrics and fetched.metrics:
                metrics = dict(fetched.metrics)

    if not title or not body:
        raise ApiError(422, "VIRAL_CONTENT_REQUIRED", "需要标题和正文，或者一个可以抓取的爆款链接")
    title = title[:300]
    body = body[:30000]

    report = ViralReport(
        workspace_id=workspace_id,
        created_by=user_id,
        status="QUEUED",
        platform=platform,
        source_url=payload.source_url,
        title=title,
        body=body,
        author=author,
        metrics=metrics,
        auto_generate=payload.auto_generate,
        instruction=payload.instruction,
        target_chars=payload.target_chars,
    )
    session.add(report)
    await session.flush()

    task = await task_service.create_task(
        session,
        workspace_id=workspace_id,
        created_by=user_id,
        action_kind="analyze_viral",
        payload=TaskCreate(
            task_type="analyze_viral",
            input={"report_id": str(report.id)},
            dedup_key=f"viral:{report.id}:analyze",
        ),
    )
    report.analyze_task_id = task.id
    await session.flush()
    await session.refresh(report)
    return _out(report, {})


async def list_reports(
    session: AsyncSession, *, workspace_id: UUID, limit: int = 50
) -> list[ViralReportSummary]:
    rows = (
        (
            await session.execute(
                select(ViralReport)
                .where(ViralReport.workspace_id == workspace_id)
                .order_by(ViralReport.created_at.desc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    reports = list(rows)
    tasks = await _task_map(session, reports)
    return [_summary(report, tasks) for report in reports]


async def get_report(
    session: AsyncSession, *, workspace_id: UUID, report_id: UUID
) -> ViralReportOut:
    report = await _load_report(session, workspace_id=workspace_id, report_id=report_id)
    tasks = await _task_map(session, [report])
    return _out(report, tasks)


def _video_ext(filename: str, mime: str) -> str:
    ext = Path(filename or "").suffix.lower()
    if ext in _VIDEO_EXTENSIONS:
        return ext
    mapped = _VIDEO_MIME_TO_EXT.get((mime or "").split(";")[0].strip().lower())
    if mapped:
        return mapped
    raise ApiError(
        422,
        "VIRAL_VIDEO_TYPE_INVALID",
        "只支持 mp4 / mov / webm / mkv 视频，或 mp3 / m4a / wav 音频",
    )


async def create_video_report(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    filename: str,
    mime: str,
    data: bytes,
    title: str | None = None,
    platform: str = "generic",
    instruction: str | None = None,
) -> ViralReportOut:
    """上传本地视频：存对象存储 → 落报告 → 排 transcribe_viral_video 任务。"""
    if not data:
        raise ApiError(422, "VIRAL_VIDEO_EMPTY", "上传的视频是空文件")
    ext = _video_ext(filename, mime)
    clean_mime = (mime or "application/octet-stream").split(";")[0].strip().lower()
    clean_title = ((title or "").strip() or Path(filename).stem.strip() or "上传的视频")[:300]
    clean_platform = (platform or "generic").strip()[:40] or "generic"
    key = f"viral-video/{workspace_id}/{uuid4().hex}{ext}"
    await get_storage().put(key, data, content_type=clean_mime)

    report = ViralReport(
        workspace_id=workspace_id,
        created_by=user_id,
        status="QUEUED",
        media_kind="VIDEO",
        platform=clean_platform,
        title=clean_title,
        body="（视频待转写）",
        metrics={},
        auto_generate=True,
        instruction=(instruction or "").strip()[:2000] or None,
        media_key=key,
        media_mime=clean_mime,
        media_size=len(data),
    )
    session.add(report)
    await session.flush()
    task = await task_service.create_task(
        session,
        workspace_id=workspace_id,
        created_by=user_id,
        action_kind="transcribe_viral_video",
        payload=TaskCreate(
            task_type="transcribe_viral_video",
            input={"report_id": str(report.id)},
            dedup_key=f"viral:{report.id}:video",
        ),
    )
    report.video_task_id = task.id
    await session.flush()
    await session.refresh(report)
    return _out(report, {})


async def queue_video_transcribe(
    session: AsyncSession, *, report: ViralReport, user_id: UUID
) -> TaskOut:
    """作者作品视频入库后：排队 ``transcribe_viral_video``（与上传路径同一 dedup_key）。"""
    return await task_service.create_task(
        session,
        workspace_id=report.workspace_id,
        created_by=user_id,
        action_kind="transcribe_viral_video",
        payload=TaskCreate(
            task_type="transcribe_viral_video",
            input={"report_id": str(report.id)},
            dedup_key=f"viral:{report.id}:video",
        ),
    )


_AUTHOR_WORK_METRIC_KEYS = ("likes", "comments", "shares", "saves", "views")


async def create_report_from_author_work(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    author: TrackedAuthor,
    work: AuthorWork,
    stats: dict[str, Any] | None = None,
) -> tuple[ViralReport, UUID | None]:
    """从作者作品「追爆款」：落一份 viral_report，再排 ingest_author_work（有视频）
    或 analyze_viral（纯文本）。同一作品重复追 → 返回已存在的那份（幂等）。
    """
    existing = await session.scalar(
        select(ViralReport)
        .where(ViralReport.workspace_id == workspace_id, ViralReport.author_work_id == work.id)
        .order_by(ViralReport.created_at.desc())
        .limit(1)
    )
    if existing is not None and existing.status != "FAILED":
        return existing, existing.video_task_id or existing.analyze_task_id

    media = dict(work.media_urls or {})
    has_video = bool(media.get("video_url") or media.get("video_urls"))
    metrics: dict[str, Any] = {
        key: int(value)
        for key, value in (stats or {}).items()
        if key in _AUTHOR_WORK_METRIC_KEYS and isinstance(value, (int, float))
    }
    if work.published_at is not None:
        age_hours = (datetime.now(UTC) - work.published_at).total_seconds() / 3600.0
        if age_hours > 0:
            metrics["age_hours"] = round(min(age_hours, 24.0 * 365), 2)

    title = (work.title or work.description or f"作品 {work.platform_work_id}").strip()[:300]
    if not title:
        title = f"作品 {work.platform_work_id}"
    # 正文：优先用作者同步下来的正文（公众号文章正文 / 抖音口播稿 / 图文 desc）；
    # 没有才退回摘要；最后才走链接解析补全文。
    body = (work.body_text or work.description or work.title or "").strip()
    author_name = author.nickname or None

    if not has_video and work.url and not work.body_text:
        # 文本型作品（公众号文章等）列表里只有标题 / 摘要 → 用既有链接解析补全文。
        # 解析失败不阻塞：退回摘要 / 标题，让 analyze_viral 照常跑。
        try:
            fetched = await fetch_viral_link(work.url)
        except ViralLinkError:
            fetched = None
        if fetched is not None:
            if fetched.title.strip():
                title = fetched.title.strip()[:300]
            if fetched.body.strip():
                body = fetched.body.strip()
            if not author_name and fetched.author:
                author_name = fetched.author
    if not body:
        body = "（视频待转写）" if has_video else title
    body = body[:30000]

    report = ViralReport(
        workspace_id=workspace_id,
        created_by=user_id,
        status="QUEUED",
        media_kind="VIDEO" if has_video else "TEXT",
        platform=(author.platform or "generic")[:40],
        source_url=work.url,
        title=title,
        body=body,
        author=author_name,
        metrics=metrics,
        auto_generate=True,
        author_work_id=work.id,
    )
    session.add(report)
    await session.flush()
    if has_video:
        task = await task_service.create_task(
            session,
            workspace_id=workspace_id,
            created_by=user_id,
            action_kind="ingest_author_work",
            payload=TaskCreate(
                task_type="ingest_author_work",
                input={"report_id": str(report.id)},
                dedup_key=f"viral:{report.id}:ingest",
            ),
        )
        report.video_task_id = task.id
    else:
        task = await task_service.create_task(
            session,
            workspace_id=workspace_id,
            created_by=user_id,
            action_kind="analyze_viral",
            payload=TaskCreate(
                task_type="analyze_viral",
                input={"report_id": str(report.id)},
                dedup_key=f"viral:{report.id}:analyze",
            ),
        )
        report.analyze_task_id = task.id
    await session.flush()
    await session.refresh(report)
    return report, task.id


async def queue_structure(
    session: AsyncSession,
    *,
    report: ViralReport,
    user_id: UUID,
) -> TaskOut:
    """字幕就绪后排队：viral.video_deconstruct（视频结构卡）。"""
    upstream = report.video_task_id
    return await task_service.create_task(
        session,
        workspace_id=report.workspace_id,
        created_by=user_id,
        action_kind="viral_video_structure",
        payload=TaskCreate(
            task_type="viral_video_structure",
            input={"report_id": str(report.id)},
            depends_on=[upstream] if upstream else [],
            dedup_key=f"viral:{report.id}:structure",
        ),
    )


async def enqueue_analyze_task(
    session: AsyncSession,
    *,
    report: ViralReport,
    user_id: UUID,
) -> TaskOut:
    """结构卡就绪后进入既有的 analyze_viral 链（基因卡 → 角度 → 成稿）。"""
    upstream = report.structure_task_id or report.video_task_id
    return await task_service.create_task(
        session,
        workspace_id=report.workspace_id,
        created_by=user_id,
        action_kind="analyze_viral",
        payload=TaskCreate(
            task_type="analyze_viral",
            input={"report_id": str(report.id)},
            depends_on=[upstream] if upstream else [],
            dedup_key=f"viral:{report.id}:analyze",
        ),
    )


async def queue_angles(
    session: AsyncSession,
    *,
    report: ViralReport,
    user_id: UUID,
) -> TaskOut:
    """拆解完成后排 viral_angles 任务（一个任务只跑一个 Recipe）。"""
    return await task_service.create_task(
        session,
        workspace_id=report.workspace_id,
        created_by=user_id,
        action_kind="viral_angles",
        payload=TaskCreate(
            task_type="viral_angles",
            input={"report_id": str(report.id)},
            depends_on=[report.analyze_task_id] if report.analyze_task_id else [],
            dedup_key=f"viral:{report.id}:angles",
        ),
    )


async def queue_draft(
    session: AsyncSession,
    *,
    report: ViralReport,
    user_id: UUID,
    angle_id: str,
) -> TaskOut:
    """排 generate_viral_draft 任务。同一角度幂等；旧任务失败后换键重新排队。"""
    base_key = f"viral:{report.id}:draft:{angle_id}"
    existing = await session.scalar(
        select(Task).where(
            Task.workspace_id == report.workspace_id,
            Task.dedup_key == base_key,
        )
    )
    dedup_key = base_key
    if existing is not None and existing.status in _TERMINAL_FAILURE:
        dedup_key = f"{base_key}:{existing.id}"
    upstream = report.angles_task_id or report.analyze_task_id
    return await task_service.create_task(
        session,
        workspace_id=report.workspace_id,
        created_by=user_id,
        action_kind="generate_viral_draft",
        payload=TaskCreate(
            task_type="generate_viral_draft",
            input={"report_id": str(report.id), "angle_id": angle_id},
            depends_on=[upstream] if upstream else [],
            dedup_key=dedup_key,
        ),
    )


async def request_generation(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    report_id: UUID,
    payload: ViralGenerateRequest,
) -> ViralReportOut:
    """按指定角度（缺省 = 当前/推荐角度）重出成稿。"""
    report = await _load_report(session, workspace_id=workspace_id, report_id=report_id)
    angles = list(report.angles or [])
    if not angles:
        raise ApiError(409, "VIRAL_NOT_READY", "爆款拆解尚未完成，暂时不能生成成稿")

    requested = (payload.angle_id or "").strip() or None
    target = requested or report.selected_angle_id or report.recommended_angle_id
    angle = pick_angle(angles, target)
    if angle is None and requested is not None:
        raise ApiError(400, "VIRAL_ANGLE_NOT_FOUND", f"角度不存在: {requested}")
    if angle is None:
        angle = pick_angle(angles, None)
    if angle is None:
        raise ApiError(409, "VIRAL_NOT_READY", "没有可用角度")

    angle_id = str(angle["id"])
    if payload.instruction is not None:
        report.instruction = payload.instruction.strip() or None
    if payload.target_chars is not None:
        report.target_chars = payload.target_chars

    task = await queue_draft(session, report=report, user_id=user_id, angle_id=angle_id)
    report.selected_angle_id = angle_id
    report.draft_task_id = task.id
    if report.status in ("FAILED", "DRAFT_READY"):
        report.status = "ANGLES_READY"
    report.error = None
    await session.flush()
    await session.refresh(report)
    tasks = await _task_map(session, [report])
    return _out(report, tasks)


__all__ = [
    "create_report",
    "create_video_report",
    "enqueue_analyze_task",
    "fetch_link_preview",
    "get_report",
    "list_reports",
    "queue_angles",
    "queue_structure",
    "queue_draft",
    "request_generation",
]
