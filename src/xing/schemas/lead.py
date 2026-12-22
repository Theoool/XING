"""线索：判据与判定的对外结构。

三个刻意的取舍：

1. **不暴露任何综合分。** 旧卡片上那行 ``hot 0.41 / cov 0.31 / src 5 / STRONG``
   是算法内部量，用户没法据此做决定。对外只给判断（档位、栏目、角度、证据）
   和一个能解释得清的 ``heat``（热点线排序用）。
2. **``evidence`` 与 ``evidence_field`` 一起出。** 前端要能把这个片段在原文里
   标出来；只给字符串而不给出处，就没法核对。
3. **``tier`` 三档而不是布尔。** ``material`` 是「主题对但不能直接写成稿」，
   它不该消失，也不该混进可以立项的那一档。
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

LeadKind = Literal["hot", "match"]
LeadTier = Literal["topic", "material", "none"]
LeadVerdictKind = Literal["scene", "phrase"]
LeadVerdictStatus = Literal["NEW", "SAVED", "RESEARCHING", "TOPIC", "IGNORED"]
LeadEvidenceField = Literal["title", "summary", "full_text"]


class LeadVerdictOut(BaseModel):
    id: UUID
    event_id: UUID
    tier: LeadTier
    kind: LeadVerdictKind | None = None
    status: LeadVerdictStatus = "NEW"
    #: 同一事件可有多条线索，0 是最推荐的一条；仅用于展示与排序。
    clue_index: int = 0
    pillar_id: str | None
    pillar_name: str | None
    #: 按标题规则改写过的标题；为空表示模型没给出合规标题，前端回落到原文标题。
    headline: str | None
    angle: str | None
    evidence: str | None
    evidence_field: LeadEvidenceField | None
    confidence: float
    reason: str | None


class LeadVerdictStatusUpdate(BaseModel):
    status: LeadVerdictStatus


class LeadOut(BaseModel):
    event_id: UUID
    title: str
    url: str | None
    summary: str | None
    #: 同一故事的报道源（最多四个），用于说明「这件事有几家在报」。
    source_names: list[str]
    source_count: int
    published_at: datetime | None
    heat: float
    social: float
    #: 热榜势头（0~1，0.5 持平）；非热榜来源或缺少参照快照时为空。
    momentum: float | None = None
    #: 相关性拆成 IP / 战略 / 资产 / 风格四项，便于解释为什么推荐这条。
    profile_match_score: float = 0.0
    strategy_match_score: float = 0.0
    asset_match_score: float = 0.0
    style_match_score: float = 0.0
    match_reasons: list[str] = []
    context_missing: bool = False
    #: 没有判定时为空 —— 空不等于「不能写」，只表示还没读过。
    verdict: LeadVerdictOut | None = None
    #: 已经由这条线索展开出的选题。不为空时前端直接跳选题详情。
    researching_topic_id: UUID | None = None


def _json_string_list(value: object) -> list[str]:
    if not isinstance(value, (list, tuple)):
        return []
    return [str(item) for item in value]


def _json_share(value: object) -> float:
    if value is None:
        return 0.0
    try:
        return float(str(value))
    except ValueError:
        return 0.0


class BriefPillarOut(BaseModel):
    id: str
    name: str
    share: float
    must_have: list[str]
    must_not: list[str]
    example_angles: list[str]

    @classmethod
    def from_json(cls, value: dict[str, object]) -> BriefPillarOut:
        return cls(
            id=str(value.get("id") or ""),
            name=str(value.get("name") or ""),
            share=_json_share(value.get("share")),
            must_have=_json_string_list(value.get("must_have")),
            must_not=_json_string_list(value.get("must_not")),
            example_angles=_json_string_list(value.get("example_angles")),
        )


class BriefOut(BaseModel):
    """判据本身也对外：用户要能看见「机器拿什么尺子量我」。"""

    version: str
    identity: str
    pillars: list[BriefPillarOut]
    guards: list[str]
    title_rules: dict[str, object]
    compiled_by: str
    created_at: datetime


class JudgeResult(BaseModel):
    judged: int
    topic: int
    material: int
    none: int

class LeadClue(BaseModel):
    """模型对一条线索的判断；字段说明就是给模型的契约。"""

    tier: str = Field(description="topic / material / none")
    kind: str | None = Field(default=None, description="scene / phrase")
    pillar_id: str | None = Field(default=None, description="栏目 id，例如 p1")
    headline: str | None = Field(default=None, description="按账号语气改写的标题")
    angle: str | None = Field(default=None, description="从哪写进去，一句话")
    evidence: str | None = Field(default=None, description="从标题/摘要/正文逐字复制的原文")
    evidence_field: str | None = Field(default=None, description="title / summary / full_text")
    confidence: float = Field(default=0.0, ge=0, le=1)
    reason: str | None = Field(default=None, description="不超过 20 字")


class LeadJudge(BaseModel):
    """一次判定最多三条线索；``clues=[]`` 表示都不值得写。

    兼容两种历史输出：``{"clues": [...]}`` 与直接给一条线索的对象
    （顶层 ``tier`` / ``evidence`` / ...）。后者用 ``extra="allow"`` 保留字段。
    """

    model_config = ConfigDict(extra="allow")

    clues: list[LeadClue] = Field(default_factory=list, max_length=3)
    tier: str | None = Field(default=None, description="没有 clues 时给 none")
    reason: str | None = Field(default=None, description="没有 clues 时的理由")
