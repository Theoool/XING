"""健康检查：/healthz 探活，/readyz 探依赖可用性。"""

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from xing import __version__
from xing.services import health_service

router = APIRouter(tags=["health"])


@router.get("/healthz", summary="存活探针")
async def healthz() -> dict[str, str]:
    """不触碰任何外部依赖，只证明进程还活着。"""
    return {"status": "ok"}


@router.get("/readyz", summary="就绪探针")
async def readyz() -> JSONResponse:
    """逐个检查下游依赖。任一不可用返回 503，便于编排层做摘流。"""
    healthy, checks = await health_service.check_readiness()
    return JSONResponse(
        status_code=200 if healthy else 503,
        content={
            "status": "ok" if healthy else "degraded",
            "version": __version__,
            "checks": checks,
        },
    )
