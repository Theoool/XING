"""就绪探针（/readyz）的依赖检查：Postgres / Redis。

从 ``api/routes/health.py`` 收口出来的探活 IO：探针要吞掉所有异常并上报，
所以这里只用返回值表达健康与否，不抛异常。
"""

from __future__ import annotations

import structlog

from xing.cache.redis import ping_redis
from xing.db.session import ping_db

log = structlog.get_logger(__name__)


async def check_readiness() -> tuple[bool, dict[str, str]]:
    """逐个检查下游依赖，返回 ``(healthy, checks)``。"""
    checks: dict[str, str] = {}
    healthy = True

    try:
        await ping_db()
        checks["postgres"] = "ok"
    except Exception as exc:  # noqa: BLE001 - 探针需要吞掉所有异常并上报
        checks["postgres"] = f"error: {exc}"
        healthy = False

    try:
        await ping_redis()
        checks["redis"] = "ok"
    except Exception as exc:  # noqa: BLE001
        checks["redis"] = f"error: {exc}"
        healthy = False

    if not healthy:
        log.warning("readiness.failed", checks=checks)
    return healthy, checks
