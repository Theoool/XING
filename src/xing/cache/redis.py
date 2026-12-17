"""Redis 连接池。用同一个客户端承载缓存、限流与任务队列。"""

import structlog
from redis.asyncio import ConnectionPool, Redis

from xing.core.config import settings

log = structlog.get_logger(__name__)

_pool: ConnectionPool | None = None
_client: Redis | None = None
#: SSE 订阅连接独立成池，避免长连接吃光请求/限流共用的 50 条连接。
_subscriber_pool: ConnectionPool | None = None
_subscriber_client: Redis | None = None


def get_redis() -> Redis:
    global _pool, _client
    if _client is None:
        _pool = ConnectionPool.from_url(
            settings.redis_url,
            max_connections=50,
            decode_responses=True,
            health_check_interval=30,
        )
        _client = Redis(connection_pool=_pool)
    return _client


def get_redis_subscriber() -> Redis:
    """SSE 专用的 Pub/Sub 客户端池。连接数由 REALTIME_REDIS_MAX_CONNECTIONS 控制。"""
    global _subscriber_pool, _subscriber_client
    if _subscriber_client is None:
        _subscriber_pool = ConnectionPool.from_url(
            settings.redis_url,
            max_connections=max(1, settings.realtime_redis_max_connections),
            decode_responses=True,
            health_check_interval=30,
        )
        _subscriber_client = Redis(connection_pool=_subscriber_pool)
    return _subscriber_client


async def init_redis() -> Redis:
    client = get_redis()
    await client.ping()
    log.info("redis.connected", url=settings.redis_url)
    return client


async def ping_redis() -> bool:
    await get_redis().ping()
    return True


async def close_redis() -> None:
    """释放连接池。

    先清掉模块级引用再关：pytest 每个用例换一个事件循环，连接池却挂在模块上。
    如果先 ``aclose()`` 再清引用，旧 loop 已关闭时会抛 ``Event loop is closed``，
    而引用还留在全局 —— 下一个用例继续拿到这条废连接。先断引用，关闭失败也不
    影响后续用例（socket 随旧 loop 一起被回收）。
    """
    global _pool, _client, _subscriber_pool, _subscriber_client
    client, pool = _client, _pool
    subscriber, subscriber_pool = _subscriber_client, _subscriber_pool
    _client = None
    _pool = None
    _subscriber_client = None
    _subscriber_pool = None

    if subscriber is not None:
        try:
            await subscriber.aclose()
        except Exception as exc:  # noqa: BLE001
            log.debug("redis.subscriber_close_skipped", error=str(exc))
    if subscriber_pool is not None:
        try:
            await subscriber_pool.disconnect()
        except Exception as exc:  # noqa: BLE001
            log.debug("redis.subscriber_pool_close_skipped", error=str(exc))
    if client is not None:
        try:
            await client.aclose()
        except Exception as exc:  # noqa: BLE001
            log.debug("redis.close_skipped", error=str(exc))
    if pool is not None:
        try:
            await pool.disconnect()
        except Exception as exc:  # noqa: BLE001
            log.debug("redis.pool_close_skipped", error=str(exc))
