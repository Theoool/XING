"""配图 Agent 的结构化契约。"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class PlannedSlot(BaseModel):
    role: Literal["COVER", "INLINE"]
    anchor_segment_index: int | None = None
    anchor_segment_hash: str | None = None
    purpose: str = Field(min_length=1, max_length=500)
    #: 搜图/视觉复核用的单主体描述，例如「铸铁锅里的红烧肉」。
    search_brief: str = Field(default="", max_length=300)
    #: AI 生图用的完整理想画面。
    visual_brief: str = Field(min_length=1, max_length=800)
    search_queries: list[str] = Field(min_length=1, max_length=4)
    aspect_ratio: Literal["2.35:1", "16:9", "4:3", "1:1"] = "16:9"
    caption_hint: str | None = Field(default=None, max_length=200)
    alt_hint: str = Field(default="", max_length=300)


class IllustrationPlan(BaseModel):
    slots: list[PlannedSlot] = Field(min_length=1, max_length=5)
    why_cover: str = Field(default="", max_length=500)
    style_notes: str = Field(default="", max_length=500)


class SlotDecision(BaseModel):
    action: Literal["USE_LIBRARY", "USE_WEB", "GENERATE", "SKIP"]
    asset_id: str | None = None
    web_index: int | None = None
    generation_prompt: str | None = Field(default=None, max_length=1200)
    score: float = Field(default=0.0, ge=0, le=1)
    reason: str = Field(default="", max_length=800)
    license_ok: bool = True
    attribution_text: str | None = Field(default=None, max_length=300)


ILLUSTRATION_PLAN_SHAPE: dict[str, Any] = {
    "slots": [
        {
            "role": "enum:COVER|INLINE",
            "anchor_segment_index": "int",
            "anchor_segment_hash": "str",
            "purpose": "str",
            "search_brief": "str",
            "visual_brief": "str",
            "search_queries": ["str"],
            "aspect_ratio": "enum:2.35:1|16:9|4:3|1:1",
            "caption_hint": "str",
            "alt_hint": "str",
        }
    ],
    "why_cover": "str",
    "style_notes": "str",
}

SLOT_DECISION_SHAPE: dict[str, Any] = {
    "action": "enum:USE_LIBRARY|USE_WEB|GENERATE|SKIP",
    "asset_id": "str",
    "web_index": "int",
    "generation_prompt": "str",
    "score": "float",
    "reason": "str",
    "license_ok": "bool",
    "attribution_text": "str",
}


__all__ = [
    "ILLUSTRATION_PLAN_SHAPE",
    "SLOT_DECISION_SHAPE",
    "IllustrationPlan",
    "PlannedSlot",
    "SlotDecision",
]
