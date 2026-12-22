"""作者追踪领域服务（T1.1）端到端：创建 → 入队 → 领取 → 完成 → 作品/快照/事件。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.core.dev_identity import ensure_dev_identity
from xing.core.errors import ApiError
from xing.db.session import SessionLocal, bind_browser_agent_rls, bind_rls
from xing.models.activity import ActivityEvent
from xing.models.author import AuthorSyncJob, AuthorWork, AuthorWorkSnapshot, TrackedAuthor
from xing.models.browser import PlatformAccount
from xing.models.viral import ViralReport
from xing.schemas.author import AuthorCreateIn, AuthorUpdateIn
from xing.schemas.browser_author_sync import (
    AuthorProfileSnapshot,
    AuthorSyncCompleteIn,
    AuthorWorkItem,
    AuthorWorkStats,
    ClaimedAuthorSyncJobOut,
)
from xing.services import author_service
from xing.services.browser_device_service import BrowserDeviceContext

PROFILE_ID = "MS4wLjABAAAA_author_service_test"
HOME_URL = f"https://www.douyin.com/user/{PROFILE_ID}"


@dataclass
class AuthorEnv:
    user_id: UUID
    workspace_id: UUID
    device_id: UUID
    account_id: UUID

    @property
    def device(self) -> BrowserDeviceContext:
        return BrowserDeviceContext(
            device_id=self.device_id, workspace_id=self.workspace_id, name="PC-TEST"
        )


@pytest.fixture
async def env():
    """dev 工作区 + 一台 ACTIVE 设备 + 一个 DOUYIN platform account；结束清理。"""
    identity = await ensure_dev_identity()
    assert identity is not None
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)

    async def cleanup(conn) -> None:
        await conn.execute(
            text("delete from tracked_authors where workspace_id = :w"),
            {"w": identity.workspace_id},
        )
        await conn.execute(
            text(
                "delete from activity_events where workspace_id = :w"
                " and source = 'douyin_author'"
            ),
            {"w": identity.workspace_id},
        )

    async with admin.begin() as conn:
        await cleanup(conn)
        await conn.execute(
            text(
                "delete from platform_accounts where workspace_id = :w and platform = 'DOUYIN'"
            ),
            {"w": identity.workspace_id},
        )
        device_id = (
            await conn.execute(
                text(
                    "insert into browser_devices (workspace_id, name, status, token_hash)"
                    " values (:w, 'author-test', 'ACTIVE', :h) returning id"
                ),
                {"w": identity.workspace_id, "h": f"author-test-{uuid4()}"},
            )
        ).scalar_one()
        account_id = (
            await conn.execute(
                text(
                    "insert into platform_accounts"
                    " (workspace_id, device_id, platform, profile_key, display_name)"
                    " values (:w, :d, 'DOUYIN', :pk, '抖音测试号') returning id"
                ),
                {"w": identity.workspace_id, "d": device_id, "pk": f"douyin-{uuid4().hex[:8]}"},
            )
        ).scalar_one()

    env = AuthorEnv(identity.user_id, identity.workspace_id, device_id, account_id)
    try:
        yield env
    finally:
        async with admin.begin() as conn:
            await cleanup(conn)
            await conn.execute(
                text("delete from platform_accounts where id = :a"), {"a": env.account_id}
            )
            await conn.execute(
                text("delete from browser_devices where id = :d"), {"d": env.device_id}
            )
        await admin.dispose()


def _item(work_id: str, *, likes: int = 10, published: datetime | None = None) -> AuthorWorkItem:
    return AuthorWorkItem(
        work_id=work_id,
        url=f"https://www.douyin.com/video/{work_id}",
        title=f"作品 {work_id}",
        description="描述",
        duration_ms=10_000,
        published_at=published or datetime(2026, 12, 12, 6, 10, 15, tzinfo=UTC),
        stats=AuthorWorkStats(likes=likes, comments=1, shares=2, saves=3),
        media={"video_url": "https://cdn.example/v.mp4"},
    )


async def _create_author(env: AuthorEnv) -> UUID:
    async with SessionLocal() as session:
        await bind_rls(session, user_id=env.user_id, workspace_id=env.workspace_id)
        author = await author_service.create_tracked_author(
            session,
            workspace_id=env.workspace_id,
            user_id=env.user_id,
            payload=AuthorCreateIn(url=HOME_URL),
        )
        return author.id


async def _claim(env: AuthorEnv) -> ClaimedAuthorSyncJobOut | None:
    async with SessionLocal() as session:
        await bind_browser_agent_rls(
            session, device_id=env.device_id, workspace_id=env.workspace_id
        )
        return await author_service.claim_next_author_sync(session, env.device)


async def _complete(
    env: AuthorEnv, claimed: ClaimedAuthorSyncJobOut, payload: AuthorSyncCompleteIn
):
    async with SessionLocal() as session:
        await bind_browser_agent_rls(
            session, device_id=env.device_id, workspace_id=env.workspace_id
        )
        return await author_service.complete_author_sync(
            session, env.device, job_id=claimed.id, payload=payload
        )


async def test_create_author_from_url_enqueues_manual_job(env: AuthorEnv) -> None:
    async with SessionLocal() as session:
        await bind_rls(session, user_id=env.user_id, workspace_id=env.workspace_id)
        author = await author_service.create_tracked_author(
            session,
            workspace_id=env.workspace_id,
            user_id=env.user_id,
            payload=AuthorCreateIn(url=HOME_URL, auto_chase=True),
        )
        assert author.platform == "douyin"
        assert author.platform_author_id == PROFILE_ID
        assert author.status == "ACTIVE"
        assert author.auto_chase is True
        assert author.sync_interval_seconds == settings.author_sync_default_interval_seconds

        job = await session.scalar(
            select(AuthorSyncJob).where(AuthorSyncJob.author_id == author.id)
        )
        assert job is not None
        assert job.reason == "MANUAL"
        assert job.state == "SCHEDULED"
        assert job.device_id == env.device_id


async def test_duplicate_author_is_rejected(env: AuthorEnv) -> None:
    await _create_author(env)
    async with SessionLocal() as session:
        await bind_rls(session, user_id=env.user_id, workspace_id=env.workspace_id)
        with pytest.raises(ApiError) as exc:
            await author_service.create_tracked_author(
                session,
                workspace_id=env.workspace_id,
                user_id=env.user_id,
                payload=AuthorCreateIn(platform_author_id=PROFILE_ID),
            )
        assert exc.value.status_code == 409
        assert exc.value.code == "AUTHOR_ALREADY_TRACKED"


async def test_unknown_url_is_rejected(env: AuthorEnv) -> None:
    async with SessionLocal() as session:
        await bind_rls(session, user_id=env.user_id, workspace_id=env.workspace_id)
        with pytest.raises(ApiError) as exc:
            await author_service.create_tracked_author(
                session,
                workspace_id=env.workspace_id,
                user_id=env.user_id,
                payload=AuthorCreateIn(url="https://example.com/whatever"),
            )
        assert exc.value.code == "AUTHOR_URL_UNRECOGNIZED"


async def test_claim_then_complete_creates_works_snapshots_and_events(env: AuthorEnv) -> None:
    author_id = await _create_author(env)
    claimed = await _claim(env)
    assert claimed is not None
    assert claimed.author_id == author_id
    assert claimed.platform_author_id == PROFILE_ID
    assert claimed.fencing_token == 1
    assert claimed.page_limit == 1
    assert claimed.cursor is None

    payload = AuthorSyncCompleteIn(
        lease_id=claimed.lease_id,
        fencing_token=claimed.fencing_token,
        outcome="SUCCEEDED",
        profile=AuthorProfileSnapshot(nickname="一零.", follower_count=241072, work_count=937),
        items=[_item("w-1", likes=3230), _item("w-2", likes=88)],
        has_more=False,
    )
    job = await _complete(env, claimed, payload)
    assert job.state == "SUCCEEDED"
    assert job.result_summary == {"items": 2, "new": 2, "has_more": False}

    async with SessionLocal() as session:
        await bind_rls(session, user_id=env.user_id, workspace_id=env.workspace_id)
        author = await session.get(TrackedAuthor, author_id)
        assert author is not None
        assert author.nickname == "一零."
        assert author.follower_count == 241072
        assert author.work_count == 937
        assert author.last_success_at is not None
        assert author.consecutive_failures == 0
        account = await session.get(PlatformAccount, env.account_id)
        assert account is not None
        assert account.status == "READY"

        works = list(
            (
                await session.execute(select(AuthorWork).where(AuthorWork.author_id == author_id))
            ).scalars()
        )
        assert len(works) == 2
        by_work = {w.platform_work_id: w for w in works}
        assert by_work["w-1"].media_urls["video_url"] == "https://cdn.example/v.mp4"

        snaps = list(
            (
                await session.execute(
                    select(AuthorWorkSnapshot).where(
                        AuthorWorkSnapshot.work_id == by_work["w-1"].id
                    )
                )
            ).scalars()
        )
        assert len(snaps) == 1
        assert snaps[0].stats["likes"] == 3230

        events = list(
            (
                await session.execute(
                    select(ActivityEvent).where(
                        ActivityEvent.workspace_id == env.workspace_id,
                        ActivityEvent.source == "douyin_author",
                    )
                )
            ).scalars()
        )
        assert len(events) == 2
        assert {e.event_type for e in events} == {"author.new_work"}


async def test_second_complete_with_same_lease_is_rejected(env: AuthorEnv) -> None:
    await _create_author(env)
    claimed = await _claim(env)
    assert claimed is not None
    payload = AuthorSyncCompleteIn(
        lease_id=claimed.lease_id,
        fencing_token=claimed.fencing_token,
        outcome="SUCCEEDED",
        items=[],
        has_more=False,
    )
    await _complete(env, claimed, payload)
    with pytest.raises(ApiError) as exc:
        await _complete(env, claimed, payload)
    assert exc.value.status_code == 409
    assert exc.value.code == "AUTHOR_SYNC_LEASE_LOST"


async def test_snapshot_dedupes_identical_stats(env: AuthorEnv) -> None:
    author_id = await _create_author(env)
    claimed = await _claim(env)
    assert claimed is not None
    first = AuthorSyncCompleteIn(
        lease_id=claimed.lease_id,
        fencing_token=claimed.fencing_token,
        outcome="SUCCEEDED",
        items=[_item("w-1", likes=100)],
        has_more=False,
    )
    await _complete(env, claimed, first)

    # 同一个作者再同步一次：改一个指标 → 追加一条快照；再同值 → 不追加。
    async with SessionLocal() as session:
        await bind_rls(session, user_id=env.user_id, workspace_id=env.workspace_id)
        author = await session.get(TrackedAuthor, author_id)
        assert author is not None
        author.next_sync_at = datetime.now(UTC) - timedelta(seconds=5)
        await session.commit()
    async with SessionLocal() as session:
        await bind_rls(session, user_id=env.user_id, workspace_id=env.workspace_id)
        scheduled = await author_service.enqueue_due_author_sync(session, limit=10)
        assert scheduled >= 1

    claimed2 = await _claim(env)
    assert claimed2 is not None
    second = AuthorSyncCompleteIn(
        lease_id=claimed2.lease_id,
        fencing_token=claimed2.fencing_token,
        outcome="SUCCEEDED",
        items=[_item("w-1", likes=250)],
        has_more=False,
    )
    await _complete(env, claimed2, second)

    async with SessionLocal() as session:
        await bind_rls(session, user_id=env.user_id, workspace_id=env.workspace_id)
        work = await session.scalar(select(AuthorWork).where(AuthorWork.author_id == author_id))
        assert work is not None
        snaps = list(
            (
                await session.execute(
                    select(AuthorWorkSnapshot)
                    .where(AuthorWorkSnapshot.work_id == work.id)
                    .order_by(AuthorWorkSnapshot.captured_at.asc())
                )
            ).scalars()
        )
        assert [s.stats["likes"] for s in snaps] == [100, 250]


async def test_failed_auth_required_marks_author_and_backs_off(env: AuthorEnv) -> None:
    author_id = await _create_author(env)
    claimed = await _claim(env)
    assert claimed is not None
    payload = AuthorSyncCompleteIn(
        lease_id=claimed.lease_id,
        fencing_token=claimed.fencing_token,
        outcome="FAILED",
        error_code="AUTH_REQUIRED",
        error_message="需要登录抖音",
    )
    job = await _complete(env, claimed, payload)
    assert job.state == "FAILED"

    async with SessionLocal() as session:
        await bind_rls(session, user_id=env.user_id, workspace_id=env.workspace_id)
        author = await session.get(TrackedAuthor, author_id)
        assert author is not None
        assert author.status == "AUTH_REQUIRED"
        assert author.consecutive_failures == 1
        assert author.last_error is not None
        assert author.last_error["code"] == "AUTH_REQUIRED"
        assert author.next_sync_at is not None
        assert author.next_sync_at > datetime.now(UTC)
        account = await session.get(PlatformAccount, env.account_id)
        assert account is not None
        assert account.status == "AUTH_REQUIRED"


async def test_enqueue_due_schedules_author_and_pushes_next_sync(env: AuthorEnv) -> None:
    author_id = await _create_author(env)
    claimed = await _claim(env)
    assert claimed is not None
    done = AuthorSyncCompleteIn(
        lease_id=claimed.lease_id,
        fencing_token=claimed.fencing_token,
        outcome="SUCCEEDED",
        items=[],
        has_more=False,
    )
    await _complete(env, claimed, done)

    async with SessionLocal() as session:
        await bind_rls(session, user_id=env.user_id, workspace_id=env.workspace_id)
        author = await session.get(TrackedAuthor, author_id)
        assert author is not None
        author.next_sync_at = datetime.now(UTC) - timedelta(seconds=5)
        await session.commit()

    async with SessionLocal() as session:
        await bind_rls(session, user_id=env.user_id, workspace_id=env.workspace_id)
        scheduled = await author_service.enqueue_due_author_sync(session, limit=10)
        assert scheduled == 1

        author = await session.get(TrackedAuthor, author_id)
        assert author is not None
        assert author.next_sync_at is not None
        assert author.next_sync_at > datetime.now(UTC)

        jobs = list(
            (
                await session.execute(
                    select(AuthorSyncJob).where(
                        AuthorSyncJob.author_id == author_id,
                        AuthorSyncJob.state == "SCHEDULED",
                    )
                )
            ).scalars()
        )
        assert len(jobs) == 1
        assert jobs[0].reason == "SCHEDULE"


async def test_update_pause_resume_and_delete(env: AuthorEnv) -> None:
    author_id = await _create_author(env)
    async with SessionLocal() as session:
        await bind_rls(session, user_id=env.user_id, workspace_id=env.workspace_id)
        author = await session.get(TrackedAuthor, author_id)
        assert author is not None
        updated = await author_service.update_tracked_author(
            session,
            author=author,
            payload=AuthorUpdateIn(
                auto_chase=True, sync_interval_seconds=3600, status="PAUSED"
            ),
        )
        assert updated.auto_chase is True
        assert updated.sync_interval_seconds == 3600
        assert updated.status == "PAUSED"

        resumed = await author_service.update_tracked_author(
            session, author=updated, payload=AuthorUpdateIn(status="ACTIVE")
        )
        assert resumed.status == "ACTIVE"
        assert resumed.next_sync_at is not None

        await author_service.delete_tracked_author(session, author=resumed)
        with pytest.raises(ApiError) as exc:
            await author_service.get_tracked_author(
                session, workspace_id=env.workspace_id, author_id=author_id
            )
        assert exc.value.status_code == 404


async def test_list_author_works_paginates(env: AuthorEnv) -> None:
    author_id = await _create_author(env)
    claimed = await _claim(env)
    assert claimed is not None
    base = datetime(2026, 12, 1, 0, 0, 0, tzinfo=UTC)
    payload = AuthorSyncCompleteIn(
        lease_id=claimed.lease_id,
        fencing_token=claimed.fencing_token,
        outcome="SUCCEEDED",
        items=[
            _item("w-1", published=base),
            _item("w-2", published=base + timedelta(days=1)),
            _item("w-3", published=base + timedelta(days=2)),
        ],
        has_more=False,
    )
    await _complete(env, claimed, payload)

    async with SessionLocal() as session:
        await bind_rls(session, user_id=env.user_id, workspace_id=env.workspace_id)
        page1, cursor = await author_service.list_author_works(
            session, author_id=author_id, limit=2
        )
        assert [w.platform_work_id for w in page1] == ["w-3", "w-2"]
        assert cursor is not None
        page2, cursor2 = await author_service.list_author_works(
            session, author_id=author_id, limit=2, cursor=cursor
        )
        assert [w.platform_work_id for w in page2] == ["w-1"]
        assert cursor2 is None

async def test_worker_maintenance_schedules_due_author(env: AuthorEnv) -> None:
    """T1.5：worker 的 _maintenance 调度入口把到期作者排成 SCHEDULE 任务。"""
    from xing.worker import main as worker_main

    author_id = await _create_author(env)
    async with SessionLocal() as session:
        await bind_rls(session, user_id=env.user_id, workspace_id=env.workspace_id)
        author = await session.get(TrackedAuthor, author_id)
        assert author is not None
        job = await session.scalar(
            select(AuthorSyncJob).where(AuthorSyncJob.author_id == author_id)
        )
        assert job is not None
        job.state = "SUCCEEDED"  # 关掉 create 时排的 MANUAL，腾出「未完成任务」的唯一槽
        author.next_sync_at = datetime.now(UTC) - timedelta(seconds=5)
        await session.commit()

    await worker_main._schedule_author_sync()

    async with SessionLocal() as session:
        await bind_rls(session, user_id=env.user_id, workspace_id=env.workspace_id)
        jobs = list(
            (
                await session.execute(
                    select(AuthorSyncJob).where(
                        AuthorSyncJob.author_id == author_id,
                        AuthorSyncJob.state == "SCHEDULED",
                    )
                )
            ).scalars()
        )
        assert len(jobs) == 1
        assert jobs[0].reason == "SCHEDULE"


async def test_create_author_from_wechat_article_link(env: AuthorEnv) -> None:
    """公众号：文章链接里的 __biz 就是 mp 后台 appmsg 接口的 fakeid。"""
    async with SessionLocal() as session:
        await bind_rls(session, user_id=env.user_id, workspace_id=env.workspace_id)
        author = await author_service.create_tracked_author(
            session,
            workspace_id=env.workspace_id,
            user_id=env.user_id,
            payload=AuthorCreateIn(
                url=(
                    "https://mp.weixin.qq.com/s?__biz=MzA3NDk1NjY4NQ=="
                    "&mid=2247483647&idx=1&sn=abc"
                )
            ),
        )
        assert author.platform == "wechat_mp"
        assert author.platform_author_id == "MzA3NDk1NjY4NQ=="


async def test_wechat_link_without_biz_creates_pending_author(env: AuthorEnv) -> None:
    """短文章链接（无 __biz）不再直接 422：存 pending:url 占位，worker 打开文章页解析。"""
    async with SessionLocal() as session:
        await bind_rls(session, user_id=env.user_id, workspace_id=env.workspace_id)
        author = await author_service.create_tracked_author(
            session,
            workspace_id=env.workspace_id,
            user_id=env.user_id,
            payload=AuthorCreateIn(url="https://mp.weixin.qq.com/s/AbCdEf"),
        )
        assert author.platform == "wechat_mp"
        assert author.platform_author_id.startswith("pending:url:")
        assert author.url == "https://mp.weixin.qq.com/s/AbCdEf"


async def test_wechat_author_by_name_resolves_fakeid_on_complete(env: AuthorEnv) -> None:
    """只给公众号名称 → 占位；claim 带搜索词；complete 回写解析出的 fakeid + profile。"""
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(
            text(
                "delete from platform_accounts"
                " where workspace_id = :w and platform = 'WECHAT'"
            ),
            {"w": env.workspace_id},
        )
        wechat_account_id = (
            await conn.execute(
                text(
                    "insert into platform_accounts"
                    " (workspace_id, device_id, platform, profile_key, display_name)"
                    " values (:w, :d, 'WECHAT', :pk, '公众号测试号') returning id"
                ),
                {
                    "w": env.workspace_id,
                    "d": env.device_id,
                    "pk": f"wechat-{uuid4().hex[:8]}",
                },
            )
        ).scalar_one()

    try:
        async with SessionLocal() as session:
            await bind_rls(session, user_id=env.user_id, workspace_id=env.workspace_id)
            author = await author_service.create_tracked_author(
                session,
                workspace_id=env.workspace_id,
                user_id=env.user_id,
                payload=AuthorCreateIn(nickname="某公众号"),
            )
            author_id = author.id
            assert author.platform == "wechat_mp"
            assert author.platform_author_id.startswith("pending:wechat:")
            assert author.nickname == "某公众号"

        claimed = await _claim(env)
        assert claimed is not None
        assert claimed.platform == "wechat_mp"
        assert claimed.platform_author_id.startswith("pending:")
        assert claimed.author_nickname == "某公众号"

        resolved = await _complete(
            env,
            claimed,
            AuthorSyncCompleteIn(
                lease_id=claimed.lease_id,
                fencing_token=claimed.fencing_token,
                outcome="SUCCEEDED",
                profile=AuthorProfileSnapshot(
                    nickname="某公众号",
                    avatar_url="https://mmbiz.qpic.cn/a.jpg",
                    signature="每天一篇",
                ),
                resolved_author_id="MzA3NDk1NjY4NQ==",
                items=[
                    AuthorWorkItem(
                        work_id="wx-1",
                        url="https://mp.weixin.qq.com/s?__biz=MzA3NDk1NjY4NQ==&mid=1",
                        title="公众号文章一",
                        description="摘要",
                        media_kind="article",
                        stats={},
                    )
                ],
                has_more=False,
            ),
        )
        assert resolved.state == "SUCCEEDED"

        async with SessionLocal() as session:
            await bind_rls(session, user_id=env.user_id, workspace_id=env.workspace_id)
            author = await session.get(TrackedAuthor, author_id)
            assert author is not None
            assert author.platform_author_id == "MzA3NDk1NjY4NQ=="
            assert author.nickname == "某公众号"
            assert author.avatar_url == "https://mmbiz.qpic.cn/a.jpg"
            assert author.signature == "每天一篇"
            job = await session.get(AuthorSyncJob, claimed.id)
            assert job is not None
            assert job.result_summary["resolved_author_id"] == "MzA3NDk1NjY4NQ=="
    finally:
        async with admin.begin() as conn:
            await conn.execute(
                text("delete from tracked_authors where workspace_id = :w"),
                {"w": env.workspace_id},
            )
            await conn.execute(
                text("delete from platform_accounts where id = :a"),
                {"a": wechat_account_id},
            )
        await admin.dispose()


async def test_auto_chase_creates_reports_for_new_works(env: AuthorEnv) -> None:
    """auto_chase=True：本次新出现的作品各建一份追爆款报告（VIDEO → 排 ingest）。"""
    async with SessionLocal() as session:
        await bind_rls(session, user_id=env.user_id, workspace_id=env.workspace_id)
        author = await author_service.create_tracked_author(
            session,
            workspace_id=env.workspace_id,
            user_id=env.user_id,
            payload=AuthorCreateIn(url=HOME_URL, auto_chase=True),
        )
        author_id = author.id

    claimed = await _claim(env)
    assert claimed is not None
    payload = AuthorSyncCompleteIn(
        lease_id=claimed.lease_id,
        fencing_token=claimed.fencing_token,
        outcome="SUCCEEDED",
        items=[
            AuthorWorkItem(
                work_id="w-auto-1",
                url="https://www.douyin.com/video/w-auto-1",
                title="自动追1",
                description="自动追1",
                stats=AuthorWorkStats(likes=10),
                media={"video_url": "https://v9-dy-o.zjcdn.com/v1.mp4"},
            ),
            AuthorWorkItem(
                work_id="w-auto-2",
                url="https://www.douyin.com/video/w-auto-2",
                title="自动追2",
                description="自动追2",
                stats=AuthorWorkStats(likes=20),
                media={"video_url": "https://v9-dy-o.zjcdn.com/v2.mp4"},
            ),
        ],
        has_more=False,
    )
    await _complete(env, claimed, payload)

    async with SessionLocal() as session:
        await bind_rls(session, user_id=env.user_id, workspace_id=env.workspace_id)
        works = list(
            (
                await session.execute(
                    select(AuthorWork).where(AuthorWork.author_id == author_id)
                )
            ).scalars()
        )
        assert len(works) == 2
        work_ids = {work.id for work in works}
        reports = list(
            (
                await session.execute(
                    select(ViralReport).where(ViralReport.author_work_id.in_(work_ids))
                )
            ).scalars()
        )
    assert len(reports) == 2
    assert {report.media_kind for report in reports} == {"VIDEO"}
    assert {report.status for report in reports} == {"QUEUED"}
