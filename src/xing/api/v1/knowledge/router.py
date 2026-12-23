"""知识库路由树：只做聚合，端点实现见同目录的域模块。"""

from fastapi import APIRouter

from xing.api.v1.knowledge import (
    collections,
    ip_narrative,
    ip_profiles,
    knowledge,
    memories,
    taxonomy,
)

router = APIRouter()

router.include_router(ip_profiles.router)
router.include_router(ip_narrative.router)
router.include_router(collections.router)
router.include_router(taxonomy.router)
router.include_router(knowledge.router)
router.include_router(memories.router)
