"""线索列表缓存：缓存完整 API 载荷，并在判定变更时按代次失效。

发现页的读取链路包含候选读取、标题归并、相关性/语义打分以及可能的首次
判定。重复刷新不应再跑一遍；缓存键包含所有影响输出的查询参数，代次由
线索写操作主动递增，采集侧的新数据则由短 TTL 兜底。
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from xing.cache import json_cache
from xing.core.config import settings

_NAMESPACE = "xing:leads"


def _key(
    workspace_id: UUID,
    *,
    generation: int,
    kind: str,
    limit: int,
    window_hours: int,
) -> str:
    return (
        f"{_NAMESPACE}:list:{workspace_id}:g{generation}:"
        f"{kind}:{limit}:{window_hours}"
    )[:200]


async def generation(workspace_id: UUID) -> int:
    return await json_cache.generation(_NAMESPACE, str(workspace_id))


def key(
    workspace_id: UUID,
    *,
    generation: int,
    kind: str,
    limit: int,
    window_hours: int,
) -> str:
    return _key(
        workspace_id,
        generation=generation,
        kind=kind,
        limit=limit,
        window_hours=window_hours,
    )


async def get(key: str) -> list[dict[str, Any]] | None:
    if settings.lead_cache_ttl_seconds <= 0:
        return None
    payload = await json_cache.get_json(key)
    if not isinstance(payload, list):
        return None
    if not all(isinstance(item, dict) for item in payload):
        return None
    return payload


async def set(key: str, payload: list[dict[str, Any]]) -> None:
    if settings.lead_cache_ttl_seconds <= 0:
        return
    await json_cache.set_json(key, payload, ttl_seconds=settings.lead_cache_ttl_seconds)


async def invalidate(workspace_id: UUID) -> None:
    await json_cache.bump_generation(_NAMESPACE, str(workspace_id))


__all__ = ["generation", "get", "invalidate", "key", "set"]
