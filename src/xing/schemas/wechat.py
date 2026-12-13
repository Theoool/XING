"""公众号排版模板的响应模型。"""

from __future__ import annotations

from pydantic import BaseModel


class WechatTemplateOut(BaseModel):
    id: str
    name: str
    tagline: str
    description: str
    tags: list[str]
    accent: str
    paper: str
