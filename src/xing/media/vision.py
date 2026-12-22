"""视觉复核：让多模态模型真的看图，而不是只看标题。

图片以 base64 data URL 发送，避免把本地 MinIO 地址暴露给外部模型。
视觉结果只存结构化 JSON，不存图片副本。
"""

from __future__ import annotations

import base64
from dataclasses import dataclass, field
from typing import Any

import httpx
from pydantic import BaseModel, Field, ValidationError, field_validator

from xing.core.config import settings
from xing.media.base import MediaError
from xing.prompts.vision import SYSTEM_PROMPT as _SYSTEM

_ASSESSMENT_TOOL = "assess_image"


class VisionAssessment(BaseModel):
    """视觉模型的输出契约（字段描述就是给模型的说明）。"""

    caption: str = Field(default="", description="中文一句话描述画面")
    scene: str = Field(default="", description="主体 + 环境 + 光线")
    matches_brief: float = Field(
        default=0.35,
        description="0~1 的匹配度：主体、场景、情绪三者都对上才给 0.8 以上",
    )
    people_count: int = Field(default=0, description="画面中的人数")
    text_in_image: bool = Field(default=False, description="画面中是否有文字")
    watermark: bool = Field(default=False, description="是否有水印")
    safety: str = Field(default="UNKNOWN", description="PASS / REVIEW / BLOCK")
    composition: str = Field(default="", description="构图是否适合横版/留白")
    reason: str = Field(default="", description="为什么适合/不适合这个槽位")

    @field_validator("matches_brief", mode="before")
    @classmethod
    def _normalize_match(cls, value: object) -> float:
        return _clamp(value)

    @field_validator("people_count", mode="before")
    @classmethod
    def _normalize_people(cls, value: object) -> int:
        return _int(value)

    @field_validator("safety", mode="before")
    @classmethod
    def _normalize_safety(cls, value: object) -> str:
        return _safety(value)


@dataclass(slots=True)
class VisionResult:
    caption: str
    scene: str
    matches_brief: float
    people_count: int
    text_in_image: bool
    watermark: bool
    safety: str
    composition: str
    reason: str
    model: str
    raw: dict[str, object] = field(default_factory=dict)

    def to_json(self) -> dict[str, object]:
        return {
            "caption": self.caption,
            "scene": self.scene,
            "matches_brief": self.matches_brief,
            "people_count": self.people_count,
            "text_in_image": self.text_in_image,
            "watermark": self.watermark,
            "safety": self.safety,
            "composition": self.composition,
            "reason": self.reason,
            "model": self.model,
        }

    @classmethod
    def from_json(cls, payload: dict[str, object] | None) -> VisionResult | None:
        if not payload:
            return None
        return cls(
            caption=str(payload.get("caption") or ""),
            scene=str(payload.get("scene") or ""),
            matches_brief=_clamp(payload.get("matches_brief")),
            people_count=_int(payload.get("people_count")),
            text_in_image=bool(payload.get("text_in_image")),
            watermark=bool(payload.get("watermark")),
            safety=_safety(payload.get("safety")),
            composition=str(payload.get("composition") or ""),
            reason=str(payload.get("reason") or ""),
            model=str(payload.get("model") or ""),
            raw={},
        )


async def inspect_image(
    data: bytes,
    mime: str,
    *,
    brief: str,
    caption_hint: str | None = None,
) -> VisionResult:
    if not settings.vision_enabled or not settings.openai_api_key:
        raise MediaError("视觉复核未启用")
    if not data:
        raise MediaError("图片为空")

    encoded = base64.b64encode(data).decode("ascii")
    data_url = f"data:{mime or 'image/jpeg'};base64,{encoded}"
    prompt = f"槽位要求：{brief.strip()[:800]}"
    if caption_hint:
        prompt += f"\n候选标题：{caption_hint[:120]}"
    payload: dict[str, Any] = {
        "model": settings.vision_model,
        "enable_thinking": False,
        "messages": [
            {"role": "system", "content": _SYSTEM},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": data_url}},
                ],
            },
        ],
        "tools": [
            {
                "type": "function",
                "function": {
                    "name": _ASSESSMENT_TOOL,
                    "description": "提交配图评估结果",
                    "parameters": VisionAssessment.model_json_schema(),
                },
            }
        ],
        "tool_choice": {
            "type": "function",
            "function": {"name": _ASSESSMENT_TOOL},
        },
        "max_tokens": settings.vision_max_tokens,
    }
    try:
        async with httpx.AsyncClient(timeout=settings.vision_timeout) as client:
            response = await client.post(
                f"{settings.openai_base_url.rstrip('/')}/chat/completions",
                headers={
                    "Authorization": f"Bearer {settings.openai_api_key}",
                    "Content-Type": "application/json",
                },
                json=payload,
            )
    except httpx.HTTPError as exc:
        raise MediaError(f"视觉复核请求失败：{exc}") from exc

    if response.status_code >= 400:
        raise MediaError(
            f"视觉复核失败：HTTP {response.status_code} {response.text[:300]}"
        )
    try:
        body = response.json()
        message = body["choices"][0]["message"]
        if not isinstance(message, dict):
            raise TypeError("message 不是对象")
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise MediaError("视觉复核返回格式异常") from exc

    assessment = _parse_assessment(message)
    if assessment is None:
        return VisionResult(
            caption="",
            scene="",
            matches_brief=0.35,
            people_count=0,
            text_in_image=False,
            watermark=False,
            safety="UNKNOWN",
            composition="",
            reason="视觉模型没有返回可解析的结构化结果",
            model=settings.vision_model,
            raw={"content": str(message.get("content") or "")[:500]},
        )
    return VisionResult(
        caption=assessment.caption.strip()[:500],
        scene=assessment.scene.strip()[:500],
        matches_brief=assessment.matches_brief,
        people_count=assessment.people_count,
        text_in_image=assessment.text_in_image,
        watermark=assessment.watermark,
        safety=assessment.safety,
        composition=assessment.composition.strip()[:300],
        reason=assessment.reason.strip()[:800],
        model=settings.vision_model,
        raw=assessment.model_dump(mode="json"),
    )


def _parse_assessment(message: dict[str, Any]) -> VisionAssessment | None:
    """从工具调用参数（或兼容网关返回的 JSON content）解析结构化评估。"""
    calls = message.get("tool_calls")
    if isinstance(calls, list):
        for call in calls:
            if not isinstance(call, dict):
                continue
            function = call.get("function")
            if not isinstance(function, dict):
                continue
            arguments = function.get("arguments")
            try:
                if isinstance(arguments, str):
                    return VisionAssessment.model_validate_json(arguments)
                if isinstance(arguments, dict):
                    return VisionAssessment.model_validate(arguments)
            except (ValidationError, ValueError):
                continue
    content = message.get("content")
    if isinstance(content, str) and content.strip():
        try:
            return VisionAssessment.model_validate_json(content)
        except (ValidationError, ValueError):
            return None
    return None


def _clamp(value: object) -> float:
    try:
        number = float(str(value))
    except (TypeError, ValueError):
        return 0.35
    return round(max(0.0, min(number, 1.0)), 4)


def _int(value: object) -> int:
    try:
        return max(0, int(str(value)))
    except (TypeError, ValueError):
        return 0


def match_score(vision: VisionResult | None) -> float:
    return vision.matches_brief if vision is not None else 0.0


def _safety(value: object) -> str:
    text = str(value or "").upper()
    return text if text in {"PASS", "REVIEW", "BLOCK", "UNKNOWN"} else "UNKNOWN"


__all__ = ["VisionAssessment", "VisionResult", "inspect_image", "match_score"]
