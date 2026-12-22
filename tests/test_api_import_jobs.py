"""统一批量导入：多 URL、多文件、ZIP、OPML、RSS 条目与 worker handler。"""

from __future__ import annotations

import io
import zipfile
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.db.worker import privileged_worker_session
from xing.knowledge.parser import FetchedPage, ParseFailed
from xing.models.event import ExternalEvent
from xing.models.import_job import ImportJobItem
from xing.rss.parser import OpmlParseError, parse_opml
from xing.services import import_service, ingest_service, voice_service
from xing.storage import get_storage
from xing.worker import queue, runner
from xing.worker.handlers import get_handler

API = "/api/v1"

HTML = """<!doctype html>
<html>
  <head><title>示例文章</title></head>
  <body>
    <article>
      <h1>示例文章</h1>
      <p>这是用于批量导入测试的正文段落，内容足够长以便正常切块和建立索引。</p>
      <p>第二段补充一些信息，确保解析出来的文本不是空的。</p>
    </article>
  </body>
</html>
"""


@pytest.fixture
async def workspace(client: AsyncClient):
    response = await client.post(f"{API}/workspaces", json={"name": f"import-{uuid4()}"})
    assert response.status_code == 201, response.text
    created = response.json()
    yield created
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(text("delete from workspaces where id = :id"), {"id": created["id"]})
    await admin.dispose()


@pytest.fixture(autouse=True)
def _no_voice_rebuild(monkeypatch):
    async def _noop(*args, **kwargs):
        return None

    monkeypatch.setattr(voice_service, "enqueue_rebuild", _noop)


async def _run_import_tasks(
    workspace_id: str, *, max_tasks: int = 20
) -> list[runner.Outcome]:
    outcomes: list[runner.Outcome] = []
    for _ in range(max_tasks):
        async with privileged_worker_session() as session:
            task = await queue.claim_one(
                session, worker_id="import-test", workspace_id=UUID(workspace_id)
            )
            await session.commit()
        if task is None:
            break
        if task.task_type != import_service.IMPORT_ITEM_TASK_TYPE:
            continue
        outcome = await runner.run_task(task.id, worker_id="import-test")
        outcomes.append(outcome)
    return outcomes


async def _job(client: AsyncClient, workspace_id: str, job_id: str) -> dict:
    response = await client.get(
        f"{API}/workspaces/{workspace_id}/import-jobs/{job_id}"
    )
    assert response.status_code == 200, response.text
    return response.json()


def _fake_page(url: str) -> FetchedPage:
    return FetchedPage(html=HTML.encode("utf-8"), final_url=url)


async def test_url_batch_dedupes_and_imports_with_failure_isolation(
    client: AsyncClient, workspace: dict, monkeypatch
) -> None:
    workspace_id = workspace["id"]
    base = f"{API}/workspaces/{workspace_id}/import-jobs"
    good = "https://example.com/good"
    bad = "https://example.com/bad"

    async def fake_fetch(url: str, *, timeout: float = 20.0) -> FetchedPage:
        if url == bad:
            raise ParseFailed("目标站点返回 404")
        return _fake_page(url)

    monkeypatch.setattr(ingest_service, "fetch_html", fake_fetch)

    created = await client.post(
        f"{base}/urls",
        json={
            "urls": [
                good,
                good + "?utm_source=newsletter#section",
                bad,
            ]
        },
    )
    assert created.status_code == 201, created.text
    job = created.json()
    assert job["kind"] == "URL_BATCH"
    assert job["total_items"] == 3
    assert job["skipped_items"] == 1
    assert job["status"] == "QUEUED"
    statuses = [item["status"] for item in job["items"]]
    assert statuses == ["PENDING", "SKIPPED", "PENDING"]
    assert job["items"][1]["result"]["reason"] == "duplicate_in_batch"
    assert all(item["task_id"] for item in job["items"] if item["status"] == "PENDING")

    outcomes = await _run_import_tasks(workspace_id)
    assert [outcome.status for outcome in outcomes] == ["SUCCEEDED", "FAILED"]

    detail = await _job(client, workspace_id, job["id"])
    assert detail["status"] == "PARTIAL"
    assert detail["succeeded_items"] == 1
    assert detail["failed_items"] == 1
    assert detail["skipped_items"] == 1
    good_items = [
        item
        for item in detail["items"]
        if item["source_ref"] == good and item["status"] == "SUCCEEDED"
    ]
    assert len(good_items) == 1
    good_item = good_items[0]
    assert good_item["content_id"] is not None
    bad_item = next(item for item in detail["items"] if item["source_ref"] == bad)
    assert bad_item["status"] == "FAILED"
    assert bad_item["error_code"] == "IMPORT_FAILED"
    assert "404" in (bad_item["error_message"] or "")

    assets = await client.get(f"{API}/workspaces/{workspace_id}/assets")
    assert assets.status_code == 200
    assert any(asset["id"] == good_item["content_id"] for asset in assets.json())

    # 再次提交相同 URL：直接标记 SKIPPED 并回填已导入资产，不再排任务。
    second = await client.post(f"{base}/urls", json={"urls": [good]})
    assert second.status_code == 201, second.text
    second_job = second.json()
    assert second_job["status"] == "COMPLETED"
    assert second_job["skipped_items"] == 1
    item = second_job["items"][0]
    assert item["status"] == "SKIPPED"
    assert item["content_id"] == good_item["content_id"]
    assert item["task_id"] is None


async def test_file_batch_uploads_to_storage_and_cleans_up(
    client: AsyncClient, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    base = f"{API}/workspaces/{workspace_id}/import-jobs"
    first = "# 第一份文档\n\n这是批量文件导入的第一份正文，足够长以建立索引。".encode()
    second = "# 第二份文档\n\n这是另一份不同的正文，用来验证多个文件都能成功导入。".encode()
    duplicate = first

    response = await client.post(
        f"{base}/files",
        files=[
            ("files", ("a.md", first, "text/markdown")),
            ("files", ("b.md", second, "text/markdown")),
            ("files", ("a-copy.md", duplicate, "text/markdown")),
        ],
        data={"visibility": "WORKSPACE", "language": "zh"},
    )
    assert response.status_code == 201, response.text
    job = response.json()
    assert job["kind"] == "FILE_BATCH"
    assert job["total_items"] == 3
    assert job["skipped_items"] == 1
    pending = [item for item in job["items"] if item["status"] == "PENDING"]
    assert len(pending) == 2

    async with privileged_worker_session() as session:
        rows = (
            await session.execute(
                text(
                    "select id, storage_key from import_job_items "
                    "where job_id = :job_id and storage_key is not null"
                ),
                {"job_id": job["id"]},
            )
        ).all()
    assert len(rows) == 2
    keys = [row.storage_key for row in rows]
    store = get_storage()
    for key in keys:
        assert await store.stat(key) is not None

    outcomes = await _run_import_tasks(workspace_id)
    assert [outcome.status for outcome in outcomes] == ["SUCCEEDED", "SUCCEEDED"]

    detail = await _job(client, workspace_id, job["id"])
    assert detail["status"] == "COMPLETED"
    assert detail["succeeded_items"] == 2
    assert detail["skipped_items"] == 1
    for item in detail["items"]:
        if item["status"] == "SUCCEEDED":
            assert item["content_id"] is not None

    async with privileged_worker_session() as session:
        remaining = (
            await session.execute(
                text(
                    "select count(*) from import_job_items "
                    "where job_id = :job_id and storage_key is not null"
                ),
                {"job_id": job["id"]},
            )
        ).scalar_one()
    assert remaining == 0
    for key in keys:
        assert await store.stat(key) is None


async def test_zip_expands_entries_and_rejects_traversal(
    client: AsyncClient, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    base = f"{API}/workspaces/{workspace_id}/import-jobs"

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            "nested/guide.md",
            "# 压缩包里的指南\n\n从 ZIP 解出来的正文内容，同样走解析与索引链路。",
        )
        archive.writestr("__MACOSX/._ignored", "ignored")
    response = await client.post(
        f"{base}/zip",
        files={"file": ("bundle.zip", buffer.getvalue(), "application/zip")},
    )
    assert response.status_code == 201, response.text
    job = response.json()
    assert job["kind"] == "ZIP"
    assert job["total_items"] == 1
    assert job["items"][0]["source_ref"] == "nested/guide.md"
    assert job["items"][0]["meta"]["zip_entry"] == "nested/guide.md"

    await _run_import_tasks(workspace_id)
    detail = await _job(client, workspace_id, job["id"])
    assert detail["status"] == "COMPLETED"
    assert detail["succeeded_items"] == 1

    evil = io.BytesIO()
    with zipfile.ZipFile(evil, "w") as archive:
        archive.writestr("../evil.md", "bad")
    rejected = await client.post(
        f"{base}/zip",
        files={"file": ("evil.zip", evil.getvalue(), "application/zip")},
    )
    assert rejected.status_code == 422, rejected.text
    assert rejected.json()["code"] == "UNSAFE_ZIP_ENTRY"


async def test_opml_creates_rss_sources_and_skips_existing(
    client: AsyncClient, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    base = f"{API}/workspaces/{workspace_id}/import-jobs"
    existing_url = "https://example.com/existing.xml"
    source = await client.post(
        f"{API}/workspaces/{workspace_id}/rss/sources",
        json={"name": "已有源", "url": existing_url},
    )
    assert source.status_code == 201, source.text

    opml = f"""<?xml version="1.0" encoding="UTF-8"?>
<opml version="2.0">
  <head><title>我的订阅</title></head>
  <body>
    <outline text="科技">
      <outline type="rss" text="已有" xmlUrl="{existing_url}" />
      <outline type="rss" text="新订阅"
        xmlUrl="https://example.com/new.xml" htmlUrl="https://example.com" />
    </outline>
  </body>
</opml>
""".encode()
    response = await client.post(
        f"{base}/opml",
        files={"file": ("subs.opml", opml, "text/xml")},
    )
    assert response.status_code == 201, response.text
    job = response.json()
    assert job["kind"] == "OPML"
    assert job["total_items"] == 2
    assert job["skipped_items"] == 1
    by_url = {item["source_ref"]: item for item in job["items"]}
    assert by_url[existing_url]["status"] == "SKIPPED"
    assert by_url[existing_url]["result"]["reason"] == "source_exists"
    assert by_url["https://example.com/new.xml"]["status"] == "PENDING"

    outcomes = await _run_import_tasks(workspace_id)
    assert [outcome.status for outcome in outcomes] == ["SUCCEEDED"]
    detail = await _job(client, workspace_id, job["id"])
    assert detail["status"] == "COMPLETED"
    assert detail["succeeded_items"] == 1
    assert detail["skipped_items"] == 1
    new_item = by_url["https://example.com/new.xml"]
    async with privileged_worker_session() as session:
        created = await session.scalar(
            text(
                "select id from rss_sources where workspace_id = :ws and url = :url"
            ),
            {"ws": workspace_id, "url": "https://example.com/new.xml"},
        )
    assert created is not None
    assert new_item["result"] is None  # 创建时还没执行，检查详情里的结果
    detail_by_url = {item["source_ref"]: item for item in detail["items"]}
    assert detail_by_url["https://example.com/new.xml"]["result"]["rss_source_id"] == str(created)

    parsed = parse_opml(opml)
    assert parsed.title == "我的订阅"
    assert [feed.feed_url for feed in parsed.feeds] == [existing_url, "https://example.com/new.xml"]
    assert parsed.feeds[1].category == "科技"
    with pytest.raises(OpmlParseError):
        parse_opml(b"<not-opml />")


async def test_rss_items_batch_imports_and_skips_already_imported(
    client: AsyncClient, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    source = await client.post(
        f"{API}/workspaces/{workspace_id}/rss/sources",
        json={"name": "RSS 测试源", "url": f"https://example.com/{uuid4().hex}.xml"},
    )
    assert source.status_code == 201, source.text
    source_id = UUID(source.json()["id"])

    existing_asset = await client.post(
        f"{API}/workspaces/{workspace_id}/assets/import",
        json={"title": "已有资产", "text": "已经在库里的正文内容，用于验证 RSS 跳过逻辑。"},
    )
    assert existing_asset.status_code == 201, existing_asset.text
    existing_content_id = UUID(existing_asset.json()["asset"]["id"])

    async with privileged_worker_session() as session:
        event_done = ExternalEvent(
            workspace_id=UUID(workspace_id),
            source_type="RSS",
            source_kind="MEDIA",
            external_id=f"done-{uuid4()}",
            title="已经导入过的条目",
            summary="旧摘要",
            url=None,
            rss_source_id=source_id,
            imported_content_id=existing_content_id,
        )
        event_new = ExternalEvent(
            workspace_id=UUID(workspace_id),
            source_type="RSS",
            source_kind="MEDIA",
            external_id=f"new-{uuid4()}",
            title="待导入的条目",
            summary="这是一条 RSS 摘要，没有原文链接时会用摘要建资产。",
            url=None,
            rss_source_id=source_id,
        )
        session.add_all([event_done, event_new])
        await session.commit()
        await session.refresh(event_done)
        await session.refresh(event_new)
        done_id, new_id = event_done.id, event_new.id

    base = f"{API}/workspaces/{workspace_id}/import-jobs"
    response = await client.post(
        f"{base}/rss-items", json={"event_ids": [str(done_id), str(new_id)]}
    )
    assert response.status_code == 201, response.text
    job = response.json()
    assert job["kind"] == "RSS_ITEMS"
    assert job["total_items"] == 2
    assert job["skipped_items"] == 1
    done_item = job["items"][0]
    new_item = job["items"][1]
    assert done_item["status"] == "SKIPPED"
    assert done_item["content_id"] == str(existing_content_id)
    assert new_item["status"] == "PENDING"

    outcomes = await _run_import_tasks(workspace_id)
    assert [outcome.status for outcome in outcomes] == ["SUCCEEDED"]
    detail = await _job(client, workspace_id, job["id"])
    assert detail["status"] == "COMPLETED"
    assert detail["succeeded_items"] == 1
    assert detail["skipped_items"] == 1

    async with privileged_worker_session() as session:
        event = await session.get(ExternalEvent, new_id)
        assert event is not None
        assert event.imported_content_id is not None
        content_id = event.imported_content_id
    imported_item = detail["items"][1]
    assert imported_item["content_id"] == str(content_id)


async def test_cancel_and_retry_failed_items(
    client: AsyncClient, workspace: dict, monkeypatch
) -> None:
    workspace_id = workspace["id"]
    base = f"{API}/workspaces/{workspace_id}/import-jobs"

    async def failing_fetch(url: str, *, timeout: float = 20.0) -> FetchedPage:
        raise ParseFailed("目标站点返回 503")

    monkeypatch.setattr(ingest_service, "fetch_html", failing_fetch)
    created = await client.post(
        f"{base}/urls", json={"urls": ["https://example.com/retry-me"]}
    )
    assert created.status_code == 201, created.text
    job = created.json()
    old_task_id = job["items"][0]["task_id"]

    outcomes = await _run_import_tasks(workspace_id)
    assert [outcome.status for outcome in outcomes] == ["FAILED"]
    failed = await _job(client, workspace_id, job["id"])
    assert failed["status"] == "FAILED"
    assert failed["failed_items"] == 1
    assert failed["items"][0]["attempt"] == 1

    async def ok_fetch(url: str, *, timeout: float = 20.0) -> FetchedPage:
        return _fake_page(url)

    monkeypatch.setattr(ingest_service, "fetch_html", ok_fetch)
    retried = await client.post(f"{base}/{job['id']}/retry-failed")
    assert retried.status_code == 200, retried.text
    retried_job = retried.json()
    assert retried_job["status"] == "QUEUED"
    assert retried_job["failed_items"] == 0
    assert retried_job["items"][0]["status"] == "PENDING"
    assert retried_job["items"][0]["task_id"] != old_task_id
    assert retried_job["items"][0]["error_code"] is None

    outcomes = await _run_import_tasks(workspace_id)
    assert [outcome.status for outcome in outcomes] == ["SUCCEEDED"]
    finished = await _job(client, workspace_id, job["id"])
    assert finished["status"] == "COMPLETED"
    assert finished["succeeded_items"] == 1
    assert finished["items"][0]["attempt"] == 2

    pending = await client.post(
        f"{base}/urls",
        json={"urls": ["https://example.com/cancel-1", "https://example.com/cancel-2"]},
    )
    assert pending.status_code == 201, pending.text
    pending_job = pending.json()
    cancelled = await client.post(f"{base}/{pending_job['id']}/cancel")
    assert cancelled.status_code == 200, cancelled.text
    cancelled_job = cancelled.json()
    assert cancelled_job["status"] == "CANCELLED"
    assert cancelled_job["cancelled_items"] == 2
    assert all(item["status"] == "CANCELLED" for item in cancelled_job["items"])
    assert cancelled_job["cancelled_at"] is not None

    again = await client.post(f"{base}/{pending_job['id']}/retry-failed")
    assert again.status_code == 409
    assert again.json()["code"] == "IMPORT_JOB_CANCELLED"

    # 被取消的任务从队列中撤销，不再被 worker 领取。
    claimed = await _run_import_tasks(workspace_id)
    assert claimed == []


async def test_job_rls_isolates_workspaces(client: AsyncClient, workspace: dict) -> None:
    workspace_id = workspace["id"]
    created = await client.post(
        f"{API}/workspaces/{workspace_id}/import-jobs/urls",
        json={"urls": ["https://example.com/private"]},
    )
    assert created.status_code == 201, created.text
    job_id = created.json()["id"]

    other = await client.post(f"{API}/workspaces", json={"name": f"import-other-{uuid4()}"})
    assert other.status_code == 201, other.text
    other_id = other.json()["id"]
    try:
        listed = await client.get(f"{API}/workspaces/{other_id}/import-jobs")
        assert listed.status_code == 200
        assert listed.json() == []
        detail = await client.get(
            f"{API}/workspaces/{other_id}/import-jobs/{job_id}"
        )
        assert detail.status_code == 404
    finally:
        admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
        async with admin.begin() as conn:
            await conn.execute(
                text("delete from workspaces where id = :id"), {"id": other_id}
            )
        await admin.dispose()


async def test_orphan_storage_cleanup(client: AsyncClient, workspace: dict) -> None:
    workspace_id = workspace["id"]
    base = f"{API}/workspaces/{workspace_id}/import-jobs"
    orphan = "# 孤儿文件\n\n用于验证清理逻辑。".encode()
    response = await client.post(
        f"{base}/files",
        files={"files": ("orphan.md", orphan, "text/markdown")},
    )
    assert response.status_code == 201, response.text
    job = response.json()
    item_id = job["items"][0]["id"]
    async with privileged_worker_session() as session:
        item = await session.get(ImportJobItem, UUID(item_id))
        assert item is not None
        key = item.storage_key
        assert key is not None
        item.status = "CANCELLED"
        item.finished_at = datetime.now(UTC)
        await session.commit()
        cleaned = await import_service.cleanup_orphan_storage(
            session, older_than_hours=0
        )
        assert cleaned >= 1
        await session.refresh(item)
        assert item.storage_key is None
    assert await get_storage().stat(key) is None
    assert get_handler("import_job_item") is not None

    # 清理队列里尚未执行的导入任务，避免波及工作区删除。
    async with privileged_worker_session() as session:
        await session.execute(
            text(
                "update tasks set status = 'CANCELLED', completed_at = now() "
                "where workspace_id = :ws and task_type = 'import_job_item' "
                "and status in ('PENDING','READY','RETRYING')"
            ),
            {"ws": workspace_id},
        )
        await session.commit()
