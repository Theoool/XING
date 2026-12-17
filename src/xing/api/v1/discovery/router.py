"""发现与情报路由树：只做聚合，端点实现见同目录的域模块。"""

from fastapi import APIRouter

from xing.api.v1.discovery import (
    activity,
    digests,
    events,
    hot_topics,
    hotlist,
    leads,
    recommendations,
    rss,
)

router = APIRouter()

router.include_router(activity.router)
router.include_router(events.router)
router.include_router(hot_topics.router)
router.include_router(hotlist.router)
router.include_router(digests.router)
router.include_router(leads.router)
router.include_router(rss.router)
router.include_router(recommendations.router)
