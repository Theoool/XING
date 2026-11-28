"""IP Profile 服务层测试。

测的不是 CRUD，是四件在真实使用中会坏掉的事：

1. **主表与当前快照不分叉**。主表字段是「最新一版长什么样」的物化投影，
   两次写入只要有一处忘了同步，就会出现「保存成功但读出来是旧值」。
2. **版本号在并发下不撞**。两个请求同时改定位，必须得到 v2 和 v3，
   而不是两条 v2（唯一约束会拒绝其中一条，用户看到的是 500）。
3. **增量改不会清空没传的字段**。只改 positioning 时 bio 必须还在。
4. **一个工作区只有一条 Profile**。第二次创建是 409，不是第二条记录。

用真实数据库 + 真实 RLS 上下文（``bind_rls``），不 mock session：
这个服务的价值有一半在「锁和唯一约束替你挡住了什么」，mock 掉就什么都没测。
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.core.dev_identity import ensure_dev_identity
from xing.core.errors import ApiError
from xing.db.session import SessionLocal, bind_rls
from xing.schemas.profile import (
    PillarCreate,
    PillarUpdate,
    ProfileCreate,
    ProfileFields,
    ProfilePatch,
    ProfileVersionCreate,
)
from xing.services import ip_profile_service, workspace_service
from xing.services.ip_profile_service import PROFILE_FIELDS


@asynccontextmanager
async def _session(user_id: UUID, workspace_id: UUID) -> AsyncIterator[AsyncSession]:
    """一个绑好租户上下文的会话。

    必须绑：ip_profiles 等三张表都开了 RLS，不绑上下文时连 INSERT 都会被
    WITH CHECK 拒绝（表现为 42501，不是空结果）。
    """
    async with SessionLocal() as session:
        await bind_rls(session, user_id=user_id, workspace_id=workspace_id)
        yield session


@pytest.fixture
async def ctx() -> AsyncIterator[tuple[UUID, UUID]]:
    """(user_id, workspace_id)。用完删工作区，三张表随之级联消失。"""
    identity = await ensure_dev_identity()
    async with SessionLocal() as session:
        workspace = await workspace_service.create_workspace(
            session, user_id=identity.user_id, name=f"profile-{uuid4()}"
        )

    yield identity.user_id, workspace.id

    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(text("delete from workspaces where id = :id"), {"id": workspace.id})
    await admin.dispose()


async def _create(user_id: UUID, workspace_id: UUID, **fields: object) -> dict:
    async with _session(user_id, workspace_id) as session:
        out = await ip_profile_service.create_profile(
            session,
            workspace_id=workspace_id,
            user_id=user_id,
            payload=ProfileCreate(change_summary="首次建立", **fields),  # type: ignore[arg-type]
        )
        return out.model_dump()


async def test_create_writes_v1_and_materializes(ctx: tuple[UUID, UUID]) -> None:
    user_id, workspace_id = ctx
    created = await _create(
        user_id,
        workspace_id,
        display_name="张三",
        headline="独立开发者",
        positioning="面向独立开发者的 AI 工具观察",
        voice={"tone": "克制"},
    )

    assert created["current_version_number"] == 1
    assert created["current_version"]["version_number"] == 1
    assert created["current_version"]["change_summary"] == "首次建立"

    # 主表是当前版本的投影——两者只要有一处不一致，说明有代码绕过了唯一写入口。
    snapshot = created["current_version"]["snapshot"]
    for name in PROFILE_FIELDS:
        assert created[name] == snapshot[name], f"主表与快照不一致: {name}"


async def test_patch_keeps_untouched_fields(ctx: tuple[UUID, UUID]) -> None:
    user_id, workspace_id = ctx
    created = await _create(
        user_id, workspace_id, display_name="张三", bio="十年后端", headline="独立开发者"
    )

    async with _session(user_id, workspace_id) as session:
        out = await ip_profile_service.patch_profile(
            session,
            workspace_id=workspace_id,
            profile_id=UUID(str(created["id"])),
            user_id=user_id,
            payload=ProfilePatch(positioning="只改这一项", change_summary="补充定位"),
        )

    assert out.current_version_number == 2
    assert out.positioning == "只改这一项"
    # 没传的字段必须原样保留。用 exclude_none 实现的话这里会变成 None。
    assert out.bio == "十年后端"
    assert out.headline == "独立开发者"


async def test_patch_can_clear_optional_field(ctx: tuple[UUID, UUID]) -> None:
    """显式传 null 表示「删掉这句话」，与「没传」必须区分开。"""
    user_id, workspace_id = ctx
    created = await _create(user_id, workspace_id, display_name="张三", headline="一句话身份")

    async with _session(user_id, workspace_id) as session:
        out = await ip_profile_service.patch_profile(
            session,
            workspace_id=workspace_id,
            profile_id=UUID(str(created["id"])),
            user_id=user_id,
            payload=ProfilePatch(headline=None, change_summary="删掉旧头衔"),
        )

    assert out.headline is None


async def test_patch_rejects_null_display_name(ctx: tuple[UUID, UUID]) -> None:
    user_id, workspace_id = ctx
    created = await _create(user_id, workspace_id, display_name="张三")

    async with _session(user_id, workspace_id) as session:
        with pytest.raises(ApiError) as exc:
            await ip_profile_service.patch_profile(
                session,
                workspace_id=workspace_id,
                profile_id=UUID(str(created["id"])),
                user_id=user_id,
                payload=ProfilePatch(display_name=None, change_summary="试试清空"),
            )
    assert exc.value.status_code == 422


async def test_second_profile_is_conflict(ctx: tuple[UUID, UUID]) -> None:
    user_id, workspace_id = ctx
    await _create(user_id, workspace_id, display_name="张三")

    async with _session(user_id, workspace_id) as session:
        with pytest.raises(ApiError) as exc:
            await ip_profile_service.create_profile(
                session,
                workspace_id=workspace_id,
                user_id=user_id,
                payload=ProfileCreate(display_name="李四"),
            )
    assert exc.value.status_code == 409
    assert exc.value.code == "PROFILE_EXISTS"


async def test_versions_are_immutable_and_marked(ctx: tuple[UUID, UUID]) -> None:
    user_id, workspace_id = ctx
    created = await _create(user_id, workspace_id, display_name="张三")

    async with _session(user_id, workspace_id) as session:
        for index, positioning in enumerate(("方向 A", "方向 B"), start=1):
            await ip_profile_service.add_version(
                session,
                workspace_id=workspace_id,
                profile_id=UUID(str(created["id"])),
                user_id=user_id,
                payload=ProfileVersionCreate(
                    snapshot=ProfileFields(
                        display_name="张三",
                        positioning=positioning,
                        voice={"tone": "克制"},
                    ),
                    change_summary=f"第 {index} 次调整",
                ),
            )

        versions = await ip_profile_service.list_versions(
            session, workspace_id=workspace_id, profile_id=UUID(str(created["id"]))
        )

    assert [v.version_number for v in versions] == [3, 2, 1]
    assert [v.is_current for v in versions] == [True, False, False]
    # 历史版本的内容不会被后来的版本改写——这是 append-only 的意义。
    assert versions[0].snapshot["positioning"] == "方向 B"
    assert versions[1].snapshot["positioning"] == "方向 A"


async def test_concurrent_versions_do_not_collide(ctx: tuple[UUID, UUID]) -> None:
    """两个并发写必须得到 v2 和 v3。

    没有行锁时两者都读到 current=1、都写 v2，第二次撞
    ``ip_profile_versions_unique``，用户看到的是 500 而不是「保存成功」。
    """
    user_id, workspace_id = ctx
    created = await _create(user_id, workspace_id, display_name="张三")
    profile_id = UUID(str(created["id"]))

    async def write(positioning: str) -> int:
        async with _session(user_id, workspace_id) as session:
            out = await ip_profile_service.add_version(
                session,
                workspace_id=workspace_id,
                profile_id=profile_id,
                user_id=user_id,
                payload=ProfileVersionCreate(
                    snapshot=ProfileFields(display_name="张三", positioning=positioning),
                    change_summary=positioning,
                ),
            )
            return out.current_version_number

    numbers = await asyncio.gather(write("并发 A"), write("并发 B"))
    assert sorted(numbers) == [2, 3]


async def test_pillars_crud_and_archive(ctx: tuple[UUID, UUID]) -> None:
    user_id, workspace_id = ctx
    created = await _create(user_id, workspace_id, display_name="张三")
    profile_id = UUID(str(created["id"]))

    async with _session(user_id, workspace_id) as session:
        first = await ip_profile_service.add_pillar(
            session,
            workspace_id=workspace_id,
            profile_id=profile_id,
            payload=PillarCreate(name="AI 工具", weight=Decimal("0.6")),
        )
        await ip_profile_service.add_pillar(
            session,
            workspace_id=workspace_id,
            profile_id=profile_id,
            payload=PillarCreate(name="独立开发"),
        )

        # 重名必须拒绝：fit_reason 要能把选题指到「某一个」支柱上。
        with pytest.raises(ApiError) as exc:
            await ip_profile_service.add_pillar(
                session,
                workspace_id=workspace_id,
                profile_id=profile_id,
                payload=PillarCreate(name="AI 工具"),
            )
        assert exc.value.status_code == 409

        listed = await ip_profile_service.list_pillars(
            session, workspace_id=workspace_id, profile_id=profile_id
        )
        # 按权重降序：0.6 在前
        assert [p.name for p in listed] == ["AI 工具", "独立开发"]

        await ip_profile_service.update_pillar(
            session,
            workspace_id=workspace_id,
            profile_id=profile_id,
            pillar_id=first.id,
            payload=PillarUpdate(status="ARCHIVED"),
        )

        active = await ip_profile_service.list_pillars(
            session, workspace_id=workspace_id, profile_id=profile_id
        )
        everything = await ip_profile_service.list_pillars(
            session, workspace_id=workspace_id, profile_id=profile_id, include_archived=True
        )

    # 归档的默认不出现——否则前端会推荐一个用户已经放弃的方向。
    assert [p.name for p in active] == ["独立开发"]
    assert len(everything) == 2


async def test_missing_profile_is_404(ctx: tuple[UUID, UUID]) -> None:
    user_id, workspace_id = ctx
    async with _session(user_id, workspace_id) as session:
        with pytest.raises(ApiError) as exc:
            await ip_profile_service.get_current(session, workspace_id=workspace_id)
    assert exc.value.status_code == 404
    assert exc.value.code == "PROFILE_NOT_FOUND"


async def test_rls_hides_rows_from_another_workspace(ctx: tuple[UUID, UUID]) -> None:
    """租户隔离由 RLS 保证，不是靠每条 SQL 都记得写 where。

    这里刻意**不带 where**（直接 count 全表），让策略成为唯一的过滤器。
    漏掉 ``ENABLE ROW LEVEL SECURITY`` 或 policy 的 ``WITH CHECK``，
    这条会立刻红——它比任何一条「按 workspace_id 查」的服务层测试都更能
    抓住「新表忘了加 RLS」这种错误。
    """
    user_id, workspace_id = ctx
    await _create(user_id, workspace_id, display_name="张三")

    async with SessionLocal() as session:
        other = await workspace_service.create_workspace(
            session, user_id=user_id, name=f"other-{uuid4()}"
        )

    try:
        async with _session(user_id, workspace_id) as session:
            mine = await session.scalar(text("select count(*) from ip_profiles"))
        async with _session(user_id, other.id) as session:
            theirs = await session.scalar(text("select count(*) from ip_profiles"))

        assert mine == 1
        assert theirs == 0
    finally:
        admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
        async with admin.begin() as conn:
            await conn.execute(text("delete from workspaces where id = :id"), {"id": other.id})
        await admin.dispose()
