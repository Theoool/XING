"""v1 路由汇总。

按业务域聚合：每个子包只暴露一个 ``router``，域内模块顺序即端点顺序。
新增端点先判断属于哪个域，再进对应子包——本文件不堆 import。
"""

from fastapi import APIRouter

from xing.api.v1.browser_agent.router import router as browser_agent_router
from xing.api.v1.creation.router import router as creation_router
from xing.api.v1.discovery.router import router as discovery_router
from xing.api.v1.identity.router import router as identity_router
from xing.api.v1.knowledge.router import router as knowledge_router
from xing.api.v1.platform.router import router as platform_router
from xing.api.v1.production.router import router as production_router

router = APIRouter()

for domain_router in (
    identity_router,
    browser_agent_router,
    discovery_router,
    creation_router,
    platform_router,
    production_router,
    knowledge_router,
):
    router.include_router(domain_router)
