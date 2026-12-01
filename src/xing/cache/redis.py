"""Redis 连接池。用同一个客户端承载缓存、限流与任务队列。"""

import structlog
from redis.asyncio import ConnectionPool, Redis

from xing.core.config import settings

log = structlog.get_logger(__name__)

_pool: ConnectionPool | None = None
_client: Redis | None = None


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
    global _pool, _client
    client, pool = _client, _pool
    _client = None
    _pool = None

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
