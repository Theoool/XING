"""受控的 Redis JSON 缓存原语。

缓存不是事实来源：Redis 不可用、内容损坏或 TTL 关闭时一律按 miss 处理，
让请求回退到数据库链路，而不是让页面跟着 Redis 一起失败。
"""

from __future__ import annotations

import json
from typing import Any

import structlog

from xing.cache.redis import get_redis

log = structlog.get_logger(__name__)


async def get_json(key: str) -> Any | None:
    try:
        raw = await get_redis().get(key)
    except Exception as exc:  # noqa: BLE001 - cache must fail open
        log.debug("cache.read_failed", key=key, error=str(exc))
        return None
    if raw is None:
        return None
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", errors="replace")
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        log.warning("cache.invalid_json", key=key)
        return None


async def set_json(key: str, value: Any, *, ttl_seconds: int) -> bool:
    if ttl_seconds <= 0:
        return False
    try:
        payload = json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)
        await get_redis().set(key, payload, ex=ttl_seconds)
        return True
    except Exception as exc:  # noqa: BLE001 - cache must fail open
        log.debug("cache.write_failed", key=key, error=str(exc))
        return False


async def delete(key: str) -> None:
    try:
        await get_redis().delete(key)
    except Exception as exc:  # noqa: BLE001
        log.debug("cache.delete_failed", key=key, error=str(exc))


async def generation(namespace: str, owner_id: str) -> int:
    """读取失效代次；Redis 不可用时固定为 0（等价于缓存 miss）。"""
    try:
        raw = await get_redis().get(f"{namespace}:generation:{owner_id}")
        return int(raw or 0)
    except Exception as exc:  # noqa: BLE001
        log.debug("cache.generation_read_failed", namespace=namespace, error=str(exc))
        return 0


async def bump_generation(namespace: str, owner_id: str) -> int | None:
    """递增代次，使旧 key 立即不可见，无需 SCAN/批量删除。"""
    try:
        value = await get_redis().incr(f"{namespace}:generation:{owner_id}")
        return int(value)
    except Exception as exc:  # noqa: BLE001
        log.warning("cache.generation_bump_failed", namespace=namespace, error=str(exc))
        return None


__all__ = ["bump_generation", "delete", "generation", "get_json", "set_json"]
