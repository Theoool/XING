"""知识库的写入口。

三条不变量：

1. **上传不经过 API 进程**。presign 给一个直传 URL，浏览器把字节发给对象存储。
   走 API 中转等于让一个 50MB 的 PUT 占住一个 worker 线程。
2. **sha256 只在服务端算**。客户端可伪造，而它正是去重的唯一依据。代价是提交时
   要把对象读一遍 —— 对一个「传完就走」的场景可以接受。
3. **解析是任务，不是请求**。``commit`` 只把状态推进到 PENDING 并排一个
   ``parse_knowledge``，接口立刻返回。解析失败重试与接口可用性因此解耦。
"""

from __future__ import annotations

import mimetypes
from datetime import UTC, datetime, timedelta
from pathlib import PurePosixPath
from uuid import UUID

import structlog
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.errors import ApiError
from xing.knowledge import parser, usage
from xing.models.knowledge import (
    KnowledgeAsset,
    KnowledgeItem,
    KnowledgeTemplate,
    KnowledgeUsageDaily,
)
from xing.models.profile import IpContentPillar, IpProfile, PillarStatus
from xing.schemas.knowledge import (
    AssetCommitOut,
    AssetOut,
    AssetPresign,
    AssetPresignOut,
    BulkArchive,
    BulkArchiveOut,
    ItemBrief,
    ItemKind,
    ItemOut,
    ItemUpdate,
    KnowledgeTemplateCreate,
    KnowledgeTemplateOut,
    KnowledgeTemplateUpdate,
    LibraryUsage,
    PillarOption,
    PillarUsage,
    UrlImport,
    UsageSummary,
)
from xing.schemas.task import TaskCreate
from xing.services import task_service
from xing.storage import ObjectNotFound, Storage, get_storage, sha256_hex

log = structlog.get_logger(__name__)

#: 用户在前端盯着进度条，所以解析任务插队到内容流水线之前。
#: 队列排序是 ``priority×60 + 等待分钟``，10 分约等于「早一小时」。
_PARSE_PRIORITY = 10

#: 列表默认条数。知识库是「几十份文档」的量级，分页够用但没有必要做游标。
_DEFAULT_LIMIT = 50


async def _next_id(session: AsyncSession) -> UUID:
    """先向数据库要一个 uuidv7。

    对象键里要带 ``asset_id``，而 ``storage_key`` 是 NOT NULL —— 等 flush 之后
    再补键就必须先插入一个错的占位值。多一次 ``select uuidv7()`` 换掉这个
    两步写入：id 与键在同一个 INSERT 里就位，没有中间态。
    """
    value = await session.scalar(select(func.uuidv7()))
    assert value is not None  # uuidv7() 恒有值；这里只是让类型收窄
    return UUID(str(value))


def asset_key(workspace_id: UUID, asset_id: UUID, filename: str) -> str:
    """对象键。``asset_id`` 放在路径里，删除时不需要再查文件表。

    文件名只保留最后一段并去掉可能破坏 URL 的字符：``../../etc/passwd``
    在 S3 里不是路径穿越（键就是字符串），但会让人以为层级是另一回事。
    """
    safe = PurePosixPath(filename.replace("\\", "/")).name
    safe = "".join(ch for ch in safe if ch.isprintable() and ch not in '/"?#')
    return f"knowledge/{workspace_id}/{asset_id}/{safe or 'upload.bin'}"


def _mime_for(filename: str, declared: str) -> str:
    """声明的 MIME 只在它说了点东西的时候才用。

    浏览器对 ``.md`` 常给 ``application/octet-stream``，那个值不携带信息，
    存下来只会让前端显示「未知类型」。
    """
    if declared and declared != "application/octet-stream":
        return declared
    guessed, _ = mimetypes.guess_type(filename)
    return guessed or "application/octet-stream"


async def presign(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    payload: AssetPresign,
    storage: Storage | None = None,
) -> AssetPresignOut:
    """建占位行 + 签发直传 URL。

    占位行先落库是为了拿到 ``asset_id``，用它拼对象键：这样提交、删除、
    解析都只需要一个 id，不需要再传文件名。
    """
    store = storage or get_storage()

    asset_id = await _next_id(session)
    key = asset_key(workspace_id, asset_id, payload.filename)
    asset = KnowledgeAsset(
        id=asset_id,
        workspace_id=workspace_id,
        filename=payload.filename,
        mime=_mime_for(payload.filename, payload.mime),
        size_bytes=payload.size_bytes,
        storage_key=key,
        status="PENDING",
    )
    # 先拿签名再落占位行：签名失败（桶不可达/配置错误）时不会留下一条
    # 永远等不到上传的 PENDING 行。
    url = await store.presign_put(key)
    session.add(asset)
    await session.flush()

    return AssetPresignOut(
        asset_id=asset_id,
        upload_url=url,
        # Content-Type 进了签名，浏览器必须原样发回来。headers 里不放
        # Content-Length：它由浏览器按实际字节设置，写死反而会 403。
        headers={"Content-Type": asset.mime},
        expires_in=900,
        storage_key=key,
    )


async def commit(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    asset_id: UUID,
    storage: Storage | None = None,
) -> AssetCommitOut:
    """字节落好之后收尾：核对 → 算摘要 → 去重 → 排解析任务。

    幂等：重复提交一份已经 READY 的资产，返回它本身并标记 ``duplicate``，
    不会再排一次解析。
    """
    store = storage or get_storage()
    asset = await session.get(KnowledgeAsset, asset_id)
    if asset is None or asset.workspace_id != workspace_id:
        raise ApiError(404, "ASSET_NOT_FOUND", "没有这份文件")

    key = asset.storage_key

    if asset.status != "PENDING":
        # 已经提交过（无论解析成功还是失败）。重新上传请先删掉这一份。
        return AssetCommitOut(asset=AssetOut.model_validate(asset), duplicate=True)

    info = await store.stat(asset.storage_key)
    if info is None:
        raise ApiError(
            409,
            "UPLOAD_MISSING",
            "对象存储里没有这个文件，上传可能没完成或已过期",
        )
    if info.size == 0:
        raise ApiError(422, "EMPTY_FILE", "文件是空的")
    if info.size != asset.size_bytes:
        # 声明与实际不一致说明上传过程被截断了。硬性拒绝：放行会让 sha256
        # 覆盖一份不完整的字节，之后每次重传都被「已存在」挡回去。
        raise ApiError(
            422,
            "SIZE_MISMATCH",
            f"声明的 {asset.size_bytes} 字节与实际 {info.size} 字节不一致，请重新上传",
        )

    data = await store.get(asset.storage_key)
    digest = sha256_hex(data)

    existing = (
        await session.execute(
            select(KnowledgeAsset).where(
                KnowledgeAsset.workspace_id == workspace_id,
                KnowledgeAsset.sha256 == digest,
                KnowledgeAsset.id != asset.id,
            )
        )
    ).scalar_one_or_none()

    if existing is not None:
        # 同一个文件又传了一次。丢掉这次上传的占位行与对象，返回既有资产 ——
        # 用户看到的是「已存在，用的是上次解析结果」，而不是两份一样的知识。
        # 先取出 key 再删行：commit 之后实例过期，再读属性会触发一次异步懒加载，
        # 在 async 会话里那就是 MissingGreenlet。
        discarded_id, discarded_key = asset.id, asset.storage_key
        existing_id, existing_status = existing.id, existing.status
        if existing_status == "FAILED":
            existing.status = "PENDING"
            existing.error = None
        await session.delete(asset)
        await session.flush()
        await _discard(store, discarded_key)
        if existing_status in {"FAILED", "PENDING"}:
            # 占位行已经存在但解析任务没跑成（进程中断、失败后重传等）。
            # 再次提交同一份文件时补排，避免永久停在 PENDING/FAILED。
            await _enqueue_parse_task(
                session, workspace_id=workspace_id, asset_id=existing_id
            )
        refreshed = await session.get(KnowledgeAsset, existing_id)
        log.info(
            "knowledge.duplicate_upload",
            workspace_id=str(workspace_id),
            asset_id=str(existing_id),
            discarded=str(discarded_id),
        )
        return AssetCommitOut(
            asset=AssetOut.model_validate(refreshed or existing), duplicate=True
        )

    asset.sha256 = digest
    asset.size_bytes = info.size
    try:
        await session.flush()
    except IntegrityError:
        # 两个请求同时提交同一份文件：上面那次 SELECT 都没看到对方，
        # 唯一索引在写入时才给出答案。这不算错误 —— 用户想要的结果
        # （文件在库里）已经达成了，只是达成它的是另一个请求。
        await session.rollback()
        winner = (
            await session.execute(
                select(KnowledgeAsset).where(
                    KnowledgeAsset.workspace_id == workspace_id,
                    KnowledgeAsset.sha256 == digest,
                )
            )
        ).scalar_one_or_none()
        if winner is None:
            raise
        loser = await session.get(KnowledgeAsset, asset_id)
        if loser is not None:
            await session.delete(loser)
            await session.flush()
        await _discard(store, key)
        return AssetCommitOut(asset=AssetOut.model_validate(winner), duplicate=True)

    await _enqueue_parse_task(session, workspace_id=workspace_id, asset_id=asset.id)

    await session.refresh(asset)
    return AssetCommitOut(asset=AssetOut.model_validate(asset), duplicate=False)


async def _enqueue_parse_task(
    session: AsyncSession, *, workspace_id: UUID, asset_id: UUID
) -> None:
    """排解析任务；如果旧任务已经 FAILED/CANCELLED，用带重试后缀的新键。"""
    dedup_key = await task_service.retry_aware_key(
        session, workspace_id=workspace_id, base=f"knowledge:{asset_id}:parse"
    )
    await task_service.create_task(
        session,
        workspace_id=workspace_id,
        payload=TaskCreate(
            task_type="parse_knowledge",
            priority=_PARSE_PRIORITY,
            input={"asset_id": str(asset_id)},
            # 幂等键钉在资产上：重试、重复提交、人工补跑都只会有一条解析任务。
            dedup_key=dedup_key,
        ),
    )


async def import_url(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    payload: UrlImport,
    storage: Storage | None = None,
) -> AssetOut:
    """把网页抓成资产，走与文件完全相同的解析链路。

    抓回来的原始 HTML 存进对象存储，再排解析任务 —— 而不是就地抽正文直接写库。
    这样「解析失败可以重试」不需要重新请求对方站点，网页与文件也只有一条状态机。
    """
    store = storage or get_storage()
    page = await parser.fetch_html(payload.url)
    digest = sha256_hex(page.html)
    filename = _page_name(page.final_url)

    existing = (
        await session.execute(
            select(KnowledgeAsset).where(
                KnowledgeAsset.workspace_id == workspace_id,
                KnowledgeAsset.sha256 == digest,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        existing_id = existing.id
        if existing.status == "FAILED":
            existing.status = "PENDING"
            existing.error = None
            await session.flush()
            await _enqueue_parse_task(
                session, workspace_id=workspace_id, asset_id=existing_id
            )
        elif existing.status == "PENDING":
            # 上次可能只落了占位行（对象写入或排任务失败）。补排解析任务，
            # 不重新写对象 —— 同一 digest 的对象理论上已就位；若确实缺失，
            # 解析任务会把它标成 FAILED，而不是永久 PENDING。
            await _enqueue_parse_task(
                session, workspace_id=workspace_id, asset_id=existing_id
            )
        refreshed = await session.get(KnowledgeAsset, existing_id)
        return AssetOut.model_validate(refreshed or existing)

    asset_id = await _next_id(session)
    key = asset_key(workspace_id, asset_id, filename)
    # 先写对象再落库：对象写入失败时不会留下带 sha256 的 PENDING 行，
    # 否则后续导入相同 URL 会被去重直接命中这个永远解析不了的占位资产。
    await store.put(key, page.html, content_type="text/html; charset=utf-8")
    asset = KnowledgeAsset(
        id=asset_id,
        workspace_id=workspace_id,
        filename=filename,
        mime="text/html",
        size_bytes=len(page.html),
        sha256=digest,
        storage_key=key,
        status="PENDING",
    )
    session.add(asset)
    try:
        await session.flush()
        # create_task 会提交整个事务（资产行 + 解析任务一起落库）。
        await _enqueue_parse_task(session, workspace_id=workspace_id, asset_id=asset_id)
    except IntegrityError:
        # 两个请求同时导入同一个 URL：唯一索引给出答案，返回先写入的那一份。
        await session.rollback()
        await _discard_storage(store, key)
        winner = (
            await session.execute(
                select(KnowledgeAsset).where(
                    KnowledgeAsset.workspace_id == workspace_id,
                    KnowledgeAsset.sha256 == digest,
                )
            )
        ).scalar_one_or_none()
        if winner is None:
            raise
        return AssetOut.model_validate(winner)
    except BaseException:
        await session.rollback()
        await _discard_storage(store, key)
        raise
    await session.refresh(asset)
    return AssetOut.model_validate(asset)


async def import_text(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    filename: str,
    text: str,
    storage: Storage | None = None,
) -> AssetOut:
    """把一段纯文本（作者作品正文 / 口播稿）存成知识资产，走与文件相同的解析链路。

    与 ``import_url`` 同一套：sha256 去重 → 写对象 → 落 PENDING → 排 ``parse_knowledge``。
    解析完成后知识条目进入知识库，可被检索，也可挂到选题上。
    """
    store = storage or get_storage()
    data = text.encode("utf-8")
    digest = sha256_hex(data)

    existing = (
        await session.execute(
            select(KnowledgeAsset).where(
                KnowledgeAsset.workspace_id == workspace_id,
                KnowledgeAsset.sha256 == digest,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        return AssetOut.model_validate(existing)

    asset_id = await _next_id(session)
    safe_name = (filename or "author-work.md").strip()[:200] or "author-work.md"
    key = asset_key(workspace_id, asset_id, safe_name)
    await store.put(key, data, content_type="text/markdown; charset=utf-8")
    asset = KnowledgeAsset(
        id=asset_id,
        workspace_id=workspace_id,
        filename=safe_name,
        mime="text/markdown",
        size_bytes=len(data),
        sha256=digest,
        storage_key=key,
        status="PENDING",
    )
    session.add(asset)
    try:
        await session.flush()
        await _enqueue_parse_task(session, workspace_id=workspace_id, asset_id=asset_id)
    except IntegrityError:
        await session.rollback()
        await _discard_storage(store, key)
        winner = (
            await session.execute(
                select(KnowledgeAsset).where(
                    KnowledgeAsset.workspace_id == workspace_id,
                    KnowledgeAsset.sha256 == digest,
                )
            )
        ).scalar_one_or_none()
        if winner is None:
            raise
        return AssetOut.model_validate(winner)
    except BaseException:
        await session.rollback()
        await _discard_storage(store, key)
        raise
    await session.refresh(asset)
    return AssetOut.model_validate(asset)


async def cancel_upload(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    asset_id: UUID,
    storage: Storage | None = None,
) -> None:
    """取消一个尚未 commit 的上传占位行，并尽力清掉可能已到达的对象。"""
    asset = await session.get(KnowledgeAsset, asset_id)
    if asset is None or asset.workspace_id != workspace_id:
        raise ApiError(404, "ASSET_NOT_FOUND", "没有这份文件")
    if asset.status != "PENDING":
        raise ApiError(409, "ASSET_NOT_PENDING", "只有等待上传的文件可以取消")
    key = asset.storage_key
    await session.delete(asset)
    await session.flush()
    await _discard(storage or get_storage(), key)


async def purge_stale_pending(
    session: AsyncSession,
    *,
    older_than: timedelta = timedelta(hours=24),
    storage: Storage | None = None,
) -> int:
    """清掉长期停在 PENDING 的上传占位行（预签名 15 分钟过期，24 小时足够宽限）。

    这些行是用户申请了上传位但从未 commit 留下的；它们会占着列表、也可能
    在重复上传相同内容时被 sha256 去重命中（虽然 import_url 已不再留下这种行）。
    删除数据库行后尽力删除对象。
    """
    cutoff = datetime.now(UTC) - older_than
    rows = (
        await session.execute(
            select(KnowledgeAsset.id, KnowledgeAsset.storage_key).where(
                KnowledgeAsset.status == "PENDING",
                KnowledgeAsset.created_at < cutoff,
            )
        )
    ).all()
    if not rows:
        return 0
    ids = [row.id for row in rows]
    await session.execute(delete(KnowledgeAsset).where(KnowledgeAsset.id.in_(ids)))
    await session.flush()
    store = storage or get_storage()
    for row in rows:
        await _discard_storage(store, row.storage_key)
    return len(rows)


def _page_name(url: str) -> str:
    path = PurePosixPath(url.split("?")[0])
    stem = path.name or path.parent.name or "page"
    return stem if "." in stem else f"{stem}.html"


async def _discard(store: Storage, key: str) -> None:
    """尽力删掉多余对象。删不掉只记日志 —— 它已经和任何资产行无关了。"""
    try:
        await store.delete(key)
    except Exception as exc:  # noqa: BLE001 - 清理失败不该影响请求结果
        log.warning("knowledge.discard_failed", key=key, error=str(exc))


async def list_assets(
    session: AsyncSession, *, workspace_id: UUID, limit: int = _DEFAULT_LIMIT
) -> list[AssetOut]:
    rows = (
        await session.execute(
            select(KnowledgeAsset)
            .where(KnowledgeAsset.workspace_id == workspace_id)
            .order_by(KnowledgeAsset.created_at.desc())
            .limit(limit)
        )
    ).scalars()
    return [AssetOut.model_validate(row) for row in rows]


async def delete_asset(
    session: AsyncSession, *, workspace_id: UUID, asset_id: UUID, storage: Storage | None = None
) -> None:
    """删资产。条目与切片靠外键级联，对象存储要单独删。

    顺序是**先删库、再删对象**：反过来一旦删对象成功而删库失败，就留下一份
    「状态 READY、字节没了」的资产，它会让重试永远 404，而用户看到的是成功。
    现在最坏情况是一个孤儿对象（占几十 KB），可被生命周期规则清掉。
    """
    asset = await session.get(KnowledgeAsset, asset_id)
    if asset is None or asset.workspace_id != workspace_id:
        raise ApiError(404, "ASSET_NOT_FOUND", "没有这份文件")

    key = asset.storage_key
    await session.delete(asset)
    await session.flush()
    await _discard_storage(storage or get_storage(), key)


async def _discard_storage(store: Storage, key: str) -> None:
    try:
        await store.delete(key)
    except ObjectNotFound:
        pass
    except Exception as exc:  # noqa: BLE001
        log.warning("knowledge.object_delete_failed", key=key, error=str(exc))


async def list_items(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    kind: ItemKind | None = None,
    library: str | None = None,
    pillar_id: UUID | None = None,
    unarchived: bool = False,
    confirmed: bool | None = None,
    asset_id: UUID | None = None,
    limit: int = _DEFAULT_LIMIT,
) -> list[ItemBrief]:
    stmt = select(KnowledgeItem).where(KnowledgeItem.workspace_id == workspace_id)
    if kind is not None:
        stmt = stmt.where(KnowledgeItem.kind == kind)
    if library is not None:
        stmt = stmt.where(KnowledgeItem.library == library)
    if pillar_id is not None:
        stmt = stmt.where(KnowledgeItem.pillar_id == pillar_id)
    #: 「待归档」是 pillar_id IS NULL，不是某个魔法 uuid。
    if unarchived:
        stmt = stmt.where(KnowledgeItem.pillar_id.is_(None))
    if confirmed is not None:
        stmt = stmt.where(KnowledgeItem.confirmed_by_user.is_(confirmed))
    if asset_id is not None:
        stmt = stmt.where(KnowledgeItem.asset_id == asset_id)

    rows = (
        await session.execute(stmt.order_by(KnowledgeItem.created_at.desc()).limit(limit))
    ).scalars()
    return [_brief(row) for row in rows]


def _brief(row: KnowledgeItem) -> ItemBrief:
    """行 → 列表项。列表和「零调用清单」共用，免得两处字段各漏一个。"""
    return ItemBrief(
        id=row.id,
        asset_id=row.asset_id,
        source_asset_id=row.source_asset_id,
        kind=row.kind,  # type: ignore[arg-type]
        library=row.library,  # type: ignore[arg-type]
        pillar_id=row.pillar_id,
        granularity=row.granularity,  # type: ignore[arg-type]
        origin=row.origin,  # type: ignore[arg-type]
        title=row.title,
        excerpt=_excerpt(row.body),
        char_count=len(row.body),
        confirmed_by_user=row.confirmed_by_user,
        visibility=row.visibility,  # type: ignore[arg-type]
        created_at=row.created_at,
    )


def _excerpt(body: str, limit: int = 160) -> str:
    """列表预览。按字符切而不是按字节：中文一个字三字节，按字节切会切出半个字。"""
    flat = " ".join(body.split())
    return flat if len(flat) <= limit else f"{flat[:limit]}…"


async def get_item(session: AsyncSession, *, workspace_id: UUID, item_id: UUID) -> ItemOut:
    item = await session.get(KnowledgeItem, item_id)
    if item is None or item.workspace_id != workspace_id:
        raise ApiError(404, "ITEM_NOT_FOUND", "没有这条知识")
    return ItemOut.model_validate(item)


async def update_item(
    session: AsyncSession, *, workspace_id: UUID, item_id: UUID, payload: ItemUpdate
) -> ItemOut:
    """人工校对。``confirmed=True`` 是唯一能把条目升成事实的路径。"""
    item = await session.get(KnowledgeItem, item_id)
    if item is None or item.workspace_id != workspace_id:
        raise ApiError(404, "ITEM_NOT_FOUND", "没有这条知识")

    changes = payload.model_dump(exclude_unset=True, exclude={"confirmed"})
    for field, value in changes.items():
        if value is None and field != "title":
            # kind/body/visibility 传 null 没有语义：它们都是 NOT NULL，
            # 静默忽略会让调用方以为改成功了。
            continue
        setattr(item, field, value)

    if payload.confirmed is not None:
        if not payload.confirmed:
            raise ApiError(
                422,
                "CONFIRM_IRREVERSIBLE",
                "确认不可撤回；如果这条是错的，请删掉它，而不是取消确认",
            )
        item.confirmed_by_user = True

    await session.flush()
    await session.refresh(item)
    return ItemOut.model_validate(item)


async def usage_summary(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    stale_days: int = usage.DEFAULT_STALE_DAYS,
    limit: int = 50,
    offset: int = 0,
) -> UsageSummary:
    """知识库调用报表。

    先把 ``knowledge_usage_daily`` 折叠成「每条原子一行」，再和原子 join。
    不折叠的话，一条原子有 RETRIEVED + INJECTED + CITED 三行，``count(*)``
    会把它数成三条，而库里根本没有三条。
    """
    folded = (
        select(
            KnowledgeUsageDaily.item_id.label("item_id"),
            func.bool_or(KnowledgeUsageDaily.stage.in_(("INJECTED", "CITED"))).label("used"),
            func.coalesce(
                func.sum(KnowledgeUsageDaily.hits).filter(
                    KnowledgeUsageDaily.stage == "RETRIEVED"
                ),
                0,
            ).label("retrieved"),
        )
        .where(KnowledgeUsageDaily.workspace_id == workspace_id)
        .group_by(KnowledgeUsageDaily.item_id)
        .subquery()
    )
    used = func.coalesce(folded.c.used, False)
    retrieved = func.coalesce(folded.c.retrieved, 0)
    join_folded = folded.c.item_id == KnowledgeItem.id

    library_rows = (
        await session.execute(
            select(
                KnowledgeItem.library,
                func.count().label("items"),
                func.count().filter(KnowledgeItem.pillar_id.is_not(None)).label("archived"),
                func.count().filter(used).label("used"),
                func.coalesce(func.sum(retrieved), 0).label("retrieved"),
            )
            .outerjoin(folded, join_folded)
            .where(KnowledgeItem.workspace_id == workspace_id)
            .group_by(KnowledgeItem.library)
            .order_by(KnowledgeItem.library)
        )
    ).all()

    cutoff = datetime.now(UTC) - timedelta(days=stale_days)
    #: 「本可以被用」的集合：已归栏目 + 入库满期。这两个条件写在两处会漂移，
    #: 所以合并成一个元组，分子、分母、清单都从这里取。
    eligible_where = (
        KnowledgeItem.workspace_id == workspace_id,
        KnowledgeItem.pillar_id.is_not(None),
        KnowledgeItem.created_at < cutoff,
    )
    eligible_row = (
        await session.execute(
            select(
                func.count().label("eligible"),
                func.count().filter(used).label("used"),
            )
            .select_from(KnowledgeItem)
            .outerjoin(folded, join_folded)
            .where(*eligible_where)
        )
    ).one()

    #: 已归档里最老的那条入库多久。用来把「可评估 0」翻译成「还差 N 天」——
    #: 这两个数字对同一个空分母给出完全不同的结论。
    oldest_archived = await session.scalar(
        select(func.min(KnowledgeItem.created_at)).where(
            KnowledgeItem.workspace_id == workspace_id,
            KnowledgeItem.pillar_id.is_not(None),
        )
    )
    archived_total = sum(int(row.archived) for row in library_rows)
    oldest_archived_days = (
        (datetime.now(UTC) - oldest_archived).days if oldest_archived is not None else None
    )

    unused_where = (*eligible_where, ~used)
    unused_total = (
        await session.scalar(
            select(func.count())
            .select_from(KnowledgeItem)
            .outerjoin(folded, join_folded)
            .where(*unused_where)
        )
        or 0
    )
    unused_rows = (
        await session.execute(
            select(KnowledgeItem)
            .outerjoin(folded, join_folded)
            .where(*unused_where)
            .order_by(KnowledgeItem.created_at.asc())
            .limit(limit)
            .offset(offset)
        )
    ).scalars()

    pillar_rows = (
        await session.execute(
            select(
                IpContentPillar.id,
                IpContentPillar.name,
                func.count(KnowledgeItem.id).label("items"),
                func.count(KnowledgeItem.id).filter(used).label("used"),
            )
            .select_from(IpContentPillar)
            .join(KnowledgeItem, KnowledgeItem.pillar_id == IpContentPillar.id)
            .outerjoin(folded, join_folded)
            .where(IpContentPillar.workspace_id == workspace_id)
            .group_by(IpContentPillar.id, IpContentPillar.name)
            .order_by(func.count(KnowledgeItem.id).desc(), IpContentPillar.name)
        )
    ).all()

    pillar_options = (
        await session.execute(
            select(IpContentPillar.id, IpContentPillar.name, IpContentPillar.weight)
            .where(
                IpContentPillar.workspace_id == workspace_id,
                IpContentPillar.status == PillarStatus.ACTIVE,
            )
            .order_by(IpContentPillar.weight.desc(), IpContentPillar.name)
        )
    ).all()

    profile_id = await session.scalar(
        select(IpProfile.id).where(IpProfile.workspace_id == workspace_id)
    )

    eligible = int(eligible_row.eligible or 0)
    used_eligible = int(eligible_row.used or 0)
    return UsageSummary(
        stale_days=stale_days,
        total_items=sum(int(row.items) for row in library_rows),
        archived=archived_total,
        #: 已归档但未满期。不可能为负：eligible 是 archived 的子集，同一条
        #: 时间条件只是方向相反，用 max() 兜住时钟漂移或时区误差。
        maturing=max(archived_total - eligible, 0),
        oldest_archived_days=oldest_archived_days,
        eligible=eligible,
        used_eligible=used_eligible,
        usage_rate=usage.usage_rate(used_eligible, eligible),
        profile_id=profile_id,
        by_library=[
            LibraryUsage(
                library=row.library,  # type: ignore[arg-type]
                items=int(row.items),
                archived=int(row.archived),
                used=int(row.used),
                retrieved=int(row.retrieved),
            )
            for row in library_rows
        ],
        by_pillar=[
            PillarUsage(
                pillar_id=row.id,
                name=row.name,
                items=int(row.items),
                used=int(row.used),
            )
            for row in pillar_rows
        ],
        unused=[_brief(row) for row in unused_rows],
        unused_total=int(unused_total),
        pillars=[
            PillarOption(id=row.id, name=row.name, weight=float(row.weight))
            for row in pillar_options
        ],
    )


async def bulk_archive(
    session: AsyncSession, *, workspace_id: UUID, payload: BulkArchive
) -> BulkArchiveOut:
    """一次把多条原子归到同一栏目（或换分区）。

    只改 ``library`` / ``pillar_id``，不碰正文：批量改正文是另一种危险的
    操作，需要单独的确认流程，不该混在「归类」里。
    """
    ids = list(dict.fromkeys(payload.item_ids))
    if payload.pillar_id is not None:
        pillar = await session.get(IpContentPillar, payload.pillar_id)
        # 先查一次再更新，是为了给出「没有这个栏目」而不是「违反外键约束」。
        # 后者在前端只会显示成一串英文约束名。
        if pillar is None or pillar.workspace_id != workspace_id:
            raise ApiError(404, "PILLAR_NOT_FOUND", "没有这个栏目")

    values: dict[str, object] = {"updated_at": func.now()}
    if payload.library is not None:
        values["library"] = payload.library
    if payload.pillar_id is not None:
        values["pillar_id"] = payload.pillar_id

    result = await session.execute(
        update(KnowledgeItem)
        .where(KnowledgeItem.workspace_id == workspace_id, KnowledgeItem.id.in_(ids))
        .values(**values)
        .returning(KnowledgeItem.id)
    )
    await session.flush()
    #: 用 RETURNING 数命中行，而不是 ``rowcount``：``rowcount`` 在 ORM 的
    #: ``Result`` 上类型不保证存在，也依赖驱动的实现细节。
    updated = len(result.all())
    log.info(
        "knowledge.bulk_archive",
        workspace_id=str(workspace_id),
        requested=len(ids),
        updated=updated,
    )
    return BulkArchiveOut(updated=updated, missing=len(ids) - updated)


async def list_templates(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    kind: str | None = None,
    status: str | None = None,
    limit: int = 50,
) -> list[KnowledgeTemplateOut]:
    stmt = select(KnowledgeTemplate).where(KnowledgeTemplate.workspace_id == workspace_id)
    if kind is not None:
        stmt = stmt.where(KnowledgeTemplate.template_kind == kind)
    if status is not None:
        stmt = stmt.where(KnowledgeTemplate.status == status)
    rows = (
        await session.execute(
            stmt.order_by(
                KnowledgeTemplate.use_count.desc(), KnowledgeTemplate.created_at.desc()
            ).limit(limit)
        )
    ).scalars()
    return [KnowledgeTemplateOut.model_validate(row) for row in rows]


async def create_template(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    payload: KnowledgeTemplateCreate,
    user_id: UUID,
) -> KnowledgeTemplateOut:
    row = KnowledgeTemplate(
        workspace_id=workspace_id,
        name=payload.name.strip(),
        template_kind=payload.template_kind,
        skeleton=payload.skeleton,
        variables=payload.variables,
        example_content_id=payload.example_content_id,
        created_by=user_id,
    )
    session.add(row)
    try:
        await session.flush()
    except IntegrityError as exc:
        await session.rollback()
        raise ApiError(409, "TEMPLATE_NAME_TAKEN", "同名模板已存在") from exc
    await session.refresh(row)
    return KnowledgeTemplateOut.model_validate(row)


async def update_template(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    template_id: UUID,
    payload: KnowledgeTemplateUpdate,
) -> KnowledgeTemplateOut:
    row = await session.get(KnowledgeTemplate, template_id)
    if row is None or row.workspace_id != workspace_id:
        raise ApiError(404, "TEMPLATE_NOT_FOUND", "没有这个模板")

    changes = payload.model_dump(exclude_unset=True)
    for field, value in changes.items():
        # example_content_id 允许显式传 null（取消关联）；其他字段为 null 时跳过。
        if value is None and field != "example_content_id":
            continue
        setattr(row, field, value)
    await session.flush()
    await session.refresh(row)
    return KnowledgeTemplateOut.model_validate(row)


async def delete_template(
    session: AsyncSession, *, workspace_id: UUID, template_id: UUID
) -> None:
    row = await session.get(KnowledgeTemplate, template_id)
    if row is None or row.workspace_id != workspace_id:
        raise ApiError(404, "TEMPLATE_NOT_FOUND", "没有这个模板")
    await session.delete(row)
    await session.flush()


async def use_template(
    session: AsyncSession, *, workspace_id: UUID, template_id: UUID
) -> KnowledgeTemplateOut:
    row = await session.get(KnowledgeTemplate, template_id)
    if row is None or row.workspace_id != workspace_id:
        raise ApiError(404, "TEMPLATE_NOT_FOUND", "没有这个模板")
    row.use_count += 1
    await session.flush()
    await session.refresh(row)
    return KnowledgeTemplateOut.model_validate(row)


__all__ = [
    "asset_key",
    "commit",
    "create_template",
    "delete_asset",
    "delete_template",
    "get_item",
    "import_url",
    "list_assets",
    "list_items",
    "list_templates",
    "presign",
    "update_item",
    "update_template",
    "use_template",
]
