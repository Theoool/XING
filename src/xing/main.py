"""FastAPI 应用入口。

启动顺序：日志 -> Redis -> 数据库连通性校验 -> 对外提供服务。
任何一步失败都直接抛出，让容器退出而不是带病运行。
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from xing import __version__
from xing.api.router import api_router
from xing.cache.redis import close_redis, init_redis
from xing.core.config import settings
from xing.core.dev_identity import ensure_dev_identity
from xing.core.errors import register_exception_handlers
from xing.core.logging import setup_logging
from xing.db.session import dispose_engine, ping_db

log = structlog.get_logger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    setup_logging(settings.log_level, json_logs=not settings.is_dev)
    log.info(
        "app.startup",
        env=settings.app_env,
        version=__version__,
        debug=settings.app_debug,
    )

    await init_redis()
    await ping_db()

    # 开发环境保证有一个可登录的固定账号（dev@xing.local）。
    # 生产不创建 —— ensure_dev_identity 在非 dev 环境直接返回 None。
    # 放在启动流程里而不是首个请求：否则「README 写了密码，登录却报账号不存在」，
    # 而且这种失败只在第一次请求时出现，很容易被当成限流或密码错。
    identity = await ensure_dev_identity()
    if identity is not None:
        log.info("dev_identity.ready", user_id=str(identity.user_id))

    log.info("app.ready")

    try:
        yield
    finally:
        await close_redis()
        await dispose_engine()
        log.info("app.shutdown")


def create_app() -> FastAPI:
    app = FastAPI(
        title=settings.app_name,
        version=__version__,
        description="AIXING 后端 API",
        lifespan=lifespan,
        docs_url="/docs" if settings.app_debug else None,
        redoc_url="/redoc" if settings.app_debug else None,
        openapi_url="/openapi.json" if settings.app_debug else None,
    )

    origins = settings.cors_origin_list
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=origins != ["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(api_router)
    register_exception_handlers(app)
    return app


app = create_app()
