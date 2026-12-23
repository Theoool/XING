"""选题与创作路由树：只做聚合，端点实现见同目录的域模块。"""

from fastapi import APIRouter

from xing.api.v1.creation import (
    agent,
    ask,
    authors,
    conversations,
    creative,
    decisions,
    recipes,
    topic_ledger,
    topics,
    viral,
    voice,
)

router = APIRouter()

router.include_router(agent.router)
router.include_router(topics.router)
router.include_router(topic_ledger.router)
router.include_router(decisions.router)
router.include_router(ask.router)
router.include_router(conversations.router)
router.include_router(creative.router)
router.include_router(recipes.router)
router.include_router(viral.router)
router.include_router(authors.router)
router.include_router(voice.router)
