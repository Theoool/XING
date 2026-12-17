"""事件语义向量：external_events.embedding（1024 维）。

为什么要单独存一份向量：线索相关性原本只靠词表命中（brief 题材词 / 画像 / 战略 /
资产）。同义改写、跨语言、换个说法讲同一件事时词表全落空，而向量能把
「老人被要求退回养老金」和「退休金追缴风波」拉到一起。这里只负责写入与
工作区兴趣向量，打分融合在 ``lead_relevance.score_lead`` 的 ``semantic`` 入参。

写入策略：
* **失败不阻断入库。** 向量是可选的增强信号；模型连接没配、供应商抖动、维度不符
  都只记日志并留 NULL，读路径遇到 NULL 视为「无语义信号」，不降级成 0 分。
* **与检索查询共用工作区连接解析**（``model_resolver.embedding_for``），
  不和平台默认客户端各用一套模型。写入侧不做 ``llm_calls`` 记账 —— 与
  ``retrieval.embed_query`` 同一理由：单条向量化成本远低于一条 run 记录的成本，
  且 ``runtime.embed_texts`` 需要真实 AgentRun。
* **输入固定为标题 + 摘要截断 500 字**，不掺正文：Lazy fetch 才抓到正文的条目
  重新向量化会让同一事件的向量口径漂移；标题与摘要才是所有来源都有的公共面。
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Iterable, Sequence
from uuid import UUID

import structlog
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from xing.agents.model_resolver import ResolvedEmbedding, embedding_for
from xing.cache import json_cache
from xing.core.config import settings
from xing.models.event import ExternalEvent

log = structlog.get_logger(__name__)

#: 输入截断长度（字符）。超过后语义增量很小，反而把长摘要里的噪声带进来。
_MAX_CHARS = 500

#: 余弦相似度 → 0~1 的线性校准区间。低于 floor 视为「没有语义关系」，
#: 高于 ceil 视为「高度相关」。这是文本向量常见的经验区间（无关 0.2~0.35，
#: 同题材 0.55+），不是精确阈值；有评测样本后用 ``calibrate_recommendation`` 校准。
_COSINE_FLOOR = 0.20
_COSINE_CEIL = 0.75

#: 兴趣向量进程内缓存上限。键包含模型与维度，切换 embedding 连接不会误用旧向量。
_VECTOR_CACHE_MAX = 64
_vector_cache: dict[tuple[UUID, str, str, int], list[float]] = {}


def embedding_text(title: str | None, summary: str | None) -> str:
    """事件向量化的输入文本：标题 + 摘要，去多余空白并截断。"""
    parts = [part.strip() for part in (title, summary) if part and part.strip()]
    return " ".join(parts)[:_MAX_CHARS]


def cosine(left: Sequence[float], right: Sequence[float]) -> float:
    """余弦相似度；长度不一致或零向量返回 0.0。"""
    if not left or not right or len(left) != len(right):
        return 0.0
    dot = sum(a * b for a, b in zip(left, right, strict=True))
    norm_left = math.sqrt(sum(a * a for a in left))
    norm_right = math.sqrt(sum(b * b for b in right))
    if norm_left <= 0 or norm_right <= 0:
        return 0.0
    return dot / (norm_left * norm_right)


def semantic_score(cos: float) -> float:
    """把余弦相似度映射到 0~1；区间外截断，中性不假设高于 0。"""
    if cos <= _COSINE_FLOOR:
        return 0.0
    if cos >= _COSINE_CEIL:
        return 1.0
    return round((cos - _COSINE_FLOOR) / (_COSINE_CEIL - _COSINE_FLOOR), 4)


def _cache_key(
    workspace_id: UUID, text: str, *, model: str, dimensions: int
) -> tuple[UUID, str, str, int]:
    return workspace_id, hashlib.sha1(text.encode("utf-8")).hexdigest(), model, dimensions


def _redis_key(
    workspace_id: UUID, text: str, *, model: str, dimensions: int
) -> str:
    text_digest = hashlib.sha1(text.encode("utf-8")).hexdigest()
    model_hash = hashlib.sha1(model.encode("utf-8")).hexdigest()
    return f"xing:embedding:vector:{workspace_id}:{model_hash}:{dimensions}:{text_digest}"


def _remember(key: tuple[UUID, str, str, int], vector: list[float]) -> None:
    if len(_vector_cache) >= _VECTOR_CACHE_MAX:
        _vector_cache.clear()
    _vector_cache[key] = vector


def _valid_vector(value: object, dimensions: int) -> list[float] | None:
    if not isinstance(value, list) or len(value) != dimensions:
        return None
    if not all(isinstance(item, (int, float)) for item in value):
        return None
    return [float(item) for item in value]


async def _embed_resolved(resolved: ResolvedEmbedding, texts: list[str]) -> list[list[float]]:
    vectors: list[list[float]] = []
    batch = max(1, settings.embedding_batch)
    for start in range(0, len(texts), batch):
        chunk = texts[start : start + batch]
        response = await resolved.provider.embed(
            model=resolved.model, texts=chunk, dimensions=resolved.dimensions
        )
        if len(response.vectors) != len(chunk):
            log.warning(
                "event_embedding.count_mismatch",
                expected=len(chunk),
                got=len(response.vectors),
            )
            raise ValueError("embedding count mismatch")
        for vector in response.vectors:
            if len(vector) != resolved.dimensions:
                log.warning(
                    "event_embedding.dimension_mismatch",
                    expected=resolved.dimensions,
                    got=len(vector),
                )
                raise ValueError("embedding dimension mismatch")
        vectors.extend(response.vectors)
    return vectors


async def _embed(
    session: AsyncSession, *, workspace_id: UUID, texts: list[str]
) -> list[list[float]] | None:
    """按工作区连接批量向量化；任何异常返回 None（由调用方决定跳过/留空）。"""
    if not texts:
        return []
    try:
        resolved = await embedding_for(session, workspace_id=workspace_id)
        return await _embed_resolved(resolved, texts)
    except Exception as exc:  # noqa: BLE001 - 向量只是增强信号，不阻断入库/读取
        log.warning("event_embedding.failed", error=str(exc), workspace_id=str(workspace_id))
        return None


async def embed_rows(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    rows: Iterable[tuple[UUID, str | None, str | None]],
) -> int:
    """给尚无向量的事件补写 embedding；返回成功写入的条数。

    ``rows`` 是 ``(event_id, title, summary)``。只处理库里 ``embedding IS NULL``
    的行，已写入的不重复花钱。任何失败都只记日志并返回 0。
    """
    pending: list[tuple[UUID, str]] = []
    for event_id, title, summary in rows:
        text = embedding_text(title, summary)
        if text:
            pending.append((event_id, text))
    if not pending:
        return 0
    vectors = await _embed(
        session, workspace_id=workspace_id, texts=[text for _, text in pending]
    )
    if not vectors or len(vectors) != len(pending):
        return 0
    written = 0
    for (event_id, _text), vector in zip(pending, vectors, strict=True):
        result = await session.execute(
            update(ExternalEvent)
            .where(
                ExternalEvent.id == event_id,
                ExternalEvent.workspace_id == workspace_id,
                ExternalEvent.embedding.is_(None),
            )
            .values(embedding=vector)
        )
        written += int(getattr(result, "rowcount", 0) or 0)
    return written


async def embed_events(
    session: AsyncSession, *, workspace_id: UUID, events: Iterable[ExternalEvent]
) -> int:
    """``embed_rows`` 的 ORM 版本：已经带向量的对象直接跳过，不查库。"""
    return await embed_rows(
        session,
        workspace_id=workspace_id,
        rows=[
            (event.id, event.title, event.summary)
            for event in events
            if getattr(event, "embedding", None) is None
        ],
    )


async def query_vector(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    text: str,
    allow_remote: bool = True,
) -> list[float] | None:
    """工作区兴趣文本向量：进程内 L1 + Redis L2，避免跨请求重复付费。"""
    try:
        resolved = await embedding_for(session, workspace_id=workspace_id)
    except Exception as exc:  # noqa: BLE001
        log.warning("event_embedding.failed", error=str(exc), workspace_id=str(workspace_id))
        return None

    memory_key = _cache_key(
        workspace_id, text, model=resolved.model, dimensions=resolved.dimensions
    )
    cached = _vector_cache.get(memory_key)
    if cached is not None:
        return cached

    redis_key = _redis_key(
        workspace_id, text, model=resolved.model, dimensions=resolved.dimensions
    )
    persisted = _valid_vector(await json_cache.get_json(redis_key), resolved.dimensions)
    if persisted is not None:
        _remember(memory_key, persisted)
        return persisted
    if not allow_remote:
        return None

    try:
        vectors = await _embed_resolved(resolved, [text])
    except Exception as exc:  # noqa: BLE001
        log.warning("event_embedding.failed", error=str(exc), workspace_id=str(workspace_id))
        return None
    vector = vectors[0]
    _remember(memory_key, vector)
    await json_cache.set_json(
        redis_key, vector, ttl_seconds=settings.embedding_vector_cache_ttl_seconds
    )
    return vector


def clear_cache() -> None:
    _vector_cache.clear()


__all__ = [
    "clear_cache",
    "cosine",
    "embed_events",
    "embed_rows",
    "embedding_text",
    "query_vector",
    "semantic_score",
]
