"""视觉复核：让多模态模型真的看图，而不是只看标题。

图片以 base64 data URL 发送，避免把本地 MinIO 地址暴露给外部模型。
视觉结果只存结构化 JSON，不存图片副本。
"""

from __future__ import annotations

import base64
import json
import re
from dataclasses import dataclass, field

import httpx

from xing.core.config import settings
from xing.media.base import MediaError

_SYSTEM = """你是微信公众号的配图编辑。看这张图，判断它是否适合作为下面槽位的配图。

只输出一个 JSON 对象，不要 Markdown 代码块：
{
  "caption": "中文一句话描述画面",
  "scene": "主体 + 环境 + 光线",
  "matches_brief": 0.0,
  "people_count": 0,
  "text_in_image": false,
  "watermark": false,
  "safety": "PASS|REVIEW|BLOCK",
  "composition": "构图是否适合横版/留白",
  "reason": "为什么适合/不适合这个槽位"
}

matches_brief 是 0~1 的匹配度：主体、场景、情绪三者都对上才给 0.8 以上。
有文字水印、社交媒体截图、可识别人脸特写、品牌 logo、政治符号、暴力血腥时降低评分，
并在 safety 里标 REVIEW 或 BLOCK。"""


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
    payload = {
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
        content = body["choices"][0]["message"].get("content") or ""
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise MediaError("视觉复核返回格式异常") from exc

    parsed = _extract_json(str(content))
    if parsed is None:
        return VisionResult(
            caption="",
            scene="",
            matches_brief=0.35,
            people_count=0,
            text_in_image=False,
            watermark=False,
            safety="UNKNOWN",
            composition="",
            reason="视觉模型没有返回可解析的 JSON",
            model=settings.vision_model,
            raw={"content": str(content)[:500]},
        )
    return VisionResult(
        caption=str(parsed.get("caption") or "").strip()[:500],
        scene=str(parsed.get("scene") or "").strip()[:500],
        matches_brief=_clamp(parsed.get("matches_brief")),
        people_count=_int(parsed.get("people_count")),
        text_in_image=bool(parsed.get("text_in_image")),
        watermark=bool(parsed.get("watermark")),
        safety=_safety(parsed.get("safety")),
        composition=str(parsed.get("composition") or "").strip()[:300],
        reason=str(parsed.get("reason") or "").strip()[:800],
        model=settings.vision_model,
        raw=parsed,
    )


def _extract_json(text: str) -> dict[str, object] | None:
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        value = json.loads(cleaned[start : end + 1])
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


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


__all__ = ["VisionResult", "inspect_image", "match_score"]
