"""知识库的两个 worker handler：读文件、写向量。

``parse_knowledge``  对象存储里的字节 → 一条 ``knowledge_items``。
``embed_knowledge``  条目正文 → 切块 + 向量 → ``knowledge_chunks``。

为什么是两个任务而不是一个大任务：

- **失败模式不一样。** 解析失败通常是终态（扫描件、加密 PDF），重试没有意义；
  向量化失败多半是供应商抖动，重试就好了。合成一个任务，一个 429 会让整份
  文件重新解析一遍。
- **可观察。** 用户能看到「读完了、正在建索引」，而不是一个十分钟不动的 PARSING。
- **各付各的。** 解析不花钱，向量化花钱；拆开之后成本明细里能分开看。

状态机因此是 ``PENDING → PARSING → READY``，其中 PARSING 覆盖「解析 + 索引」
两段：``parse_knowledge`` 成功**不**置 READY（只回填 ``char_count``），
READY 由 ``embed_knowledge`` 置。这不是偷懒少一个状态，而是让 READY 的含义
变成「可以被检索到」—— 一份只读出文本、没有切片的文档，在检索里等于不存在，
把它标成 READY 会让「为什么我的资料查不到」变成一个查不出原因的问题。

四个共同约束：

1. **先标状态再干活。** 一次 50MB 的 PDF 要几秒到几十秒，期间前端一直在轮询。
2. **CPU 活放到线程里。** ``parse_document`` 与切分都是纯 CPU 的；worker 有
   N 条消费泳道，直接 await 会把其余几条一起冻住。
3. **失败先把原因写进资产行，再抛。** ``tasks.error`` 给运维，资产的 ``error``
   给用户（「这份 PDF 是扫描件」）。两者都要有，且不互相替代。
   但**只有不可重试的失败才写**：一次 503 就把资产标成 FAILED，会在重试成功的
   那一刻自己打自己一巴掌。
4. **写入前先删掉该资产下的旧产物。** 手工重跑、租约回收后的重试都会走到这里，
   不先清就是「每重试一次多一条重复知识」。
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from decimal import Decimal
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import delete, select

from xing.core.errors import NonRetryableError
from xing.db.worker import WorkerSession
from xing.knowledge.chunker import Chunk, TooManyChunks, split_text
from xing.knowledge.embedding import embed_chunks
from xing.knowledge.parser import ParseFailed, parse_document
from xing.knowledge.tokenize import tsv_source
from xing.llm import task_runtime as runtime
from xing.models.knowledge import KnowledgeAsset, KnowledgeChunk, KnowledgeItem
from xing.schemas.task import TaskCreate
from xing.services.task_service import create_task
from xing.storage import ObjectNotFound, get_storage
from xing.worker import failures
from xing.worker.context import TaskContext
from xing.worker.handlers import handler

log = structlog.get_logger(__name__)

#: 用户在前端盯着进度条，所以这两个任务都插队到内容流水线之前。
#: 口径与 ``services.knowledge_service._PARSE_PRIORITY`` 一致（那边是排产入口）。
_PRIORITY = 10

#: 索引一次资产的成本上限。20 万字的文档约切 400 块 ≈ 40 次调用 ≈ 几分钱，
#: 留两个数量级的余量；上限的作用是「配置错了不会烧穿一个 workspace 的账」。
_INDEX_MAX_COST = Decimal("1.0")

AGENT_NAME = "knowledge_indexer"

EMBED = "embed_knowledge"
#: 超过这个字符数才值得抽原子；短文档整篇一条 DOCUMENT 就够了。
ATOM_EXTRACT_THRESHOLD = 4000


@dataclass(frozen=True, slots=True)
class _Planned:
    """一块待写入的切片：正文、所属条目、以及它的分词结果。

    分词结果和 chunk 一起算、一起带下来，是为了让「切块」和「切词」都发生在
    同一个线程里 —— 它们是同一类活（纯 CPU、可能几百毫秒），分两次进线程只会
    多一次上下文切换，还多一个「切词失败了块已经切好了」的中间态。
    """

    item_id: UUID
    chunk: Chunk
    tokens: str


@handler("parse_knowledge")
async def parse_knowledge(task: TaskContext) -> dict[str, Any]:
    raw_id = task.input.get("asset_id")
    if not raw_id:
        raise NonRetryableError("任务缺少 asset_id", code="INVALID_INPUT")
    asset_id = UUID(str(raw_id))

    async with WorkerSession() as session:
        asset = await session.get(KnowledgeAsset, asset_id)
        if asset is None:
            # 资产被删了，任务还在队列里。这不是错误，是竞态的自然结果。
            raise NonRetryableError("对应的文件已被删除", code="ASSET_MISSING")
        workspace_id = asset.workspace_id
        storage_key = asset.storage_key
        filename = asset.filename
        mime = asset.mime
        asset.status = "PARSING"
        asset.error = None
        await session.commit()

    try:
        data = await get_storage().get(storage_key)
        # 线程里跑：见模块注释第 2 条。
        document = await asyncio.to_thread(parse_document, data, filename=filename, mime=mime)
    except ObjectNotFound as exc:
        await _mark_failed(asset_id, "对象存储里找不到这个文件，请重新上传")
        raise NonRetryableError("对象不存在", code="UPLOAD_MISSING") from exc
    except ParseFailed as exc:
        await _mark_failed(asset_id, str(exc))
        raise NonRetryableError(str(exc), code="PARSE_FAILED") from exc

    async with WorkerSession() as session:
        await session.execute(delete(KnowledgeItem).where(KnowledgeItem.asset_id == asset_id))
        session.add(
            KnowledgeItem(
                workspace_id=workspace_id,
                asset_id=asset_id,
                kind="KNOWLEDGE",
                # 一条 item 装着整份文档，不是一条原子。不标出来，按「原子」
                # 统计调用率时这一行会被当成一条素材，分母和分子一起失真。
                granularity="DOCUMENT",
                # 导进来的东西还没人说过「拿它干什么」：先进 INBOX，
                # 由人（或后续抽取）归到素材库 / 观点库。默认 MATERIAL 会让
                # 「待归档」永远为空，分区也就永远没人做。
                library="INBOX",
                title=document.title,
                body=document.text,
                # 这一条是原文，不是模型推断：把握是满的，但「是不是事实」仍然
                # 要人来认（confirmed_by_user 保持 false）。
                confidence=Decimal("1.0"),
            )
        )
        asset = await session.get(KnowledgeAsset, asset_id)
        if asset is None:
            raise NonRetryableError("对应的文件已被删除", code="ASSET_MISSING")
        # 只回填字数，**不置 READY**：文本读出来只是「能读」，
        # 切片写完才是「能检索」。见模块注释里的状态机说明。
        asset.char_count = len(document.text)
        asset.error = None
        await session.commit()

    # 长文档再排一个抽原子任务。短文档整篇一条 DOCUMENT 就够，调模型只会
    # 把一句原话拆成更碎的句子；阈值与 doc §6.2 一致。
    atoms_queued = len(document.text) > ATOM_EXTRACT_THRESHOLD
    if atoms_queued:
        # 索引必须等原子写完：先索引一遍 DOCUMENT、再抽原子、再重索引，
        # 会把同一份文档向量化两次，也把账记成两倍。
        extract_task_id = await _enqueue_extract_atoms(workspace_id, asset_id)
        await _enqueue_embed(workspace_id, asset_id, depends_on=[extract_task_id])
    else:
        # 排索引任务。放在提交之后、返回之前：任务没被标成 SUCCEEDED 之前崩溃，
        # 租约回收会让这个 handler 重跑一遍（先删后写，幂等）。
        await _enqueue_embed(workspace_id, asset_id)

    log.info(
        "knowledge.parsed",
        asset_id=str(asset_id),
        kind=document.kind,
        chars=len(document.text),
    )
    return {
        "asset_id": str(asset_id),
        "char_count": len(document.text),
        "format": document.kind,
        "atoms_queued": atoms_queued,
    }


@handler(EMBED)
async def embed_knowledge(task: TaskContext) -> dict[str, Any]:
    """条目正文 → 切片 → 向量 → ``knowledge_chunks``，最后置 READY。"""
    raw_id = task.input.get("asset_id")
    if not raw_id:
        raise NonRetryableError("任务缺少 asset_id", code="INVALID_INPUT")
    asset_id = UUID(str(raw_id))

    async with WorkerSession() as session:
        asset = await session.get(KnowledgeAsset, asset_id)
        if asset is None:
            raise NonRetryableError("对应的文件已被删除", code="ASSET_MISSING")
        workspace_id = asset.workspace_id
        if asset.status == "FAILED":
            # 解析已经失败，索引没有输入。任务可能是在依赖推进之前就排上的。
            raise NonRetryableError("解析失败，没有可索引的内容", code="PARSE_FAILED")
        # 先取出值再离开 session：ORM 实例在会话关闭后读属性会触发异步懒加载
        # （MissingGreenlet），这一层只该拿到纯数据。
        rows = (
            await session.execute(
                select(KnowledgeItem.id, KnowledgeItem.body)
                .where(KnowledgeItem.asset_id == asset_id)
                .order_by(KnowledgeItem.created_at, KnowledgeItem.id)
            )
        ).all()

    if not rows:
        await _mark_failed(asset_id, "解析结果为空，没有可索引的内容")
        raise NonRetryableError("没有可索引的条目", code="NO_CONTENT")

    try:
        plan = await asyncio.to_thread(_plan, [(item_id, body) for item_id, body in rows])
    except TooManyChunks as exc:
        await _mark_failed(asset_id, str(exc))
        raise NonRetryableError(str(exc), code="TOO_MANY_CHUNKS") from exc

    run_id = await runtime.start_run(
        runtime.RunSpec(
            workspace_id=workspace_id,
            agent_name=AGENT_NAME,
            goal=f"向量化知识资产 {asset_id}（{len(plan)} 块）",
            task_id=task.id,
            attempt=task.attempt,
            # 一步：向量化没有「决策循环」，只有一个批次接一个批次。
            max_steps=1,
            max_cost=_max_cost(task),
        )
    )

    try:
        vectors = await embed_chunks(run_id, [planned.chunk for planned in plan])
        chunk_count = await _write_chunks(workspace_id, asset_id, plan, vectors)
        await runtime.finish_run(run_id, output={"chunks": chunk_count, "asset_id": str(asset_id)})
    except BaseException as exc:
        if failures.classify(exc).permanent:
            await _mark_failed(asset_id, _reason(exc))
        await runtime.close_run_safely(run_id, exc)
        raise

    log.info(
        "knowledge.indexed",
        asset_id=str(asset_id),
        chunks=chunk_count,
        run_id=str(run_id),
    )
    return {"asset_id": str(asset_id), "chunks": chunk_count, "items": len(rows)}


def _plan(items: list[tuple[UUID, str]]) -> list[_Planned]:
    """切块 + 分词。纯 CPU，由调用方放进线程里跑。

    返回平铺列表：一条资产将来可能读出多条知识（经历、观点、案例各有各的
    item），``seq`` 在 item 内从 0 起，与 ``UNIQUE(item_id, seq)`` 对齐。

    分词放在这里而不是写库时：jieba 对 10 万字要几百毫秒，在事件循环里跑会
    把其余几条消费泳道一起冻住（见模块注释第 2 条）。
    """
    plan: list[_Planned] = []
    for item_id, body in items:
        plan.extend(
            _Planned(item_id=item_id, chunk=chunk, tokens=tsv_source(chunk.content))
            for chunk in split_text(body)
        )
    return plan


async def _write_chunks(
    workspace_id: UUID,
    asset_id: UUID,
    plan: list[_Planned],
    vectors: list[list[float]],
) -> int:
    """一个事务写完全部切片，并把资产置 READY。

    为什么不是逐批写：写进去一半的文档在检索里看起来「有这份资料」，
    而实际上后半段永远查不到 —— 那是最难被发现的一类错误。宁可整份重来。

    先删后插：重跑（人工、租约回收）都会走到这里，不先删就会撞
    ``UNIQUE(item_id, seq)``。
    """
    async with WorkerSession() as session:
        await session.execute(delete(KnowledgeChunk).where(KnowledgeChunk.asset_id == asset_id))
        session.add_all(
            [
                KnowledgeChunk(
                    workspace_id=workspace_id,
                    item_id=planned.item_id,
                    asset_id=asset_id,
                    seq=planned.chunk.seq,
                    content=planned.chunk.content,
                    # 分词结果与正文同一个 INSERT 进去：两者分开写就会出现
                    # 「正文更新了、词还是旧的」这种只有检索知道的不一致。
                    content_tokens=planned.tokens,
                    token_count=planned.chunk.token_count,
                    embedding=vector,
                )
                for planned, vector in zip(plan, vectors, strict=True)
            ]
        )
        asset = await session.get(KnowledgeAsset, asset_id)
        if asset is None:
            raise NonRetryableError("对应的文件已被删除", code="ASSET_MISSING")
        asset.status = "READY"
        asset.error = None
        await session.commit()
    return len(plan)


async def _enqueue_extract_atoms(workspace_id: UUID, asset_id: UUID) -> UUID:
    """长文档抽原子的排产。dedup_key 钉在资产上，重试/重复提交只有一条。"""
    async with WorkerSession() as session:
        task = await create_task(
            session,
            workspace_id=workspace_id,
            payload=TaskCreate(
                task_type="extract_atoms",
                priority=_PRIORITY,
                input={"asset_id": str(asset_id)},
                dedup_key=f"knowledge:{asset_id}:atoms",
            ),
        )
    return task.id


async def _enqueue_embed(
    workspace_id: UUID, asset_id: UUID, *, depends_on: list[UUID] | None = None
) -> None:
    """排索引任务。``dedup_key`` 钉在资产上：重跑、重复提交、人工补跑都只有一条。"""
    async with WorkerSession() as session:
        await create_task(
            session,
            workspace_id=workspace_id,
            payload=TaskCreate(
                task_type=EMBED,
                priority=_PRIORITY,
                input={"asset_id": str(asset_id)},
                dedup_key=f"knowledge:{asset_id}:embed",
                depends_on=depends_on or [],
            ),
        )


def _max_cost(task: TaskContext) -> Decimal:
    raw = task.input.get("max_cost")
    return Decimal(str(raw)) if raw is not None else _INDEX_MAX_COST


def _reason(exc: BaseException) -> str:
    return str(getattr(exc, "message", "") or exc)[:1000]


async def _mark_failed(asset_id: UUID, reason: str) -> None:
    """把可读的失败原因留在资产上。

    单独一个事务：调用方随后会抛异常，那个异常会让当前事务回滚 ——
    如果状态写在同一事务里，"为什么失败"会跟着一起回滚掉，用户永远看到 PARSING。
    """
    async with WorkerSession() as session:
        asset = await session.get(KnowledgeAsset, asset_id)
        if asset is None:
            return
        asset.status = "FAILED"
        asset.error = reason[:1000]
        await session.commit()


__all__ = ["AGENT_NAME", "EMBED", "embed_knowledge", "parse_knowledge"]
