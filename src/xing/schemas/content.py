"""内容资产与版本。

用户修改内容本身就是数据：所以改正文走「新增版本」，不提供 PATCH body。
这样 v1(AI) -> v2(人工改) -> v3(发布) 的差异将来可以反推成偏好与 Pattern。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

ContentType = Literal["VIDEO_SCRIPT", "ARTICLE", "POST", "AUDIO", "OTHER"]
ApprovalStatus = Literal["PENDING", "APPROVED", "REJECTED", "CANCELLED"]


class ContentCreate(BaseModel):
    title: str = Field(min_length=1)
    content_type: ContentType = "VIDEO_SCRIPT"
    topic_id: UUID | None = None
    decision_id: UUID | None = None
    # 给了 body 就同时落 v1，否则内容只有标题、没有版本
    body: str | None = None


class ContentVersionCreate(BaseModel):
    body: str = Field(min_length=1)
    title: str | None = None
    change_summary: str | None = None
    #: 这一版怎么来的。API 这条路默认是人在改，所以只接受 ``human:*`` 前缀
    #: （``human:edit`` / ``human:rollback``）；机器产生的版本由 worker 直接写，
    #: 不经过这个 schema。缺省 None 时不写来源标注，与引入它之前行为一致。
    source: str | None = Field(default=None, max_length=64)


class ContentVersionOut(BaseModel):
    """内容版本响应。

    ``metadata`` 这个字段名撞上了 SQLAlchemy Declarative 的保留属性
    （``Base.metadata``），所以 ORM 侧的属性叫 ``extra_metadata``、列名仍是
    ``metadata``。这里用 validation_alias 把两者接起来：
    从 ORM 对象读 ``extra_metadata``，序列化出去仍然是 ``metadata``，API 契约不变。
    """

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    version_number: int
    title: str
    body: str
    metadata: dict[str, Any] = Field(validation_alias="extra_metadata")
    change_summary: str | None
    created_by: UUID | None
    created_at: datetime


class ContentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    topic_id: UUID | None
    decision_id: UUID | None
    source_task_id: UUID | None = None
    title: str
    summary: str | None = None
    content_type: str
    status: str
    current_version_number: int
    lock_version: int
    created_at: datetime
    updated_at: datetime
    #: 有没有一条 `stage=CONTENT`、`status=PENDING` 的审批在等人处理。
    #:
    #: 它不是一个状态值，而是「别处有件事等你」的提示。放进 ``status`` 会让
    #: 同一件事有两个字段记（这正是 0022 收敛掉的问题），所以用布尔旁注：
    #: 列表里能一眼认出来，状态机本身不变。
    pending_approval: bool = False
    current_version: ContentVersionOut | None = None


class ContentReview(BaseModel):
    comment: str | None = None


class TitleSelectIn(BaseModel):
    title: str = Field(min_length=1, max_length=120)


class ContentRevise(BaseModel):
    """整篇改写。

    ``base_version`` 由客户端带上「我看着哪一版点的」：不给就按当前版。
    给了但版号已经落后，服务端不会悄悄改最新版 —— 那等于让用户的要求
    作用在一篇他没看过的稿子上。
    """

    instruction: str = Field(min_length=1, max_length=2000)
    base_version: int | None = None


class ContentHumanize(BaseModel):
    """按 style.humanize Skill 生成一版更自然的正文。"""

    instruction: str | None = Field(default=None, max_length=1000)


class ApprovalOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    content_id: UUID
    stage: str
    status: str
    reviewer_id: UUID | None
    comment: str | None
    decided_at: datetime | None
    created_at: datetime
