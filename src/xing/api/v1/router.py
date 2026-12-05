"""v1 路由汇总。"""

from fastapi import APIRouter

from xing.api.v1 import (
    article_briefs,
    article_drafts,
    ask,
    assets,
    auth,
    collections,
    contents,
    conversations,
    creative,
    decisions,
    dev,
    events,
    hot_topics,
    ip_profiles,
    knowledge,
    members,
    skills,
    strategies,
    tasks,
    taxonomy,
    topics,
    workspaces,
)

router = APIRouter()

for module in (
    auth,
    article_briefs,
    article_drafts,
    workspaces,
    strategies,
    ip_profiles,
    events,
    hot_topics,
    topics,
    decisions,
    contents,
    assets,
    ask,
    collections,
    taxonomy,
    conversations,
    creative,
    knowledge,
    members,
    skills,
    tasks,
    dev,
):
    router.include_router(module.router)

router.include_router(tasks.queue_router)
