"""身份与租户路由树：只做聚合，端点实现见同目录的域模块。"""

from fastapi import APIRouter

from xing.api.v1.identity import auth, members, model_connections, today, workspaces

router = APIRouter()

router.include_router(auth.router)
router.include_router(workspaces.router)
router.include_router(today.router)
router.include_router(model_connections.router)
router.include_router(model_connections.workspace_router)
router.include_router(model_connections.settings_router)
router.include_router(members.router)
