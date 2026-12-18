"""内容生产与发布路由树：只做聚合，端点实现见同目录的域模块。"""

from fastapi import APIRouter

from xing.api.v1.production import (
    article_briefs,
    article_drafts,
    assets,
    contents,
    editorial,
    illustrations,
    import_jobs,
    media,
    publications,
    publishing,
    workflows,
    works,
)

router = APIRouter()

router.include_router(article_briefs.router)
router.include_router(article_drafts.router)
router.include_router(contents.router)
router.include_router(illustrations.router)
router.include_router(media.router)
router.include_router(editorial.router)
router.include_router(assets.router)
router.include_router(import_jobs.router)
router.include_router(publications.router)
router.include_router(publishing.router)
router.include_router(works.router)
router.include_router(workflows.router)
