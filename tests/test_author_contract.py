"""作者追踪契约（T0.1）：schema 校验 + 新表的 RLS 三条通道。

不依赖任何业务 service（T1.x 才写）：这里只证明 0106 的结构契约成立——
未绑定上下文的会话看不到任何行；workspace 成员只看到自己的租户；
``xing_worker_scoped`` 的租户事务同样被限制；browser-agent 会话
（``xing_app`` + ``app.browser_agent='on'``）能读自己的作者、写作品 / 快照 /
活动事件，但看不到别的 workspace。
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.db.session import SessionLocal, bind_browser_agent_rls, bind_rls
from xing.db.worker import WorkerSession, bind_worker_tenant
from xing.schemas.author import AuthorCreateIn, AuthorUpdateIn
from xing.schemas.browser_author_sync import (
    AuthorSyncCompleteIn,
    AuthorWorkItem,
    AuthorWorkStats,
)

# ---------------------------------------------------------------------------
# schema 契约（不碰数据库）
# ---------------------------------------------------------------------------


def test_author_create_requires_an_identity() -> None:
    with pytest.raises(ValidationError):
        AuthorCreateIn()
    by_url = AuthorCreateIn(url="https://www.douyin.com/user/MS4wLjABAAAA_demo")
    assert by_url.platform_author_id is None
    by_id = AuthorCreateIn(platform_author_id="MS4wLjABAAAA_demo")
    assert by_id.url is None


def test_author_interval_matches_db_check() -> None:
    with pytest.raises(ValidationError):
        AuthorCreateIn(url="https://www.douyin.com/user/x", sync_interval_seconds=60)
    with pytest.raises(ValidationError):
        AuthorUpdateIn(sync_interval_seconds=604801)
    assert AuthorCreateIn(url="u", sync_interval_seconds=900).sync_interval_seconds == 900
    assert AuthorUpdateIn(status="PAUSED").status == "PAUSED"


def test_work_item_carries_normalized_metrics() -> None:
    item = AuthorWorkItem(
        work_id="7718419648505398651",
        url="https://www.douyin.com/video/7718419648505398651",
        title="双休我来了",
        description="双休我来了",
        duration_ms=9078,
        published_at=datetime(2026, 12, 12, 6, 10, 15, tzinfo=UTC),
        stats=AuthorWorkStats(likes=3230, comments=35, shares=107, saves=183),
        media={"video_url": "https://cdn.example/v.mp4"},
    )
    assert item.stats.likes == 3230
    assert item.stats.views is None  # 缺的指标是 None，不是 0
    assert item.media is not None and item.media.video_url == "https://cdn.example/v.mp4"


def test_work_item_rejects_negative_metrics() -> None:
    with pytest.raises(ValidationError):
        AuthorWorkItem(work_id="w", url="https://example.com/w", stats={"likes": -1})


def test_complete_requires_lease_and_fencing() -> None:
    with pytest.raises(ValidationError):
        AuthorSyncCompleteIn(lease_id=uuid4(), fencing_token=0, outcome="SUCCEEDED")
    ok = AuthorSyncCompleteIn(lease_id=uuid4(), fencing_token=1, outcome="SUCCEEDED")
    assert ok.items == []
    assert ok.has_more is False


# ---------------------------------------------------------------------------
# RLS：四处新表的三条通道
# ---------------------------------------------------------------------------


@pytest.fixture
async def dataset():
    """用迁移账号在两个租户里各播一套：作者 / 作品 / 设备 / 账号 / 同步任务。"""
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    ids: dict[str, UUID] = {}

    async with admin.begin() as conn:

        async def make_user(name: str) -> UUID:
            return (
                await conn.execute(
                    text(
                        "insert into users (email, display_name)"
                        " values (:email, :name) returning id"
                    ),
                    {"email": f"{name}-{uuid4()}@author.rls.test", "name": name},
                )
            ).scalar_one()

        alice = await make_user("alice")
        bob = await make_user("bob")

        async def make_workspace(name: str, owner: UUID) -> UUID:
            ws = (
                await conn.execute(
                    text("insert into workspaces (name, created_by) values (:n, :o) returning id"),
                    {"n": name, "o": owner},
                )
            ).scalar_one()
            await conn.execute(
                text(
                    "insert into workspace_members (workspace_id, user_id, role)"
                    " values (:w, :u, 'OWNER')"
                ),
                {"w": ws, "u": owner},
            )
            return ws

        ws_a = await make_workspace("Author RLS A", alice)
        ws_b = await make_workspace("Author RLS B", bob)

        async def seed_tenant(tag: str, ws: UUID, owner: UUID) -> dict[str, UUID]:
            author = (
                await conn.execute(
                    text(
                        "insert into tracked_authors"
                        " (workspace_id, platform, platform_author_id, nickname, created_by)"
                        " values (:w, 'douyin', :aid, :nick, :u) returning id"
                    ),
                    {"w": ws, "aid": f"MS4wLjABAAAA_{tag}", "nick": f"作者{tag}", "u": owner},
                )
            ).scalar_one()
            work = (
                await conn.execute(
                    text(
                        "insert into author_works"
                        " (workspace_id, author_id, platform_work_id, url, title)"
                        " values (:w, :a, :wid, :url, :t) returning id"
                    ),
                    {
                        "w": ws,
                        "a": author,
                        "wid": f"work-{tag}",
                        "url": f"https://www.douyin.com/video/work-{tag}",
                        "t": f"作品{tag}",
                    },
                )
            ).scalar_one()
            device = (
                await conn.execute(
                    text(
                        "insert into browser_devices (workspace_id, name, status, token_hash)"
                        " values (:w, :n, 'ACTIVE', :h) returning id"
                    ),
                    {"w": ws, "n": f"PC-{tag}", "h": f"token-hash-{tag}-{uuid4()}"},
                )
            ).scalar_one()
            account = (
                await conn.execute(
                    text(
                        "insert into platform_accounts"
                        " (workspace_id, device_id, platform, profile_key, display_name)"
                        " values (:w, :d, 'DOUYIN', :pk, :dn) returning id"
                    ),
                    {"w": ws, "d": device, "pk": f"douyin-{tag}", "dn": f"抖音号{tag}"},
                )
            ).scalar_one()
            job = (
                await conn.execute(
                    text(
                        "insert into author_sync_jobs"
                        " (workspace_id, author_id, platform_account_id,"
                        " device_id, reason, page_limit)"
                        " values (:w, :a, :p, :d, 'MANUAL', 1) returning id"
                    ),
                    {"w": ws, "a": author, "p": account, "d": device},
                )
            ).scalar_one()
            return {
                "author": author,
                "work": work,
                "device": device,
                "account": account,
                "job": job,
            }

        a = await seed_tenant("a", ws_a, alice)
        b = await seed_tenant("b", ws_b, bob)
        ids = {
            "alice": alice,
            "bob": bob,
            "ws_a": ws_a,
            "ws_b": ws_b,
            "author_a": a["author"],
            "author_b": b["author"],
            "work_a": a["work"],
            "work_b": b["work"],
            "device_a": a["device"],
            "device_b": b["device"],
            "job_a": a["job"],
            "job_b": b["job"],
        }

    try:
        yield ids
    finally:
        async with admin.begin() as conn:
            await conn.execute(
                text("delete from workspaces where id in (:a, :b)"),
                {"a": ids["ws_a"], "b": ids["ws_b"]},
            )
            await conn.execute(
                text("delete from users where id in (:a, :b)"),
                {"a": ids["alice"], "b": ids["bob"]},
            )
        await admin.dispose()


async def test_no_context_reads_nothing(dataset: dict[str, UUID]) -> None:
    async with SessionLocal() as session:
        for table in (
            "tracked_authors",
            "author_works",
            "author_work_snapshots",
            "author_sync_jobs",
        ):
            rows = (await session.execute(text(f"select id from {table}"))).scalars().all()
            assert rows == [], f"{table} 在无上下文时泄露了行"


async def test_member_sees_only_own_tenant(dataset: dict[str, UUID]) -> None:
    async with SessionLocal() as session:
        await bind_rls(session, user_id=dataset["alice"], workspace_id=dataset["ws_a"])
        authors = (await session.execute(text("select id from tracked_authors"))).scalars().all()
        works = (await session.execute(text("select id from author_works"))).scalars().all()
        assert authors == [dataset["author_a"]]
        assert works == [dataset["work_a"]]

        # 冒充 bob 的 workspace、用户仍是 alice：成员资格不成立 → 空
        await bind_rls(session, user_id=dataset["alice"], workspace_id=dataset["ws_b"])
        await session.commit()
        assert (await session.execute(text("select id from tracked_authors"))).scalars().all() == []


async def test_member_cannot_write_into_another_workspace(dataset: dict[str, UUID]) -> None:
    async with SessionLocal() as session:
        await bind_rls(session, user_id=dataset["alice"], workspace_id=dataset["ws_a"])
        with pytest.raises(DBAPIError):
            await session.execute(
                text(
                    "insert into tracked_authors (workspace_id, platform, platform_author_id)"
                    " values (:w, 'douyin', 'MS4wLjABAAAA_sneaky')"
                ),
                {"w": dataset["ws_b"]},
            )
        await session.rollback()


async def test_scoped_worker_sees_only_its_tenant(dataset: dict[str, UUID]) -> None:
    with bind_worker_tenant(workspace_id=dataset["ws_a"], user_id=dataset["alice"]):
        async with WorkerSession() as session:
            authors = (
                (await session.execute(text("select id from tracked_authors"))).scalars().all()
            )
            works = (
                (await session.execute(text("select id from author_works"))).scalars().all()
            )
    assert authors == [dataset["author_a"]]
    assert works == [dataset["work_a"]]


async def test_browser_agent_reads_own_author_and_writes_work(dataset: dict[str, UUID]) -> None:
    async with SessionLocal() as session:
        await bind_browser_agent_rls(
            session, device_id=dataset["device_a"], workspace_id=dataset["ws_a"]
        )
        authors = (await session.execute(text("select id from tracked_authors"))).scalars().all()
        jobs = (await session.execute(text("select id from author_sync_jobs"))).scalars().all()
        assert authors == [dataset["author_a"]]
        assert jobs == [dataset["job_a"]], "agent 看到了别的设备的同步任务"

        new_work = (
            await session.execute(
                text(
                    "insert into author_works"
                    " (workspace_id, author_id, platform_work_id, url, title)"
                    " values (:w, :a, 'work-new',"
                    " 'https://www.douyin.com/video/work-new', '新作品')"
                    " returning id"
                ),
                {"w": dataset["ws_a"], "a": dataset["author_a"]},
            )
        ).scalar_one()
        await session.execute(
            text(
                "insert into author_work_snapshots (workspace_id, work_id, stats)"
                " values (:w, :work, CAST(:stats AS jsonb))"
            ),
            {"w": dataset["ws_a"], "work": new_work, "stats": '{"likes": 1}'},
        )
        await session.execute(
            text(
                "insert into activity_events"
                " (workspace_id, source, event_type, importance, dedupe_key)"
                " values (:w, 'douyin_author', 'author.new_work', 1, :k)"
            ),
            {"w": dataset["ws_a"], "k": f"author-new-work-{new_work}"},
        )
        await session.commit()

    # 同一 agent 上下文里看不到别的 workspace 的作者
    async with SessionLocal() as session:
        await bind_browser_agent_rls(
            session, device_id=dataset["device_b"], workspace_id=dataset["ws_b"]
        )
        authors = (await session.execute(text("select id from tracked_authors"))).scalars().all()
        assert authors == [dataset["author_b"]]