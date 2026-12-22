"""RSS 源管理、定时入队、采集落库与监控统计。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import event, select, text, update
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.core.dev_identity import ensure_dev_identity
from xing.core.errors import NonRetryableError
from xing.db.session import engine
from xing.db.worker import privileged_worker_session
from xing.models.event import ExternalEvent
from xing.models.rss import RssFetchRun, RssSource
from xing.models.task import Task
from xing.rss import fetcher as rss_fetcher
from xing.rss import handler as rss_handler
from xing.rss import maintenance
from xing.rss.fetcher import MAX_FEED_BYTES, FeedFetchError, FetchedFeed
from xing.rss.parser import FeedParseError, parse_feed
from xing.services import rss_service
from xing.worker.context import TaskContext
from xing.worker.handlers import get_handler

RSS_XML = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>示例科技新闻</title>
    <link>https://example.com</link>
    <description>每日科技资讯</description>
    <item>
      <title>AI 工具迎来更新</title>
      <link>https://example.com/a?utm_source=rss#top</link>
      <guid>post-1</guid>
      <pubDate>Fri, 04 Dec 2026 08:00:00 GMT</pubDate>
      <description><![CDATA[<p>这是 <b>AI</b> 工具的摘要。</p>
      <script>bad()</script>]]></description>
      <category>AI</category>
    </item>
    <item>
      <title>体育新闻</title>
      <link>https://example.com/sports</link>
      <guid>post-2</guid>
      <description>一场比赛。</description>
    </item>
    <item>
      <title>同一篇 AI 工具更新</title>
      <link>https://example.com/a?utm_source=other</link>
      <guid>post-1-duplicate</guid>
      <description>重复链接。</description>
    </item>
  </channel>
</rss>
"""


def _admin_engine():
    return create_async_engine(settings.migration_database_url, poolclass=NullPool)


async def _cleanup_source(source_id: UUID, external_ids: list[str] | None = None) -> None:
    admin = _admin_engine()
    async with admin.begin() as conn:
        if external_ids:
            await conn.execute(
                text("delete from external_events where external_id = any(:ids)"),
                {"ids": external_ids},
            )
        await conn.execute(
            text("delete from tasks where input->>'source_id' = :sid"),
            {"sid": str(source_id)},
        )
        await conn.execute(
            text("delete from rss_sources where id = :id"), {"id": source_id}
        )
        await conn.execute(
            text(
                "delete from rss_feeds f where not exists "
                "(select 1 from rss_sources s where s.feed_id = f.id)"
            )
        )
    await admin.dispose()


async def _create_source(client, base: str, **overrides) -> dict:
    payload = {
        "name": "示例 RSS",
        "url": f"https://example.com/{uuid4().hex}.xml",
        "site_url": "https://example.com",
        "category": "科技",
        "fetch_interval_minutes": 60,
        **overrides,
    }
    response = await client.post(f"{base}/rss/sources", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


async def _queued_task(client, base: str, source_id: str) -> Task:
    created = await client.post(f"{base}/rss/sources/{source_id}/collect")
    assert created.status_code == 202, created.text
    task_id = created.json()["id"]
    async with privileged_worker_session() as session:
        task = await session.get(Task, UUID(task_id))
    assert task is not None
    return task


async def test_rss_source_crud_and_duplicate(client):
    identity = await ensure_dev_identity()
    assert identity is not None
    base = f"/api/v1/workspaces/{identity.workspace_id}"

    source = await _create_source(client, base)
    source_id = source["id"]
    assert source["status"] == "ACTIVE"
    assert source["fetch_interval_minutes"] == 60
    assert source["next_run_at"]

    listed = await client.get(f"{base}/rss/sources")
    assert listed.status_code == 200, listed.text
    assert any(item["id"] == source_id for item in listed.json())

    paused = await client.patch(
        f"{base}/rss/sources/{source_id}", json={"status": "PAUSED"}
    )
    assert paused.status_code == 200, paused.text
    assert paused.json()["status"] == "PAUSED"

    duplicate = await client.post(
        f"{base}/rss/sources",
        json={"name": "重复", "url": source["url"]},
    )
    assert duplicate.status_code == 409, duplicate.text

    deleted = await client.delete(f"{base}/rss/sources/{source_id}")
    assert deleted.status_code == 204, deleted.text
    missing = await client.get(f"{base}/rss/sources/{source_id}")
    assert missing.status_code == 404, missing.text


async def test_scheduler_enqueues_due_source_once(client):
    identity = await ensure_dev_identity()
    assert identity is not None
    workspace_id = identity.workspace_id
    base = f"/api/v1/workspaces/{workspace_id}"
    source = await _create_source(client, base, name="定时源")
    source_id = UUID(source["id"])

    # 外部 cron 路径：应用角色在 RLS 下也能把到期源排入任务队列。
    via_api = await client.post(f"{base}/rss/collect-due")
    assert via_api.status_code == 200, via_api.text
    assert via_api.json()["enqueued"] >= 1

    async with privileged_worker_session() as session:
        second = await rss_service.enqueue_due(
            session, workspace_id=workspace_id, limit=50
        )
        assert second.enqueued == 0

        tasks = (
            await session.execute(
                text(
                    "select id, status, task_type, input from tasks "
                    "where input->>'source_id' = :sid "
                    "   or input->'source_ids' @> jsonb_build_array(cast(:sid as text))"
                ),
                {"sid": str(source_id)},
            )
        ).all()
    assert len(tasks) == 1
    assert tasks[0].task_type == "collect_rss"

    listed = await client.get(f"{base}/tasks", params={"task_type": "collect_rss"})
    assert listed.status_code == 200, listed.text
    assert any(item["id"] == str(tasks[0].id) for item in listed.json())

    await _cleanup_source(source_id)


async def test_collect_rss_ingests_filtered_items(client, monkeypatch):
    # 开发库里可能残留上一次运行的同链接事件；先清掉，保证断言的是本次插入。
    await _cleanup_source(UUID(int=0), ["https://example.com/a", "https://example.com/sports"])
    identity = await ensure_dev_identity()
    assert identity is not None
    base = f"/api/v1/workspaces/{identity.workspace_id}"
    source = await _create_source(
        client,
        base,
        name="采集源",
        include_keywords=["AI"],
        exclude_keywords=["体育"],
    )
    source_id = source["id"]

    async def fake_fetch(url, *, etag=None, last_modified=None, timeout=None):
        return FetchedFeed(
            content=RSS_XML.encode("utf-8"),
            final_url=url,
            status_code=200,
            etag='"v1"',
            last_modified=None,
        )

    monkeypatch.setattr(rss_handler, "fetch_feed", fake_fetch)
    task = await _queued_task(client, base, source_id)
    fn = get_handler("collect_rss")
    assert fn is not None
    result = await fn(TaskContext.from_task(task))

    assert result["item_count"] == 3
    assert result["inserted_count"] == 1
    assert result["skipped_count"] == 2

    async with privileged_worker_session() as session:
        events = (
            await session.execute(
                ExternalEvent.__table__.select().where(
                    ExternalEvent.rss_source_id == UUID(source_id)
                )
            )
        ).all()
        run = (
            await session.execute(
                select(RssFetchRun).where(RssFetchRun.source_id == UUID(source_id))
            )
        ).scalars().first()
        source_row = await session.get(RssSource, UUID(source_id))

    assert len(events) == 1
    event = events[0]
    assert event.title == "AI 工具迎来更新"
    assert event.summary == "这是 AI 工具的摘要。"
    assert "script" not in event.summary
    assert event.url == "https://example.com/a"
    assert event.source_type == "RSS"
    assert event.source_published_at is not None
    assert run is not None
    assert run.status == "SUCCEEDED"
    assert run.inserted_count == 1
    assert run.skipped_count == 2
    assert source_row is not None
    assert source_row.last_success_at is not None
    assert source_row.consecutive_failures == 0
    assert source_row.etag == '"v1"'

    external_ids = [event.external_id]
    await _cleanup_source(UUID(source_id), external_ids)


async def test_collect_failure_auto_pauses_source(client, monkeypatch):
    identity = await ensure_dev_identity()
    assert identity is not None
    base = f"/api/v1/workspaces/{identity.workspace_id}"
    source = await _create_source(client, base, name="坏源")
    source_id = UUID(source["id"])

    async def failing_fetch(url, *, etag=None, last_modified=None, timeout=None):
        raise FeedFetchError("目标站点返回 404", status_code=404)

    monkeypatch.setattr(rss_handler, "fetch_feed", failing_fetch)
    monkeypatch.setattr(settings, "rss_auto_pause_after_failures", 1)

    task = await _queued_task(client, base, str(source_id))
    fn = get_handler("collect_rss")
    assert fn is not None
    with pytest.raises(NonRetryableError):
        await fn(TaskContext.from_task(task))

    async with privileged_worker_session() as session:
        source_row = await session.get(RssSource, source_id)
        run = (
            await session.execute(
                select(RssFetchRun).where(RssFetchRun.source_id == source_id)
            )
        ).scalars().first()
    assert source_row is not None
    assert source_row.status == "PAUSED"
    assert source_row.auto_paused is True
    assert source_row.consecutive_failures == 1
    assert run is not None
    assert run.status == "FAILED"
    assert run.error_code == "RSS_HTTP_404"

    await _cleanup_source(source_id)


async def test_rss_stats_reports_source_and_run_counts(client, monkeypatch):
    identity = await ensure_dev_identity()
    assert identity is not None
    base = f"/api/v1/workspaces/{identity.workspace_id}"
    source = await _create_source(client, base, name="统计源")
    source_id = source["id"]

    async def fake_fetch(url, *, etag=None, last_modified=None, timeout=None):
        return FetchedFeed(
            content=RSS_XML.encode("utf-8"),
            final_url=url,
            status_code=200,
            etag=None,
            last_modified=None,
        )

    monkeypatch.setattr(rss_handler, "fetch_feed", fake_fetch)
    task = await _queued_task(client, base, source_id)
    fn = get_handler("collect_rss")
    assert fn is not None
    await fn(TaskContext.from_task(task))

    stats = await client.get(f"{base}/rss/stats")
    assert stats.status_code == 200, stats.text
    body = stats.json()
    assert body["sources_total"] >= 1
    assert body["sources_active"] >= 1
    assert body["runs_24h"] >= 1
    assert body["runs_succeeded_24h"] >= 1
    assert body["items_24h"] >= 3
    assert body["inserted_24h"] >= 1

    # 监控摘要必须用聚合查询，不能每增长一个指标就多一次串行往返。
    statements: list[str] = []

    def capture(_conn, _cursor, statement, _params, _context, _executemany):
        statements.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", capture)
    try:
        counted = await client.get(f"{base}/rss/stats")
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", capture)
    assert counted.status_code == 200, counted.text
    stats_queries = [
        sql
        for sql in statements
        if any(table in sql.lower() for table in ("rss_sources", "rss_fetch_runs", " tasks"))
    ]
    assert len(stats_queries) <= 3, stats_queries

    runs = await client.get(f"{base}/rss/runs")
    assert runs.status_code == 200, runs.text
    assert any(item["source_id"] == source_id for item in runs.json()["items"])

    async with privileged_worker_session() as session:
        external_ids = [
            row.external_id
            for row in (
                await session.execute(
                    ExternalEvent.__table__.select().where(
                        ExternalEvent.rss_source_id == UUID(source_id)
                    )
                )
            ).all()
        ]
    await _cleanup_source(UUID(source_id), external_ids)


def test_parse_rss_only_keeps_summary_and_normalizes_link():
    parsed = parse_feed(RSS_XML.encode("utf-8"), feed_url="https://example.com/feed.xml")
    assert parsed.title == "示例科技新闻"
    assert parsed.site_url == "https://example.com"
    assert len(parsed.items) == 3
    item = parsed.items[0]
    assert item.external_id == "https://example.com/a"
    assert item.title == "AI 工具迎来更新"
    assert item.summary == "这是 AI 工具的摘要。"
    assert item.url == "https://example.com/a"
    assert item.categories == ("AI",)
    assert item.published_at == datetime(2026, 12, 4, 8, tzinfo=UTC)


def test_parse_atom_resolves_relative_links_and_rejects_garbage():
    atom = """<?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom">
      <title>Atom 示例</title>
      <link rel="alternate" href="/"/>
      <entry>
        <id>tag:example.com,2026:1</id>
        <title>相对链接</title>
        <link rel="alternate" href="/posts/1"/>
        <updated>2026-12-04T08:00:00Z</updated>
        <summary type="html">&lt;p&gt;摘要内容&lt;/p&gt;</summary>
      </entry>
    </feed>
    """
    parsed = parse_feed(atom.encode("utf-8"), feed_url="https://example.com/feed.xml")
    assert parsed.title == "Atom 示例"
    assert parsed.site_url == "https://example.com/"
    assert len(parsed.items) == 1
    assert parsed.items[0].url == "https://example.com/posts/1"
    assert parsed.items[0].summary == "摘要内容"

    with pytest.raises(FeedParseError):
        parse_feed(b"<html>not a feed</html>", feed_url="https://example.com")




async def test_fetcher_pins_vetted_ip_and_preserves_host(monkeypatch) -> None:
    seen: list[httpx.Request] = []
    real_client = httpx.AsyncClient

    async def fake_resolve(host: str) -> str:
        assert host == "feeds.example.com"
        return "93.184.216.34"

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, content=b"<rss/>")

    monkeypatch.setattr(rss_fetcher, "_resolve_public_address", fake_resolve)
    monkeypatch.setattr(rss_fetcher.settings, "rss_allow_private_hosts", False)
    monkeypatch.setattr(
        rss_fetcher.httpx,
        "AsyncClient",
        lambda *args, **kwargs: real_client(
            *args, transport=httpx.MockTransport(handler), **kwargs
        ),
    )

    result = await rss_fetcher.fetch_feed("https://feeds.example.com/rss.xml")

    assert result.content == b"<rss/>"
    assert seen[0].url == httpx.URL("https://93.184.216.34/rss.xml")
    assert seen[0].headers["host"] == "feeds.example.com"
    assert seen[0].extensions.get("sni_hostname") == "feeds.example.com"


async def test_fetcher_rejects_oversized_stream(monkeypatch) -> None:
    real_client = httpx.AsyncClient

    async def fake_resolve(_host: str) -> str:
        return "93.184.216.34"

    monkeypatch.setattr(rss_fetcher, "_resolve_public_address", fake_resolve)
    monkeypatch.setattr(rss_fetcher.settings, "rss_allow_private_hosts", False)
    monkeypatch.setattr(
        rss_fetcher.httpx,
        "AsyncClient",
        lambda *args, **kwargs: real_client(
            *args,
            transport=httpx.MockTransport(
                lambda _request: httpx.Response(200, content=b"x" * (MAX_FEED_BYTES + 1))
            ),
            **kwargs,
        ),
    )

    with pytest.raises(FeedFetchError, match="超过"):
        await rss_fetcher.fetch_feed("https://feeds.example.com/rss.xml")


async def test_fetcher_rejects_dns_result_with_private_address(monkeypatch) -> None:
    monkeypatch.setattr(
        rss_fetcher.socket,
        "getaddrinfo",
        lambda *_args, **_kwargs: [
            (rss_fetcher.socket.AF_INET, rss_fetcher.socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0))
        ],
    )
    monkeypatch.setattr(rss_fetcher.settings, "rss_allow_private_hosts", False)

    with pytest.raises(NonRetryableError):
        await rss_fetcher.ensure_public_url("http://rebind.example/feed")



async def test_scheduled_rss_sources_share_one_batch_task(client, monkeypatch):
    identity = await ensure_dev_identity()
    assert identity is not None
    base = f"/api/v1/workspaces/{identity.workspace_id}"
    first = await _create_source(client, base, name="批量一")
    second = await _create_source(client, base, name="批量二")
    first_id, second_id = UUID(first["id"]), UUID(second["id"])

    old = datetime.now(UTC) - timedelta(days=1)
    async with privileged_worker_session() as session:
        for source_id in (first_id, second_id):
            source = await session.get(RssSource, source_id)
            assert source is not None
            source.next_run_at = old
        await session.commit()

    async with privileged_worker_session() as session:
        out = await rss_service.enqueue_due(
            session, workspace_id=identity.workspace_id, limit=2
        )
        assert out.enqueued == 2
        task = (
            await session.execute(
                text(
                    "select id, input from tasks where task_type='collect_rss' "
                    "and input->>'trigger'='SCHEDULE' "
                    "order by created_at desc limit 1"
                )
            )
        ).one()

    assert set(task.input["source_ids"]) == {str(first_id), str(second_id)}

    async def fake_fetch(url, **_kwargs):
        return FetchedFeed(
            content=RSS_XML.encode("utf-8"),
            final_url=url,
            status_code=200,
            etag='"batch-v1"',
            last_modified=None,
        )

    monkeypatch.setattr(rss_handler, "fetch_feed", fake_fetch)
    async with privileged_worker_session() as session:
        task_row = await session.get(Task, task.id)
    assert task_row is not None
    result = await rss_handler.collect_rss(TaskContext.from_task(task_row))
    assert result["batch"] is True
    assert result["total"] == 2
    assert result["succeeded"] == 2
    assert result["failed"] == 0

    await _cleanup_source(first_id)
    await _cleanup_source(second_id)


async def test_feed_store_dedupes_keeps_updated_at_and_lease() -> None:
    from xing.models.rss import RssFeed, RssFeedItem
    from xing.rss import feed_store
    from xing.rss.parser import FeedItem

    url = f"https://example.com/feed-{uuid4().hex}.xml"
    async with privileged_worker_session() as session:
        feed = await feed_store.get_or_create_feed(session, url=url)
        await session.commit()
        feed_id = feed.id

    item = FeedItem(
        external_id="e-1",
        title="标题",
        summary="摘要",
        url="https://example.com/1",
        published_at=None,
        author=None,
        categories=("AI",),
    )
    async with privileged_worker_session() as session:
        assert await feed_store.store_items(session, feed_id=feed_id, items=[item, item]) == 1
        await session.commit()
        row = (
            await session.execute(select(RssFeedItem).where(RssFeedItem.feed_id == feed_id))
        ).scalar_one()
        first_updated = row.updated_at

    # 内容没变：last_seen_at 照常刷新，updated_at 不动，避免每次抓取都重分发。
    async with privileged_worker_session() as session:
        assert await feed_store.store_items(session, feed_id=feed_id, items=[item]) == 0
        await session.commit()
        row = (
            await session.execute(select(RssFeedItem).where(RssFeedItem.feed_id == feed_id))
        ).scalar_one()
        assert row.updated_at == first_updated

    changed = FeedItem(
        external_id="e-1",
        title="标题",
        summary="新摘要",
        url="https://example.com/1",
        published_at=None,
        author=None,
        categories=("AI",),
    )
    async with privileged_worker_session() as session:
        await feed_store.store_items(session, feed_id=feed_id, items=[changed])
        await session.commit()
        row = (
            await session.execute(select(RssFeedItem).where(RssFeedItem.feed_id == feed_id))
        ).scalar_one()
        assert row.summary == "新摘要"
        assert row.updated_at > first_updated

    # 单飞租约：同一 feed 同时只能有一个 owner。
    async with privileged_worker_session() as session:
        assert await feed_store.try_acquire_lease(
            session, feed_id=feed_id, owner="owner-a", lease_seconds=60
        )
        await session.commit()
    async with privileged_worker_session() as session:
        assert not await feed_store.try_acquire_lease(
            session, feed_id=feed_id, owner="owner-b", lease_seconds=60
        )
        await feed_store.release_lease(session, feed_id=feed_id, owner="owner-a")
        await session.commit()
    async with privileged_worker_session() as session:
        assert await feed_store.try_acquire_lease(
            session, feed_id=feed_id, owner="owner-b", lease_seconds=60
        )
        await session.commit()

    # 过期清理：条目按 last_seen_at，孤立 feed 按 updated_at。
    old = datetime.now(UTC) - timedelta(days=60)
    async with privileged_worker_session() as session:
        await session.execute(
            update(RssFeedItem)
            .where(RssFeedItem.feed_id == feed_id)
            .values(last_seen_at=old)
        )
        await session.execute(
            update(RssFeed).where(RssFeed.id == feed_id).values(last_fetched_at=old)
        )
        await session.commit()
    async with privileged_worker_session() as session:
        removed_items, removed_feeds = await maintenance.purge_feed_cache(
            session, retention_days=30
        )
    assert removed_items >= 1
    assert removed_feeds >= 1
    async with privileged_worker_session() as session:
        assert await session.get(RssFeed, feed_id) is None
