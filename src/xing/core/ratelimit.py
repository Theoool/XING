"""基于 Redis 的滑动窗口限流。

为什么不用 slowapi：它要挂 Starlette 中间件、维护全局 limiter 状态，且错误响应
格式与本项目的 problem+json 契约不一致 —— 用它就得在每个接口额外翻译一次错误。
这里只需要一个「此刻能不能再做一次」的布尔值，20 行足够。

## 固定窗口 vs 滑动窗口

用 ZSET 做真滑动窗口：每次请求 ``ZREMRANGEBYSCORE`` 清掉窗口外的、``ZADD`` 当前
时间戳、``ZCARD`` 取数量。相比 ``INCR`` + ``EXPIRE`` 的固定窗口，它不会出现
「窗口边界前打满、边界后立刻又能打满」的双倍突发。

## 为什么失败不抛

限流是防御层，不是业务逻辑。Redis 挂掉时应该**放行并记日志**，而不是让整个登录
入口 500 —— 那会把一次缓存故障升级成一次全站登录故障。这里的取舍与「认证失败
必须拒绝」相反，原因是一次放行最多多几次暴力尝试（密码哈希本身就是慢的），
而全站登录不可用是确定的事故。
"""

from __future__ import annotations

import time
import uuid

import structlog
from redis.exceptions import RedisError

from xing.cache.redis import get_redis

log = structlog.get_logger(__name__)


async def hit(key: str, *, limit: int, window_seconds: int) -> bool:
    """记一次尝试，返回「是否仍在额度内」。

    先计数后判断：超限的那次也会被写进窗口，相当于失败后继续尝试会延长封锁。
    这是刻意的 —— 否则攻击者可以在阈值附近反复试探。
    """
    now = time.time()
    redis = get_redis()
    # 成员唯一：同一毫秒的两次请求不能互相覆盖。
    member = f"{now:.6f}:{uuid.uuid4().hex[:8]}"
    try:
        pipe = redis.pipeline()
        pipe.zremrangebyscore(key, 0, now - window_seconds)
        pipe.zadd(key, {member: now})
        pipe.zcard(key)
        pipe.expire(key, window_seconds + 1)
        results = await pipe.execute()
    except RedisError as exc:
        log.warning("ratelimit.redis_unavailable", key=key, error=str(exc))
        return True

    count = int(results[2])
    return count <= limit


async def count(key: str, *, window_seconds: int) -> int:
    """只读：窗口内已有多少次。用于「先判断、失败时才记一次」。"""
    now = time.time()
    try:
        redis = get_redis()
        await redis.zremrangebyscore(key, 0, now - window_seconds)
        return int(await redis.zcard(key))
    except RedisError as exc:
        log.warning("ratelimit.redis_unavailable", key=key, error=str(exc))
        return 0


async def reset(key: str) -> None:
    """登录成功后清掉失败计数：成功一次应当抹掉之前的试探记录。"""
    try:
        await get_redis().delete(key)
    except RedisError as exc:  # pragma: no cover - 只在 Redis 故障时触发
        log.warning("ratelimit.reset_failed", key=key, error=str(exc))


def login_failure_key(email: str) -> str:
    return f"rl:login:email:{email.lower()}"


def login_ip_key(ip: str) -> str:
    return f"rl:login:ip:{ip}"


def register_ip_key(ip: str) -> str:
    return f"rl:register:ip:{ip}"


def email_send_key(email: str, purpose: str) -> str:
    return f"rl:mail:{purpose}:{email.lower()}"


def invite_accept_key(ip: str) -> str:
    return f"rl:invite:ip:{ip}"
