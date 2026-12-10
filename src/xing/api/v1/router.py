"""v1 路由汇总。"""

from fastapi import APIRouter

from xing.api.v1 import (
    activity,
    agent,
    analytics,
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
    digests,
    editorial,
    events,
    hot_topics,
    ip_profiles,
    knowledge,
    lead_clusters,
    members,
    memories,
    rss,
    skills,
    strategies,
    tasks,
    taxonomy,
    topics,
    voice,
    works,
    workspaces,
)

router = APIRouter()

for module in (
    auth,
    activity,
    agent,
    analytics,
    article_briefs,
    article_drafts,
    workspaces,
    strategies,
    ip_profiles,
    events,
    hot_topics,
    lead_clusters,
    topics,
    decisions,
    contents,
    editorial,
    assets,
    ask,
    collections,
    taxonomy,
    conversations,
    creative,
    digests,
    knowledge,
    members,
    memories,
    rss,
    skills,
    tasks,
    voice,
    works,
    dev,
):
    router.include_router(module.router)

router.include_router(tasks.queue_router)

