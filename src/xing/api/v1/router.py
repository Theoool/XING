"""v1 路由汇总。"""

from fastapi import APIRouter

from xing.api.v1 import (
    auth,
    contents,
    conversations,
    decisions,
    dev,
    events,
    ip_profiles,
    knowledge,
    members,
    strategies,
    tasks,
    topics,
    workspaces,
)

router = APIRouter()

for module in (
    auth,
    workspaces,
    strategies,
    ip_profiles,
    events,
    topics,
    decisions,
    contents,
    conversations,
    knowledge,
    members,
    tasks,
    dev,
):
    router.include_router(module.router)

router.include_router(tasks.queue_router)
