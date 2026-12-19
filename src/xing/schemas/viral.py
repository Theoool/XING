"""一键追爆款（chase_viral）的请求/响应模型与配方输出契约。

Pydantic 模型与迁移里的 JSON Schema 是同一契约的两面：
- 迁移里的 ``viral.deconstruct`` / ``viral.angle`` / ``viral.draft`` 输出 schema
  由 Recipe runtime 的轻量校验器执行（不支持 $ref，所以手写）；
- 这里的 ``ViralGeneCard`` / ``ViralAnglesDoc`` / ``ViralDraftDoc`` 在 handler
  落库前再做一次类型化校验，也是 API 响应里的嵌套结构。
两边字段长度约束保持一致，改一边必须同步另一边。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator, model_validator

ViralStatus = Literal[
    "QUEUED",
    "TRANSCRIBING",
    "STRUCTURING",
    "ANALYZING",
    "ANGLING",
    "ANGLES_READY",
    "GENERATING",
    "DRAFT_READY",
    "FAILED",
]
RiskLevel = Literal["LOW", "MEDIUM", "HIGH"]
MediaKind = Literal["TEXT", "VIDEO"]


class ViralMetrics(BaseModel):
    """公开互动指标（都可缺省）。``age_hours`` 是发布至今的小时数。"""

    likes: int | None = Field(default=None, ge=0)
    comments: int | None = Field(default=None, ge=0)
    shares: int | None = Field(default=None, ge=0)
    saves: int | None = Field(default=None, ge=0)
    views: int | None = Field(default=None, ge=0)
    followers: int | None = Field(default=None, ge=0)
    age_hours: float | None = Field(default=None, gt=0, le=24 * 365)


class ViralReportCreate(BaseModel):
    """POST /viral-reports：粘贴一条爆款，一键追。

    ``title`` + ``body`` 与 ``source_url`` 至少给一组：只给链接时后端会先抓取该
    链接再创建报告；两者都给时链接只作为溯源字段（若未给 metrics 会顺带补抓指标）。
    """

    platform: str = Field(default="generic", min_length=1, max_length=40)
    source_url: str | None = Field(default=None, max_length=2000)
    title: str | None = Field(default=None, max_length=300)
    body: str | None = Field(default=None, max_length=30000)
    author: str | None = Field(default=None, max_length=100)
    metrics: ViralMetrics | None = None
    auto_generate: bool = True
    instruction: str | None = Field(default=None, max_length=2000)
    target_chars: int | None = Field(default=None, ge=300, le=5000)

    @field_validator("platform", "title", "body", mode="before")
    @classmethod
    def _strip_required(cls, value: Any) -> Any:
        if isinstance(value, str):
            cleaned = value.strip()
            return cleaned
        return value

    @field_validator("source_url", "author", "instruction", mode="before")
    @classmethod
    def _strip_optional(cls, value: Any) -> Any:
        if isinstance(value, str):
            cleaned = value.strip()
            return cleaned or None
        return value

    @model_validator(mode="after")
    def _require_content(self) -> ViralReportCreate:
        has_text = bool((self.title or "").strip() and (self.body or "").strip())
        if not has_text and not self.source_url:
            raise ValueError("需要提供标题+正文，或者提供爆款链接 source_url")
        return self


class ViralLinkFetchRequest(BaseModel):
    """POST /viral-reports/fetch-link：只读取链接，不落库。"""

    url: str = Field(min_length=4, max_length=2000)


class ViralLinkFetchOut(BaseModel):
    """链接抓取预览：前端可先填表单，再决定是否一键追。"""

    platform: str
    source_url: str
    final_url: str
    title: str
    body: str
    author: str | None = None
    metrics: dict[str, Any] = Field(default_factory=dict)
    published_at: str | None = None
    confidence: str
    warnings: list[str] = Field(default_factory=list)
    adapter: str


class ViralGenerateRequest(BaseModel):
    """POST /viral-reports/{id}/generate：指定角度重出（可空 = 推荐/当前角度）。"""

    angle_id: str | None = Field(default=None, max_length=20)
    instruction: str | None = Field(default=None, max_length=2000)
    target_chars: int | None = Field(default=None, ge=300, le=5000)


class ViralHook(BaseModel):
    type: str = Field(min_length=1, max_length=60)
    pattern: str = Field(min_length=1, max_length=200)
    why_it_works: str = Field(min_length=1, max_length=300)


class ViralStructurePart(BaseModel):
    part: str = Field(min_length=1, max_length=40)
    role: str = Field(min_length=1, max_length=80)
    summary: str = Field(min_length=1, max_length=200)


class ViralGeneCard(BaseModel):
    """爆款基因卡：``viral.deconstruct`` 的结构化输出。"""

    thesis: str = Field(min_length=1, max_length=200)
    hook: ViralHook
    structure: list[ViralStructurePart] = Field(min_length=3, max_length=8)
    emotion_triggers: list[str] = Field(min_length=1, max_length=6)
    stance: str = Field(min_length=1, max_length=200)
    audience_tension: str = Field(min_length=1, max_length=300)
    evidence_types: list[str] = Field(default_factory=list, max_length=6)
    transferable_patterns: list[str] = Field(min_length=3, max_length=6)
    non_replicable_factors: list[str] = Field(default_factory=list, max_length=5)
    risks: list[str] = Field(default_factory=list, max_length=5)


class ViralAngle(BaseModel):
    """一个候选追法：换切口/换人群/换证据/反方。"""

    id: str = Field(min_length=1, max_length=20)
    title: str = Field(min_length=1, max_length=100)
    angle: str = Field(min_length=1, max_length=300)
    hook: str = Field(min_length=1, max_length=200)
    why_it_fits: str = Field(min_length=1, max_length=300)
    differentiation: str = Field(min_length=1, max_length=300)
    evidence_needed: list[str] = Field(default_factory=list, max_length=5)
    risk_level: RiskLevel
    similarity_risk: RiskLevel
    score: int = Field(ge=0, le=100)
    recommended: bool = False


class ViralAnglesDoc(BaseModel):
    angles: list[ViralAngle] = Field(min_length=3, max_length=3)
    recommended_angle_id: str = Field(min_length=1, max_length=20)


class ViralOriginalityCheck(BaseModel):
    rewritten_not_copied: bool
    new_angle_added: bool
    no_fabricated_facts: bool


class ViralDraftDoc(BaseModel):
    """``viral.draft`` 的结构化输出（随后落成 contents/content_versions）。"""

    title: str = Field(min_length=1, max_length=120)
    hook: str = Field(min_length=1, max_length=300)
    body: str = Field(min_length=1, max_length=30000)
    structure: list[str] = Field(default_factory=list, max_length=8)
    originality_check: ViralOriginalityCheck


class ViralVideoHook(BaseModel):
    """视频前 3 秒的钩子。"""

    type: str = Field(min_length=1, max_length=60)
    first_sentence: str = Field(min_length=1, max_length=200)
    why_it_works: str = Field(min_length=1, max_length=300)


class ViralVideoBeat(BaseModel):
    """视频结构卡里的一个节拍（带时间范围）。"""

    start_s: float = Field(ge=0)
    end_s: float = Field(ge=0)
    role: str = Field(min_length=1, max_length=40)
    summary: str = Field(min_length=1, max_length=200)
    quote: str = Field(default="", max_length=200)


class ViralVideoStructure(BaseModel):
    """``viral.video_deconstruct`` 的结构化输出（视频结构卡）。"""

    thesis: str = Field(min_length=1, max_length=200)
    hook: ViralVideoHook
    beats: list[ViralVideoBeat] = Field(min_length=3, max_length=10)
    pacing_note: str = Field(min_length=1, max_length=300)
    emotion_arc: list[str] = Field(default_factory=list, max_length=6)
    retention_devices: list[str] = Field(min_length=3, max_length=6)
    transferable_templates: list[str] = Field(min_length=3, max_length=6)
    cta: str = Field(default="", max_length=200)
    non_replicable_factors: list[str] = Field(default_factory=list, max_length=5)
    risks: list[str] = Field(default_factory=list, max_length=5)


class ViralReportOut(BaseModel):
    """详情：状态 + 算分 + 基因卡 + 3 个角度 + 成稿指针（+ 可选视频字幕/结构）。"""

    id: UUID
    workspace_id: UUID
    status: ViralStatus
    media_kind: MediaKind = "TEXT"
    platform: str
    source_url: str | None = None
    title: str
    body: str
    author: str | None = None
    metrics: dict[str, Any] = Field(default_factory=dict)
    viral_score: float | None = None
    tier: str | None = None
    score_breakdown: dict[str, Any] = Field(default_factory=dict)
    signals: dict[str, Any] = Field(default_factory=dict)
    gene_card: ViralGeneCard | None = None
    angles: list[ViralAngle] = Field(default_factory=list)
    recommended_angle_id: str | None = None
    selected_angle_id: str | None = None
    auto_generate: bool = True
    content_id: UUID | None = None
    video_task_id: UUID | None = None
    structure_task_id: UUID | None = None
    analyze_task_id: UUID | None = None
    angles_task_id: UUID | None = None
    draft_task_id: UUID | None = None
    error: dict[str, Any] | None = None
    media_mime: str | None = None
    media_size: int | None = None
    media_duration_ms: int | None = None
    transcript: dict[str, Any] | None = None
    video_stats: dict[str, Any] | None = None
    video_structure: ViralVideoStructure | None = None
    created_at: datetime
    updated_at: datetime


class ViralReportSummary(BaseModel):
    """列表摘要（不带正文与基因卡）。"""

    id: UUID
    status: ViralStatus
    media_kind: MediaKind = "TEXT"
    platform: str
    title: str
    author: str | None = None
    viral_score: float | None = None
    tier: str | None = None
    content_id: UUID | None = None
    angles_count: int = 0
    created_at: datetime
    updated_at: datetime


__all__ = [
    "MediaKind",
    "RiskLevel",
    "ViralLinkFetchOut",
    "ViralLinkFetchRequest",
    "ViralAngle",
    "ViralAnglesDoc",
    "ViralDraftDoc",
    "ViralGeneCard",
    "ViralGenerateRequest",
    "ViralHook",
    "ViralMetrics",
    "ViralOriginalityCheck",
    "ViralReportCreate",
    "ViralReportOut",
    "ViralReportSummary",
    "ViralStatus",
    "ViralStructurePart",
    "ViralVideoBeat",
    "ViralVideoHook",
    "ViralVideoStructure",
]
