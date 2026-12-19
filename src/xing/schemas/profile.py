"""IP Profile 的请求与响应模型。

一条贯穿全文件的约束：**改字段必须带 ``change_summary``**。Profile 不是设置，
是「系统认为你是谁」的断言——没有理由的改动，半年后没人能解释为什么定位从
A 变成了 B，而所有下游（选题匹配、写作口吻）都是按那一版做的。

所以这里没有「PUT 整条 Profile」的模型：整体替换会让「改了什么」消失在
一次提交里。要么走 ``ProfilePatch``（只传变化的字段），要么走
``ProfileVersionCreate``（显式给一份完整快照）。
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ProfileFields(BaseModel):
    """可版本化的十个字段。

    不含 ``id`` / ``workspace_id`` / 时间戳 / 指针：那些是「这一行是谁」，
    不是「这个人是谁」，进快照会让版本之间产生无意义的差异。
    """

    display_name: str = Field(min_length=1, max_length=100)
    headline: str | None = Field(default=None, max_length=200)
    bio: str | None = None
    domain: str | None = Field(default=None, max_length=100)
    positioning: str | None = None
    differentiation: str | None = None
    target_audience: str | None = None
    audience_pain: str | None = None
    business_goal: str | None = None
    #: tone / rhythm / preferred / banned。不校验内部结构：形状归 prompt 组装方，
    #: 在这里加 schema 会让「想加一个 style 字段」变成一次模型变更。
    voice: dict[str, Any] = Field(default_factory=dict)


class ProfileCreate(ProfileFields):
    #: 首版也可以为空（「先建个档案，回头再填」），但填了就要留痕。
    change_summary: str | None = Field(default=None, max_length=200)


class ProfilePatch(BaseModel):
    """增量改。只传要改的字段，服务端与当前快照合并后写新版本。

    ``change_summary`` 在这里是**必填**：增量改动最容易说不清为什么，
    而它恰好是最常见的一种改法。
    """

    display_name: str | None = Field(default=None, min_length=1, max_length=100)
    headline: str | None = Field(default=None, max_length=200)
    bio: str | None = None
    domain: str | None = Field(default=None, max_length=100)
    positioning: str | None = None
    differentiation: str | None = None
    target_audience: str | None = None
    audience_pain: str | None = None
    business_goal: str | None = None
    voice: dict[str, Any] | None = None
    change_summary: str = Field(min_length=1, max_length=200)

    def changes(self) -> dict[str, Any]:
        """只取显式传了的字段。

        不能直接 ``model_dump(exclude_none=True)``：那样「把 headline 清空」
        （传 ``null``）会被当成「没传」而丢掉——用户想删掉一句话，结果什么
        都没发生，还以为保存成功了。
        """
        given = self.model_dump(exclude_unset=True)
        given.pop("change_summary", None)
        return given


class ProfileEvidenceOut(BaseModel):
    asset_id: UUID
    asset_title: str | None = None
    quote: str
    note: str | None = None
    observed_at: datetime | None = None


class ProfileVersionCreate(BaseModel):
    """整体替换。给的是**完整**快照，不是增量。"""

    snapshot: ProfileFields
    evidence: dict[str, list[ProfileEvidenceOut]] = Field(default_factory=dict)
    evidence_gaps: list[str] = Field(default_factory=list)
    change_summary: str = Field(min_length=1, max_length=200)


class ProfileVersionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    version_number: int
    snapshot: dict[str, Any]
    evidence: dict[str, list[ProfileEvidenceOut]] = Field(default_factory=dict)
    evidence_gaps: list[str] = Field(default_factory=list)
    change_summary: str | None
    created_by: UUID
    created_at: datetime


class ProfileVersionListOut(ProfileVersionOut):
    """历史版本条目。``is_current`` 由服务端判定，不让前端拿指针自己比。"""

    is_current: bool


class ProfileOut(ProfileFields):
    """当前 Profile。字段取自**主表**（当前值的物化），

    ``current_version`` 是那一版的快照。两者在同一事务里写入，正常不会分叉；
    分叉了说明有代码绕过了 ``ip_profile_service`` 这个唯一写入口。
    """

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    workspace_id: UUID
    current_version_number: int
    lock_version: int
    created_at: datetime
    updated_at: datetime
    current_version: ProfileVersionOut
    evidence: dict[str, list[ProfileEvidenceOut]] = Field(default_factory=dict)
    evidence_gaps: list[str] = Field(default_factory=list)


# ---------------- 内容支柱 ----------------


class PillarCreate(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    description: str | None = None
    #: 排序权重。不必与其它支柱之和为 1——它只用于排序。
    weight: Decimal = Field(default=Decimal("0.25"), ge=0, le=1)


class PillarUpdate(BaseModel):
    """部分更新。归档走 ``status``，或者 ``DELETE`` 端点（它也只打这个标记）。

    被选题引用过的支柱不能物理删除，否则 ``fit_reason`` 指到一个不存在的名字。
    """

    name: str | None = Field(default=None, min_length=1, max_length=60)
    description: str | None = None
    weight: Decimal | None = Field(default=None, ge=0, le=1)
    status: Literal["ACTIVE", "ARCHIVED"] | None = None

    def changes(self) -> dict[str, Any]:
        return self.model_dump(exclude_unset=True)


class PillarOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    description: str | None
    weight: Decimal
    status: Literal["ACTIVE", "ARCHIVED"]
    created_at: datetime


class ProfileDetailOut(ProfileOut):
    """``GET /ip-profiles/current`` 的响应：Profile + 在用支柱。

    合并成一个响应不是为了少写代码，是为了让界面只有一个「加载点」——
    分成两个请求时，档案回来了、支柱还在路上，页面会先画出错的样子
    （「还没有支柱」）再跳成对的，用户看到的是自己的数据闪了一下。
    """

    pillars: list[PillarOut] = Field(default_factory=list)


class StyleProfileOut(BaseModel):
    asset_ids: list[UUID]
    sample_count: int
    confidence: float
    metrics: dict[str, Any]
    top_terms: list[dict[str, Any]]
    traits: list[str]


class OpinionPointOut(BaseModel):
    content_id: UUID
    title: str
    observed_at: datetime
    statement: str
    quote: str


class ProfileDeriveRequest(BaseModel):
    asset_ids: list[UUID] | None = Field(default=None, max_length=20)
    instruction: str | None = Field(default=None, max_length=2000)
    change_summary: str = Field(default="从资产反推的草稿", min_length=1, max_length=200)
    #: 已存在档案时，反推资产不能静默替换账号名（例如把研究样本的作者当成自己）。
    preserve_identity: bool = True


__all__ = [
    "PillarCreate",
    "PillarOut",
    "PillarUpdate",
    "ProfileCreate",
    "ProfileDetailOut",
    "ProfileFields",
    "ProfileOut",
    "ProfilePatch",
    "ProfileVersionCreate",
    "ProfileVersionListOut",
    "ProfileVersionOut",
    "ProfileEvidenceOut",
    "StyleProfileOut",
    "OpinionPointOut",
    "ProfileDeriveRequest",
]
