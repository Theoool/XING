"""作者作品正文的 worker handlers：

- ``fetch_author_body``：抓公众号文章正文（``fetch_viral_link`` → ``body_text``）；
- ``transcribe_author_work``：抖音视频口播稿（下载视频 → faster-whisper → ``body_text``）。

两者都是「先落 ``body_error`` 再抛」：失败按退避重试，耗尽后任务 ``FAILED``；
下一次入队时 ``retry_aware_key`` 会换新键（否则失败任务会把后来的请求永久吃掉）。
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from xing.core.errors import NonRetryableError
from xing.db.worker import WorkerSession
from xing.models.author import AuthorWork, AuthorWorkBodyKind
from xing.services import author_body_service
from xing.worker.context import TaskContext
from xing.worker.handlers import handler


def _work_id(task: TaskContext) -> UUID:
    raw = task.input.get("work_id")
    try:
        return UUID(str(raw))
    except (TypeError, ValueError) as exc:
        raise NonRetryableError(
            f"{task.task_type} 需要合法的 work_id：{raw!r}", code="MISSING_WORK_ID"
        ) from exc


@handler("fetch_author_body")
async def fetch_author_body(task: TaskContext) -> dict[str, Any]:
    work_id = _work_id(task)
    async with WorkerSession() as session:
        work = await session.get(AuthorWork, work_id)
        if work is None or work.workspace_id != task.workspace_id:
            raise NonRetryableError("作者作品不存在", code="AUTHOR_WORK_MISSING")
        result = await author_body_service.fetch_article_body(session, work=work)
    # 失败先落库（body_error）再抛：让 worker 按退避重试；重试耗尽 → FAILED，
    # 下一次入队时 retry_aware_key 会换成新键（否则失败任务会把后来的请求永久吃掉）。
    if result.startswith("FAILED:"):
        raise RuntimeError(f"fetch_author_body {result}")
    return {"work_id": str(work_id), "result": result}


@handler("transcribe_author_work")
async def transcribe_author_work(task: TaskContext) -> dict[str, Any]:
    """抖音视频口播稿：下载视频 → 转写 → 写回 body_*（转写期间不占 DB 会话）。"""
    work_id = _work_id(task)
    async with WorkerSession() as session:
        work = await session.get(AuthorWork, work_id)
        if work is None or work.workspace_id != task.workspace_id:
            raise NonRetryableError("作者作品不存在", code="AUTHOR_WORK_MISSING")
        if work.body_kind == AuthorWorkBodyKind.TRANSCRIPT and work.body_text:
            return {"work_id": str(work_id), "result": "SKIPPED"}
        urls = author_body_service.video_urls(work)

    if not urls:
        text: str | None = None
        error: str | None = "NO_VIDEO_URL"
    else:
        text, error = await author_body_service.transcribe_video_urls(urls)

    async with WorkerSession() as session:
        row = await session.get(AuthorWork, work_id)
        if row is None:
            raise NonRetryableError("作者作品不存在", code="AUTHOR_WORK_MISSING")
        result = author_body_service.apply_transcript(row, text=text, error=error)
    if result.startswith("FAILED:"):
        raise RuntimeError(f"transcribe_author_work {result}")
    return {"work_id": str(work_id), "result": result}
