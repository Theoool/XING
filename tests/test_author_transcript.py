"""P1：抖音口播稿（转写任务 + 自动排队 + 失败记错）。"""

from __future__ import annotations

from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from tests.test_author_agent_routes import _account, _create_author, _pair
from xing.core.config import settings
from xing.db.session import SessionLocal, bind_rls
from xing.db.worker import privileged_worker_session
from xing.models.author import AuthorWork
from xing.services import author_body_service
from xing.viral.media import MediaDownloadError
from xing.viral.transcribe import TranscriptResult, TranscriptSegment
from xing.worker import queue, runner

API = "/api/v1"
VIDEO_URL = "https://v9-dy.example/video.mp4"
TRANSCRIPT = "这是口播稿。" * 20


@pytest.fixture
async def workspace(client: AsyncClient):
    response = await client.post(f"{API}/workspaces", json={"name": f"pytest-tr-{uuid4()}"})
    assert response.status_code == 201, response.text
    created = response.json()
    yield created
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(text("delete from workspaces where id = :id"), {"id": created["id"]})
    await admin.dispose()


async def _run_once(workspace_id: str) -> bool:
    async with privileged_worker_session() as session:
        task = await queue.claim_one(session, worker_id="tr-test", workspace_id=workspace_id)
        await session.commit()
    if task is None:
        return False
    outcome = await runner.run_task(task.id, worker_id="tr-test")
    assert outcome.status in {"SUCCEEDED", "SKIPPED"}, outcome
    return True


async def _insert_video_work(workspace: dict, author_id: str) -> str:
    async with SessionLocal() as session:
        await bind_rls(session, user_id=workspace["created_by"], workspace_id=workspace["id"])
        work = AuthorWork(
            workspace_id=workspace["id"],
            author_id=author_id,
            platform="douyin",
            platform_work_id="dy-video-1",
            url="https://www.douyin.com/video/1",
            title="一条视频",
            description="",
            media_kind="video",
            media_urls={"video_url": VIDEO_URL},
        )
        session.add(work)
        await session.commit()
        await session.refresh(work)
        return str(work.id)


def _fake_result() -> TranscriptResult:
    return TranscriptResult(
        segments=[TranscriptSegment(start_ms=0, end_ms=1500, text=TRANSCRIPT)],
        language="zh",
        duration_ms=1500,
        provider="stub",
    )


async def test_video_body_fetch_dispatches_to_transcribe_task(
    client: AsyncClient, workspace: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = workspace["id"]
    author_id = await _create_author(ws)  # douyin 作者
    work_id = await _insert_video_work(workspace, author_id)

    called: list[list[str]] = []

    async def fake_download(urls: list[str]) -> tuple[bytes, str]:
        called.append(list(urls))
        return b"fake-video-bytes", "video/mp4"

    async def fake_transcribe(path: str) -> TranscriptResult:
        assert path
        return _fake_result()

    monkeypatch.setattr(author_body_service, "download_author_work_video", fake_download)
    monkeypatch.setattr(author_body_service, "transcribe_video_file", fake_transcribe)

    resp = await client.post(
        f"{API}/workspaces/{ws}/authors/{author_id}/works/{work_id}/body/fetch"
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["queued"] is True

    tasks = await client.get(
        f"{API}/workspaces/{ws}/tasks", params={"task_type": "transcribe_author_work"}
    )
    assert len(tasks.json()) == 1

    assert await _run_once(ws) is True
    assert called == [[VIDEO_URL]]

    body = await client.get(f"{API}/workspaces/{ws}/authors/{author_id}/works/{work_id}/body")
    payload = body.json()
    assert payload["body_kind"] == "TRANSCRIPT"
    assert payload["body_source"] == "WHISPER"
    assert payload["body_text"] == TRANSCRIPT
    assert payload["body_chars"] == len(TRANSCRIPT)
    assert payload["body_error"] is None


async def test_transcript_failure_records_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def boom(urls: list[str]) -> tuple[bytes, str]:
        raise MediaDownloadError("视频下载失败：HTTP 403")

    monkeypatch.setattr(author_body_service, "download_author_work_video", boom)

    text, error = await author_body_service.transcribe_video_urls([VIDEO_URL])
    assert text is None
    assert error is not None and error.startswith("VIDEO_DOWNLOAD_FAILED")

    work = AuthorWork(platform="douyin", media_kind="video", description="")
    result = author_body_service.apply_transcript(work, text=text, error=error)
    assert result.startswith("FAILED:")
    assert work.body_error == error
    assert work.body_text is None
    assert work.body_kind is None


async def test_author_sync_auto_enqueues_transcript_when_enabled(
    client: AsyncClient, workspace: dict
) -> None:
    ws = workspace["id"]
    device_id, token = await _pair(client, ws)
    await _account(client, ws, device_id)
    author_id = await _create_author(ws)
    headers = {"Authorization": f"Bearer {token}"}

    # 默认 collect_transcripts=false：同步不排转写
    claim = await client.post(f"{API}/browser-agent/author-sync/claim", headers=headers)
    job = claim.json()
    assert job is not None
    done = await client.post(
        f"{API}/browser-agent/author-sync/{job['id']}/complete",
        headers=headers,
        json={
            "lease_id": job["lease_id"],
            "fencing_token": job["fencing_token"],
            "outcome": "SUCCEEDED",
            "items": [
                {
                    "work_id": "dy-auto-1",
                    "url": "https://www.douyin.com/video/1",
                    "title": "第一条",
                    "media": {"video_url": VIDEO_URL},
                }
            ],
            "has_more": False,
        },
    )
    assert done.status_code == 200, done.text
    none_yet = await client.get(
        f"{API}/workspaces/{ws}/tasks", params={"task_type": "transcribe_author_work"}
    )
    assert none_yet.json() == []

    # 打开「口播稿」开关 → 再同步带来的新视频自动排转写
    patched = await client.patch(
        f"{API}/workspaces/{ws}/authors/{author_id}", json={"collect_transcripts": True}
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["collect_transcripts"] is True

    again = await client.post(f"{API}/workspaces/{ws}/authors/{author_id}/sync")
    assert again.status_code == 202, again.text
    claim2 = await client.post(f"{API}/browser-agent/author-sync/claim", headers=headers)
    job2 = claim2.json()
    assert job2 is not None
    done2 = await client.post(
        f"{API}/browser-agent/author-sync/{job2['id']}/complete",
        headers=headers,
        json={
            "lease_id": job2["lease_id"],
            "fencing_token": job2["fencing_token"],
            "outcome": "SUCCEEDED",
            "items": [
                {
                    "work_id": "dy-auto-2",
                    "url": "https://www.douyin.com/video/2",
                    "title": "第二条",
                    "media": {"video_url": VIDEO_URL},
                }
            ],
            "has_more": False,
        },
    )
    assert done2.status_code == 200, done2.text

    tasks = await client.get(
        f"{API}/workspaces/{ws}/tasks", params={"task_type": "transcribe_author_work"}
    )
    rows = tasks.json()
    assert len(rows) == 1
    assert rows[0]["input"]["work_id"]
