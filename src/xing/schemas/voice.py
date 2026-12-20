"""创作者风格档案的对外契约。

``fingerprint`` / ``rules`` 用 ``dict`` 而不是逐字段建模：这两块的形状会随
度量口径变化（``fp.v2`` 可能加一组指标），把它钉进 schema 会让每次加指标都变成
一次接口破坏。形状的版本记在 ``fingerprint._meta.schema`` 里，前端据此决定
怎么展示。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class VoiceExemplarOut(BaseModel):
    role: str
    text: str
    char_count: int


class VoiceOut(BaseModel):
    exists: bool
    kind: str = "BODY"
    content_type: str = "GENERAL"
    version_number: int = 0
    confidence: float = 0.0
    sample_count: int = 0
    fingerprint: dict[str, Any] = Field(default_factory=dict)
    rules: dict[str, Any] = Field(default_factory=dict)
    exemplars: list[VoiceExemplarOut] = Field(default_factory=list)
    locked_fields: list[str] = Field(default_factory=list)
    #: 还没被消费的反馈条数。它回答的是「我的修改有没有被学到」。
    pending_feedback: int = 0


class VoiceRulesPatch(BaseModel):
    """用户手动修正可执行规则，并可锁定字段防止自动重算覆盖。"""

    kind: str = Field(default="BODY", pattern="^(BODY|TITLE)$")
    content_type: str = Field(default="GENERAL", max_length=32)
    tone: str | None = Field(default=None, max_length=300)
    habits: list[str] | None = Field(default=None, max_length=12)
    banned: list[str] | None = Field(default=None, max_length=100)
    avoid_patterns: list[str] | None = Field(default=None, max_length=30)
    locked_fields: list[Literal["tone", "habits", "banned", "avoid_patterns"]] | None = None

    def has_changes(self) -> bool:
        return bool(
            {
                "tone",
                "habits",
                "banned",
                "avoid_patterns",
                "locked_fields",
            }
            & set(self.model_fields_set)
        )


class VoiceRebuildIn(BaseModel):
    kind: str = Field(default="BODY", pattern="^(BODY|TITLE)$")
    content_type: str = Field(default="GENERAL", max_length=32)


class VoicePreviewOut(BaseModel):
    """渲染后的提示词段。给用户看「AI 到底会怎么学你」。"""

    text: str | None = None
    version_number: int = 0
    confidence: float = 0.0


class VoiceFeedbackIn(BaseModel):
    """显式反馈：用户直接说「这句不像我」。"""

    before: str = Field(min_length=1, max_length=4000)
    after: str = Field(min_length=1, max_length=4000)
    content_id: str | None = None
    origin: str = Field(default="EXPLICIT", pattern="^(EXPLICIT|REJECTED_DRAFT|SELECTION)$")


class VoiceFeedbackOut(BaseModel):
    recorded: bool
    edit_type: str | None = None
    signal: str | None = None
    confidence: float = 0.0


class VoiceFeedbackEventOut(BaseModel):
    """一条待确认/已处理的学习信号。"""

    id: str
    origin: str
    edit_type: str
    scope: str
    signal: str
    before_text: str | None = None
    after_text: str | None = None
    confidence: float
    status: str
    created_at: datetime


class VoiceFeedbackResolveIn(BaseModel):
    action: Literal["CONSUME", "REJECT"]


class VoiceEvaluateIn(BaseModel):
    """评测输入。``text`` 与 ``content_id`` 二选一。

    优先用显式 ``text``：做「这段像不像我」的即时判断时，用户还没保存成版本。
    ``content_id`` 用于回看已经落库的稿子；``version_number`` 缺省取当前版本。
    """

    text: str | None = Field(default=None, max_length=20000)
    content_id: str | None = None
    version_number: int | None = Field(default=None, ge=1)
    content_type: str = Field(default="GENERAL", max_length=32)


class VoiceEvaluateOut(BaseModel):
    """自包络评测结果。只报分位数与差异项，不报总分。"""

    verdict: str
    reason: str | None = None
    distance: float | None = None
    percentile: float | None = None
    envelope: dict[str, Any] = Field(default_factory=dict)
    issues: list[dict[str, Any]] = Field(default_factory=list)
    content_type: str = "GENERAL"
    version_number: int = 0
    reference_docs: int = 0


class VoiceRules(BaseModel):
    tone: str = Field(description="整体语气，一句话", default="", max_length=60)
    habits: list[str] = Field(description="作者习惯怎么写", default_factory=list, max_length=6)
    banned: list[str] = Field(description="禁用词", default_factory=list, max_length=30)
    avoid_patterns: list[str] = Field(
        description="句式禁令，写成不要……", default_factory=list, max_length=6
    )


__all__ = ["VoiceRules"]
