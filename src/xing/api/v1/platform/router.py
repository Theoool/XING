"""平台运维路由树：只做聚合，端点实现见同目录的域模块。"""

from fastapi import APIRouter

from xing.api.v1.platform import analytics, dev, strategies, tasks, wechat

router = APIRouter()

router.include_router(analytics.router)
router.include_router(strategies.router)
router.include_router(tasks.router)
router.include_router(tasks.queue_router)
router.include_router(wechat.router)
router.include_router(dev.router)
