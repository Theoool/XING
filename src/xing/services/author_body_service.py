"""作者作品正文（P0）：公众号文章正文抓取 + 图文 CAPTION + 入队。

- **公众号正文**：复用 ``xing.viral.fetcher.fetch_viral_link``（SSRF 安全抓取 +
  公众号 ``#js_content`` 解析）→ 正文落 ``author_works.body_text``；
- **图文 CAPTION**：抖音图文（``media_kind=images``）的 ``desc`` 本身就是正文 →
  直接写 ``body_kind=CAPTION``；
- **入队**：``enqueue_body_fetch`` 给一篇公众号文章排一个 ``fetch_author_body`` 任务
  （``dedup_key=author-body:{work_id}``，幂等）；作者同步后只给最近的
  ``MAX_ENQUEUE_PER_SYNC`` 篇排，别一口气抓完历史。

失败不抛异常：记 ``body_error``（``FETCH_FAILED:<code>`` / ``TOO_SHORT``），让
任务正常结束；下次重新入队再试。
"""

from __future__ import annotations

import contextlib
import os
import tempfile
from datetime import UTC, datetime
from uuid import UUID

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from xing.models.author import (
    AuthorWork,
    AuthorWorkBodyKind,
    AuthorWorkBodySource,
    TrackedAuthor,
)
from xing.schemas.task import TaskCreate
from xing.services import task_service
from xing.viral.fetcher import ViralLinkError, fetch_viral_link
from xing.viral.media import MediaDownloadError, download_author_work_video
from xing.viral.transcribe import ViralAsrError, transcribe_video_file

log = structlog.get_logger(__name__)

#: 公众号正文至少多少字才算抓成功（更短通常意味着抓到导航/占位页）。
MIN_ARTICLE_CHARS = 200
#: 单次作者同步最多给几篇新文章排正文抓取。
MAX_ENQUEUE_PER_SYNC = 3
#: description 为空时，用正文前多少字兜底。
DESCRIPTION_FALLBACK_CHARS = 200

#: 入队任务类型。
TASK_TYPE = "fetch_author_body"
#: 抖音口播稿转写的任务类型（P1）。
TASK_TYPE_TRANSCRIBE = "transcribe_author_work"
#: 单次作者同步最多给几条新视频排转写（转写烧本机 CPU，别一口气全排）。
MAX_TRANSCRIBE_PER_SYNC = 2


def _now() -> datetime:
    return datetime.now(UTC)


def fill_caption_body(work: AuthorWork) -> bool:
    """抖音图文：``desc`` 即正文 → ``body_kind=CAPTION`` / ``body_source=DESC``。

    返回是否写入了。只处理 ``platform=douyin & media_kind=images`` 的作品。
    """
    if work.platform != "douyin" or work.media_kind != "images":
        return False
    text = (work.description or "").strip() or (work.title or "").strip()
    if not text:
        return False
    if work.body_kind == AuthorWorkBodyKind.CAPTION and work.body_text:
        return False
    work.body_text = text
    work.body_kind = AuthorWorkBodyKind.CAPTION
    work.body_source = AuthorWorkBodySource.DESC
    work.body_chars = len(text)
    work.body_fetched_at = _now()
    work.body_error = None
    return True


async def enqueue_body_fetch(
    session: AsyncSession, *, work: AuthorWork, created_by: UUID | None = None
) -> UUID | None:
    """给一篇公众号文章排 ``fetch_author_body`` 任务；不适用则返回 None。

    幂等：``dedup_key=author-body:{work_id}`` —— 同一篇重复入队返回同一条任务。
    """
    if work.platform != "wechat_mp" or work.media_kind != "article":
        return None
    if not (work.url or "").strip():
        return None
    if work.body_kind == AuthorWorkBodyKind.ARTICLE and work.body_text:
        return None
    # 失败的任务会挡住后来的入队 —— retry_aware_key 只在「上一条已经死了」时换键。
    dedup_key = await task_service.retry_aware_key(
        session, workspace_id=work.workspace_id, base=f"author-body:{work.id}"
    )
    task = await task_service.create_task(
        session,
        workspace_id=work.workspace_id,
        created_by=created_by,
        action_kind=TASK_TYPE,
        payload=TaskCreate(
            task_type=TASK_TYPE,
            priority=10,
            input={"work_id": str(work.id)},
            dedup_key=dedup_key,
        ),
    )
    return task.id


async def fetch_article_body(session: AsyncSession, *, work: AuthorWork) -> str:
    """抓一篇公众号文章的正文字节并写回 ``AuthorWork``。

    返回 ``FETCHED`` / ``SKIPPED``（已有正文或不适用）/ ``FAILED:<code>``。
    """
    if work.platform != "wechat_mp" or work.media_kind != "article":
        return "SKIPPED"
    if work.body_kind == AuthorWorkBodyKind.ARTICLE and work.body_text:
        return "SKIPPED"
    now = _now()
    try:
        fetched = await fetch_viral_link(work.url)
    except ViralLinkError as exc:
        work.body_error = f"FETCH_FAILED:{exc.code}"
        work.body_fetched_at = now
        return f"FAILED:{exc.code}"
    except Exception as exc:  # noqa: BLE001 - 抓取失败不能把任务打挂，记错误下次再试
        log.warning("author_body.fetch_failed", work_id=str(work.id), error=str(exc)[:200])
        work.body_error = "FETCH_FAILED:UNEXPECTED"
        work.body_fetched_at = now
        return "FAILED:UNEXPECTED"

    body = (fetched.body or "").strip()
    if len(body) < MIN_ARTICLE_CHARS:
        work.body_error = "TOO_SHORT"
        work.body_fetched_at = now
        return "FAILED:TOO_SHORT"

    work.body_text = body
    work.body_kind = AuthorWorkBodyKind.ARTICLE
    work.body_source = AuthorWorkBodySource.WECHAT_HTML
    work.body_chars = len(body)
    work.body_fetched_at = now
    work.body_error = None
    if not (work.description or "").strip():
        work.description = body[:DESCRIPTION_FALLBACK_CHARS]
    return "FETCHED"


def _needs_article_body(work: AuthorWork) -> bool:
    return (
        work.platform == "wechat_mp"
        and work.media_kind == "article"
        and bool((work.url or "").strip())
        and not (work.body_kind == AuthorWorkBodyKind.ARTICLE and work.body_text)
    )


async def enqueue_recent_article_bodies(
    session: AsyncSession, *, author: TrackedAuthor, works: list[AuthorWork]
) -> int:
    """作者同步后：给最近的公众号文章排正文抓取（最多 ``MAX_ENQUEUE_PER_SYNC`` 篇）。"""
    if author.platform != "wechat_mp":
        return 0
    queued = 0
    for work in works:
        if queued >= MAX_ENQUEUE_PER_SYNC:
            break
        if not _needs_article_body(work):
            continue
        task_id = await enqueue_body_fetch(session, work=work, created_by=author.created_by)
        if task_id is not None:
            queued += 1
    return queued


# --------------------------------------------------------------------------- 抖音口播稿（P1）


def video_urls(work: AuthorWork) -> list[str]:
    """从 ``media_urls`` 里取视频直链（去重、保序）。"""
    media = work.media_urls if isinstance(work.media_urls, dict) else {}
    urls: list[str] = []
    raw: list[object] = [media.get("video_url"), *(media.get("video_urls") or [])]
    for candidate in raw:
        if isinstance(candidate, str) and candidate and candidate not in urls:
            urls.append(candidate)
    return urls


def _needs_transcript(work: AuthorWork) -> bool:
    if work.platform != "douyin" or work.media_kind != "video":
        return False
    if work.body_kind == AuthorWorkBodyKind.TRANSCRIPT and work.body_text:
        return False
    return bool(video_urls(work))


async def enqueue_transcript(
    session: AsyncSession, *, work: AuthorWork, created_by: UUID | None = None
) -> UUID | None:
    """给一条抖音视频排 ``transcribe_author_work`` 任务；不适用则返回 None。"""
    if not _needs_transcript(work):
        return None
    dedup_key = await task_service.retry_aware_key(
        session, workspace_id=work.workspace_id, base=f"author-transcript:{work.id}"
    )
    task = await task_service.create_task(
        session,
        workspace_id=work.workspace_id,
        created_by=created_by,
        action_kind=TASK_TYPE_TRANSCRIBE,
        payload=TaskCreate(
            task_type=TASK_TYPE_TRANSCRIBE,
            priority=10,
            input={"work_id": str(work.id)},
            dedup_key=dedup_key,
        ),
    )
    return task.id


async def enqueue_recent_transcripts(
    session: AsyncSession, *, author: TrackedAuthor, works: list[AuthorWork]
) -> int:
    """作者同步后：给最近的新视频排口播稿转写（最多 ``MAX_TRANSCRIBE_PER_SYNC`` 条）。"""
    if author.platform != "douyin":
        return 0
    queued = 0
    for work in works:
        if queued >= MAX_TRANSCRIBE_PER_SYNC:
            break
        if not _needs_transcript(work):
            continue
        task_id = await enqueue_transcript(session, work=work, created_by=author.created_by)
        if task_id is not None:
            queued += 1
    return queued


async def transcribe_video_urls(urls: list[str]) -> tuple[str | None, str | None]:
    """下载视频 → faster-whisper 本地转写。返回 ``(text, error)``，不碰 DB。

    失败返回 ``(None, 错误码)``，绝不抛异常：调用方把 error 写进 ``body_error``
    再决定要不要重试。
    """
    tmp_path = ""
    try:
        data, _mime = await download_author_work_video(urls)
        with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as handle:
            handle.write(data)
            tmp_path = handle.name
        result = await transcribe_video_file(tmp_path)
    except MediaDownloadError as exc:
        return None, f"VIDEO_DOWNLOAD_FAILED:{str(exc)[:100]}"
    except ViralAsrError as exc:
        return None, f"ASR_FAILED:{exc.code}"
    except Exception as exc:  # noqa: BLE001 - 转写失败记错误码，不抛
        log.warning("author_body.transcribe_failed", error=str(exc)[:200])
        return None, "TRANSCRIBE_FAILED:UNEXPECTED"
    finally:
        if tmp_path:
            with contextlib.suppress(OSError):
                os.unlink(tmp_path)
    text = (result.text or "").strip()
    if not text:
        return None, "EMPTY_TRANSCRIPT"
    return text, None


def apply_transcript(work: AuthorWork, *, text: str | None, error: str | None) -> str:
    """把转写结果写回 ``work``（成功 → TRANSCRIPT/WHISPER；失败 → ``body_error``）。"""
    now = _now()
    work.body_fetched_at = now
    if text:
        work.body_text = text
        work.body_kind = AuthorWorkBodyKind.TRANSCRIPT
        work.body_source = AuthorWorkBodySource.WHISPER
        work.body_chars = len(text)
        work.body_error = None
        return "TRANSCRIBED"
    work.body_error = error or "TRANSCRIBE_FAILED"
    return f"FAILED:{work.body_error}"


async def enqueue_work_body(
    session: AsyncSession, *, work: AuthorWork, created_by: UUID | None = None
) -> UUID | None:
    """按作品类型派发：公众号文章 → 抓正文；抖音视频 → 转写口播稿；其余 None。"""
    if work.platform == "wechat_mp":
        return await enqueue_body_fetch(session, work=work, created_by=created_by)
    if work.platform == "douyin" and work.media_kind == "video":
        return await enqueue_transcript(session, work=work, created_by=created_by)
    return None


async def auto_enqueue_for_author_sync(*, author: TrackedAuthor, works: list[AuthorWork]) -> int:
    """作者同步后自动排正文/转写任务（公众号文章 → 抓正文；抖音视频 → 口播稿）。

    用独立的 workspace-scoped 会话：browser-agent 会话不是 workspace 成员，
    直接写 ``tasks`` 会被 RLS 挡（与 ``_auto_chase_new_works`` 同一理由）。
    """
    if not works or author.created_by is None:
        return 0
    if author.platform not in ("wechat_mp", "douyin"):
        return 0
    from xing.db.worker import WorkerSession, bind_worker_tenant

    try:
        with bind_worker_tenant(workspace_id=author.workspace_id, user_id=author.created_by):
            async with WorkerSession() as wsession:
                queued = await enqueue_recent_article_bodies(
                    wsession, author=author, works=works
                )
                if author.collect_transcripts:
                    queued += await enqueue_recent_transcripts(
                        wsession, author=author, works=works
                    )
                return queued
    except Exception:  # noqa: BLE001 - 排正文失败不能影响同步提交
        log.warning("author.body_enqueue_failed", author_id=str(author.id))
        return 0


__all__ = [
    "MAX_ENQUEUE_PER_SYNC",
    "MAX_TRANSCRIBE_PER_SYNC",
    "MIN_ARTICLE_CHARS",
    "TASK_TYPE",
    "TASK_TYPE_TRANSCRIBE",
    "apply_transcript",
    "auto_enqueue_for_author_sync",
    "enqueue_body_fetch",
    "enqueue_recent_article_bodies",
    "enqueue_recent_transcripts",
    "enqueue_transcript",
    "enqueue_work_body",
    "fetch_article_body",
    "fill_caption_body",
    "transcribe_video_urls",
    "video_urls",
]
