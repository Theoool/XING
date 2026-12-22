"""IP Profile 服务。

结构照抄 ``strategy_service``（版本化对象是这个仓库的既定模式），但多了一条
它没有的约束：**主表字段是当前版本的物化投影，不是第二份真相。**

``ip_profiles`` 上存了 display_name / positioning / voice 这些字段，同时
``ip_profile_versions.snapshot`` 也存了一份全量。这看起来像双真相，实际不是——
版本表是历史，主表是「最新那一版的长什么样」。为了让这个说法成立，两者**只在一个
函数里同时写**（:func:`_write_version`），并且在同一事务里提交。任何绕过它的写入
都会让两者分叉，所以这里没有公开的 setter。

为什么不学 strategies 把主表字段删光、只留指针：Profile 的字段会被选题评分和
写作 prompt 直接读，每次都 join 版本表按 version_number 匹配，等于把「当前版本」
这个已经在指针里的事实再算一遍。物化一份是值得的。

并发正确性靠两件事：
 - 推进版本号在 ``SELECT ... FOR UPDATE`` 的行锁内（同 strategies）
 - ``patch`` 的「读当前快照 → 合并 → 写新版本」整段也在锁内，否则两个并发
   patch 会各自基于旧快照写新版本，后提交的那个悄悄丢掉前一个的字段
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import lazyload

from xing.core.errors import ApiError
from xing.models.profile import IpContentPillar, IpProfile, IpProfileVersion, PillarStatus
from xing.schemas.profile import (
    PillarCreate,
    PillarOut,
    PillarUpdate,
    ProfileCreate,
    ProfileFields,
    ProfileOut,
    ProfilePatch,
    ProfileVersionCreate,
    ProfileVersionListOut,
)

#: 可版本化字段。直接取自 schema，避免「加了一个字段但忘了物化」——
#: 那种 bug 的表现是「保存成功但读出来还是旧值」，非常难查。
PROFILE_FIELDS: tuple[str, ...] = tuple(ProfileFields.model_fields)

#: 非空字段。patch 里传 null 对这些字段没有语义，必须拒绝而不是静默忽略。
_REQUIRED = frozenset({"display_name", "voice"})

#: PostgreSQL 的 unique_violation。区分它和 23502（not-null）/ 23503（外键）：
#: 只有前者代表「业务上的重复」，后两者是我们自己的代码或数据有问题。
_UNIQUE_VIOLATION = "23505"


def _is_unique_violation(exc: IntegrityError) -> bool:
    """是不是唯一约束冲突。

    ``exc.orig`` 是 asyncpg 的异常，``pgcode`` 是 PG 的错误码。拿不到就当
    「不是」——宁可漏判成一个 500（同时暴露原始栈），也不要把一个真 bug
    伪装成用户冲突。
    """
    return getattr(getattr(exc, "orig", None), "pgcode", None) == _UNIQUE_VIOLATION


def _to_out(profile: IpProfile) -> ProfileOut:
    return ProfileOut.model_validate(profile)


def _materialize(profile: IpProfile, snapshot: dict[str, Any]) -> None:
    """把快照写回主表。只由 :func:`_write_version` 调用。"""
    for name in PROFILE_FIELDS:
        if name in snapshot:
            setattr(profile, name, snapshot[name])


def _write_version(
    session: AsyncSession,
    profile: IpProfile,
    snapshot: dict[str, Any],
    *,
    version_number: int,
    user_id: UUID,
    change_summary: str | None,
    evidence: dict[str, Any] | None = None,
    evidence_gaps: list[str] | None = None,
) -> None:
    """唯一写入口：插版本 + 物化主表 + 推进指针。

    不 commit——调用方决定事务边界。这里要保证的是「三件事一起发生」，
    少任何一件都会留下一个可以说谎的状态（指针指向不存在的版本、
    主表显示旧值而历史里有新值）。
    """
    session.add(
        IpProfileVersion(
            workspace_id=profile.workspace_id,
            profile_id=profile.id,
            version_number=version_number,
            snapshot=snapshot,
            evidence=evidence or {},
            evidence_gaps=evidence_gaps or [],
            change_summary=change_summary,
            created_by=user_id,
        )
    )
    _materialize(profile, snapshot)
    profile.evidence = evidence or {}
    profile.evidence_gaps = evidence_gaps or []
    profile.current_version_number = version_number
    # Python 加法而不是 ``IpProfile.lock_version + 1`` 这个 SQL 表达式：
    # strategies 用表达式是为了躲开「读出来 +1 再写回」丢更新，但那边没有行锁。
    # 这里 add_version / patch 全都在 ``_lock`` 的行锁内，不存在并发丢计数；
    # 而 create 路径的对象还没持久化，SQL 表达式在 INSERT 里引用同名列会直接报错。
    # 注意它只是变更计数，不是乐观锁（没有 WHERE lock_version = :expected）。
    profile.lock_version = (profile.lock_version or 0) + 1


async def _lock(session: AsyncSession, *, workspace_id: UUID, profile_id: UUID) -> IpProfile:
    """锁住 Profile 行。

    ``lazyload`` 是必须的：``current_version`` 是 joined eager load，会生成
    LEFT OUTER JOIN ip_profile_versions，而 ``FOR UPDATE`` 不能作用在 outer join
    的可空侧——Postgres 直接报错。这个坑在 strategies 上踩过一次。
    """
    profile = (
        await session.execute(
            select(IpProfile)
            .options(lazyload(IpProfile.current_version))
            .where(IpProfile.workspace_id == workspace_id, IpProfile.id == profile_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if profile is None:
        raise ApiError(404, "PROFILE_NOT_FOUND", "IP Profile 不存在")
    return profile


async def create_profile(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    payload: ProfileCreate,
    evidence: dict[str, Any] | None = None,
    evidence_gaps: list[str] | None = None,
) -> ProfileOut:
    """建 Profile 并同时落 v1。

    不留「有 Profile 没版本」的中间态：``current_version`` 是 inner join，
    中间态会让这条 Profile 在 API 上「不存在」，而它明明刚从你的 POST 里回来。
    """
    existing = await session.scalar(
        select(IpProfile.id).where(IpProfile.workspace_id == workspace_id)
    )
    if existing is not None:
        # 先查再插会有竞态，但 workspace_id 上的 UNIQUE 是最终防线：
        # 并发第二个请求会撞约束，见下面的 except。
        raise ApiError(409, "PROFILE_EXISTS", "这个工作区已经有 IP Profile 了")

    snapshot = payload.model_dump(exclude={"change_summary"})
    profile = IpProfile(
        workspace_id=workspace_id,
        current_version_number=1,
        lock_version=0,
    )
    # 先物化再 flush：display_name 是 NOT NULL，不先填好会在 flush 时炸，
    # 而那个 IntegrityError 长得和「已经存在」一模一样（都是 23502/23505）。
    _materialize(profile, snapshot)
    try:
        async with session.begin_nested():
            session.add(profile)
            await session.flush()
            _write_version(
                session,
                profile,
                snapshot,
                version_number=1,
                user_id=user_id,
                change_summary=payload.change_summary,
                evidence=evidence,
                evidence_gaps=evidence_gaps,
            )
            await session.flush()
    except IntegrityError as exc:
        if _is_unique_violation(exc):
            raise ApiError(409, "PROFILE_EXISTS", "这个工作区已经有 IP Profile 了") from exc
        # NOT NULL / FK 违反照原样抛：把它们伪装成 409 会让「代码写错了」
        # 表现成「用户操作冲突」，排查时会往完全错误的方向找。
        raise

    return await get_profile(session, workspace_id=workspace_id, profile_id=profile.id)


async def get_profile(session: AsyncSession, *, workspace_id: UUID, profile_id: UUID) -> ProfileOut:
    profile = (
        await session.execute(
            select(IpProfile)
            .where(IpProfile.workspace_id == workspace_id, IpProfile.id == profile_id)
            # 会话是 expire_on_commit=False，commit 后 identity map 里的对象
            # 不会自动变新。不加这个，写完立刻重查会拿回改之前的样子。
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if profile is None:
        raise ApiError(404, "PROFILE_NOT_FOUND", "IP Profile 不存在")
    return _to_out(profile)


async def get_current(session: AsyncSession, *, workspace_id: UUID) -> ProfileOut:
    """当前工作区的 Profile。一个工作区最多一条（workspace_id UNIQUE）。"""
    profile = (
        await session.execute(
            select(IpProfile)
            .where(IpProfile.workspace_id == workspace_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if profile is None:
        raise ApiError(404, "PROFILE_NOT_FOUND", "还没有建立 IP Profile")
    return _to_out(profile)


async def list_versions(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    profile_id: UUID,
    limit: int = 20,
) -> list[ProfileVersionListOut]:
    """版本历史，新到旧。

    先确认 Profile 存在：直接查版本表也能得到空列表，但「空列表」和
    「Profile 不存在」在前端是两种提示，后者说明 id 拿错了。
    """
    current = await session.scalar(
        select(IpProfile.current_version_number).where(
            IpProfile.workspace_id == workspace_id, IpProfile.id == profile_id
        )
    )
    if current is None:
        raise ApiError(404, "PROFILE_NOT_FOUND", "IP Profile 不存在")

    versions = (
        (
            await session.execute(
                select(IpProfileVersion)
                .where(
                    IpProfileVersion.workspace_id == workspace_id,
                    IpProfileVersion.profile_id == profile_id,
                )
                .order_by(IpProfileVersion.version_number.desc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )

    return [
        ProfileVersionListOut(
            id=version.id,
            version_number=version.version_number,
            snapshot=version.snapshot,
            evidence=version.evidence,
            evidence_gaps=version.evidence_gaps,
            change_summary=version.change_summary,
            created_by=version.created_by,
            created_at=version.created_at,
            is_current=version.version_number == current,
        )
        for version in versions
    ]


async def add_version(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    profile_id: UUID,
    user_id: UUID,
    payload: ProfileVersionCreate,
) -> ProfileOut:
    """整体替换：给一份完整快照，写新版本。"""
    profile = await _lock(session, workspace_id=workspace_id, profile_id=profile_id)

    _write_version(
        session,
        profile,
        payload.snapshot.model_dump(),
        version_number=profile.current_version_number + 1,
        user_id=user_id,
        change_summary=payload.change_summary,
        evidence={
            key: [item.model_dump(mode="json") for item in value]
            for key, value in payload.evidence.items()
        },
        evidence_gaps=payload.evidence_gaps,
    )
    await session.flush()
    return await get_profile(session, workspace_id=workspace_id, profile_id=profile_id)


async def patch_profile(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    profile_id: UUID,
    user_id: UUID,
    payload: ProfilePatch,
    evidence: dict[str, Any] | None = None,
    evidence_gaps: list[str] | None = None,
) -> ProfileOut:
    """增量改：读当前快照 → 合并 → 写新版本，整段在行锁内。

    合并而不是「用 patch 覆盖整份」：用户只改了 positioning，不该把没传的
    bio 清空。但「传了空串/null」和「没传」必须区分——所以取
    ``exclude_unset``（见 ``ProfilePatch.changes``），不是 ``exclude_none``。
    """
    changes = payload.changes()
    if not changes:
        raise ApiError(422, "NOTHING_TO_CHANGE", "没有提供任何要修改的字段")

    for name in _REQUIRED & changes.keys():
        if changes[name] is None:
            if name == "voice":
                # voice 是 NOT NULL。传 null 的意图通常是「清空风格配置」，
                # 那就是空对象，不是把列置空。
                changes[name] = {}
            else:
                raise ApiError(422, "FIELD_REQUIRED", f"{name} 不能为空")

    profile = await _lock(session, workspace_id=workspace_id, profile_id=profile_id)

    current_row = (
        await session.execute(
            select(
                IpProfileVersion.snapshot,
                IpProfileVersion.evidence,
                IpProfileVersion.evidence_gaps,
            ).where(
                IpProfileVersion.profile_id == profile_id,
                IpProfileVersion.version_number == profile.current_version_number,
            )
        )
    ).one_or_none()
    if current_row is None or current_row[0] is None:
        # 指针指向一个不存在的版本。只可能是有人绕过服务层改过指针，
        # 或者迁移时数据没补全。合并一个「空基线」会静默丢掉所有旧字段。
        raise ApiError(
            409, "PROFILE_VERSION_MISSING", "当前版本快照缺失，无法增量修改，请整体提交一次"
        )
    current, current_evidence, current_gaps = current_row

    merged = {**current, **changes}
    if evidence is None:
        merged_evidence = dict(current_evidence or {})
        merged_gaps = set(current_gaps or [])
        for field in changes:
            merged_evidence.pop(field, None)
            if field not in merged_evidence:
                merged_gaps.add(field)
    else:
        merged_evidence = evidence
        merged_gaps = set(evidence_gaps or [])

    _write_version(
        session,
        profile,
        merged,
        version_number=profile.current_version_number + 1,
        user_id=user_id,
        change_summary=payload.change_summary,
        evidence=merged_evidence,
        evidence_gaps=sorted(merged_gaps),
    )
    await session.flush()
    return await get_profile(session, workspace_id=workspace_id, profile_id=profile_id)


# ---------------- 内容支柱 ----------------


async def _assert_profile(session: AsyncSession, workspace_id: UUID, profile_id: UUID) -> None:
    exists = await session.scalar(
        select(IpProfile.id).where(
            IpProfile.workspace_id == workspace_id, IpProfile.id == profile_id
        )
    )
    if exists is None:
        raise ApiError(404, "PROFILE_NOT_FOUND", "IP Profile 不存在")


async def list_pillars(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    profile_id: UUID,
    include_archived: bool = False,
) -> list[PillarOut]:
    """按权重降序。归档的默认不返回——前端拿它做「选题该往哪写」的候选，

    把已归档的混进来等于推荐一个用户已经放弃的方向。
    """
    stmt = select(IpContentPillar).where(
        IpContentPillar.workspace_id == workspace_id,
        IpContentPillar.profile_id == profile_id,
    )
    if not include_archived:
        stmt = stmt.where(IpContentPillar.status == PillarStatus.ACTIVE)

    rows = (
        (await session.execute(stmt.order_by(IpContentPillar.weight.desc(), IpContentPillar.name)))
        .scalars()
        .all()
    )
    return [PillarOut.model_validate(row) for row in rows]


async def add_pillar(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    profile_id: UUID,
    payload: PillarCreate,
) -> PillarOut:
    await _assert_profile(session, workspace_id, profile_id)
    duplicate = await session.scalar(
        select(IpContentPillar.id).where(
            IpContentPillar.workspace_id == workspace_id,
            IpContentPillar.profile_id == profile_id,
            IpContentPillar.name == payload.name,
        )
    )
    if duplicate is not None:
        raise ApiError(409, "PILLAR_EXISTS", f"已经有一个叫「{payload.name}」的支柱了")

    pillar = IpContentPillar(
        workspace_id=workspace_id,
        profile_id=profile_id,
        name=payload.name,
        description=payload.description,
        weight=payload.weight,
        status=PillarStatus.ACTIVE,
    )
    try:
        async with session.begin_nested():
            session.add(pillar)
            await session.flush()
    except IntegrityError as exc:
        # 同一个 Profile 下重名。名字是用户识别支柱的唯一方式，允许重名
        # 会让「fit_reason 指向哪个支柱」变得没有答案。
        if _is_unique_violation(exc):
            raise ApiError(409, "PILLAR_EXISTS", f"已经有一个叫「{payload.name}」的支柱了") from exc
        raise

    await session.refresh(pillar)
    return PillarOut.model_validate(pillar)


async def update_pillar(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    profile_id: UUID,
    pillar_id: UUID,
    payload: PillarUpdate,
) -> PillarOut:
    pillar = (
        await session.execute(
            select(IpContentPillar)
            .where(
                IpContentPillar.workspace_id == workspace_id,
                IpContentPillar.profile_id == profile_id,
                IpContentPillar.id == pillar_id,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if pillar is None:
        raise ApiError(404, "PILLAR_NOT_FOUND", "内容支柱不存在")
    changes = payload.changes()
    new_name = changes.get("name")
    if new_name is not None and new_name != pillar.name:
        duplicate = await session.scalar(
            select(IpContentPillar.id).where(
                IpContentPillar.workspace_id == workspace_id,
                IpContentPillar.profile_id == profile_id,
                IpContentPillar.name == new_name,
                IpContentPillar.id != pillar.id,
            )
        )
        if duplicate is not None:
            raise ApiError(409, "PILLAR_EXISTS", "已经有同名支柱了")

    for name, value in changes.items():
        if name == "name" and value is None:
            raise ApiError(422, "FIELD_REQUIRED", "name 不能为空")

    try:
        async with session.begin_nested():
            for name, value in changes.items():
                setattr(pillar, name, value)
            await session.flush()
    except IntegrityError as exc:
        if _is_unique_violation(exc):
            raise ApiError(409, "PILLAR_EXISTS", "已经有同名支柱了") from exc
        raise

    await session.refresh(pillar)
    return PillarOut.model_validate(pillar)


async def archive_pillar(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    profile_id: UUID,
    pillar_id: UUID,
) -> None:
    """归档支柱。``DELETE`` 端点的实际动作。

    不删行：``fit_reason`` 里存的是支柱名字，物理删除会让历史选题指到一个
    不存在的东西。归档把「不再推荐这个方向」和「它曾经存在过」同时保住。

    重复归档不报错（幂等）：用户点两次、或者两个标签页各点一次，都不是错误，
    目标状态已经达成了。
    """
    pillar = (
        await session.execute(
            select(IpContentPillar)
            .where(
                IpContentPillar.workspace_id == workspace_id,
                IpContentPillar.profile_id == profile_id,
                IpContentPillar.id == pillar_id,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if pillar is None:
        raise ApiError(404, "PILLAR_NOT_FOUND", "内容支柱不存在")

    if pillar.status != PillarStatus.ARCHIVED:
        pillar.status = PillarStatus.ARCHIVED
        await session.flush()


__all__ = [
    "PROFILE_FIELDS",
    "add_pillar",
    "add_version",
    "archive_pillar",
    "create_profile",
    "get_current",
    "get_profile",
    "list_pillars",
    "list_versions",
    "patch_profile",
    "update_pillar",
]
