"""公众号排版模板接口。"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter

from xing.api.deps import CurrentUserId
from xing.schemas.wechat import WechatTemplateOut
from xing.services import wechat_templates

router = APIRouter(prefix="/workspaces/{workspace_id}/wechat", tags=["wechat"])


@router.get(
    "/templates",
    response_model=list[WechatTemplateOut],
    summary="公众号排版模板列表",
)
async def list_wechat_templates(
    workspace_id: UUID,
    _: CurrentUserId,
) -> list[WechatTemplateOut]:
    return [WechatTemplateOut(**row) for row in wechat_templates.catalog()]
