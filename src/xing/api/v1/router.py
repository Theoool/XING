"""v1 路由汇总。"""

from fastapi import APIRouter

from xing.api.v1 import (
    ask,
    assets,
    auth,
    collections,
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
    taxonomy,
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
    assets,
    ask,
    collections,
    taxonomy,
    conversations,
    knowledge,
    members,
    tasks,
    dev,
):
    router.include_router(module.router)

router.include_router(tasks.queue_router)
