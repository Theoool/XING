"""ORM 判定模型到 API 输出模型的唯一序列化入口。"""

from __future__ import annotations

from typing import cast

from xing.models.lead import LeadVerdict
from xing.schemas.lead import (
    LeadEvidenceField,
    LeadTier,
    LeadVerdictKind,
    LeadVerdictOut,
    LeadVerdictStatus,
)


def verdict_out(verdict: LeadVerdict) -> LeadVerdictOut:
    return LeadVerdictOut(
        id=verdict.id,
        event_id=verdict.event_id,
        tier=cast(LeadTier, verdict.tier),
        kind=cast(LeadVerdictKind | None, verdict.kind),
        status=cast(LeadVerdictStatus, verdict.status),
        clue_index=verdict.clue_index,
        pillar_id=verdict.pillar_id,
        pillar_name=verdict.pillar_name,
        headline=verdict.headline,
        angle=verdict.angle,
        evidence=verdict.evidence,
        evidence_field=cast(LeadEvidenceField | None, verdict.evidence_field),
        confidence=float(verdict.confidence),
        reason=verdict.reason,
    )


__all__ = ["verdict_out"]
