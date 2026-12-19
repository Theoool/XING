"""Illustration visual presets used by planning, selection and generation.

``style_key`` existed on illustration slots from the first migration but never
changed a prompt. Keep the mapping pure and small so the same key means the same
visual language in planning, stock selection and AI generation.
"""

from __future__ import annotations

DEFAULT_STYLE_KEY = "editorial_film"

_PRESETS: dict[str, str] = {
    "editorial_film": (
        "纪实编辑摄影，自然光，低饱和胶片色，真实生活细节，轻微颗粒；"
        "避免棚拍感、商业图库摆拍和夸张特效"
    ),
    "documentary": (
        "纪实摄影，真实环境与自然光，抓拍感，低饱和，保留生活里的不完美"
    ),
    "illustration": (
        "克制的编辑手绘插画，纸张肌理，有限色板，大面积留白，不做儿童卡通"
    ),
    "minimal_graphic": (
        "极简编辑图形，几何构成，有限色板，强留白，适合长文内嵌"
    ),
    "warm_life": (
        "温暖生活摄影，柔和自然光，真实材质与手部细节，色彩克制不过度滤镜"
    ),
}


def normalize_style_key(style_key: str | None) -> str:
    key = (style_key or "").strip().lower()
    return key if key in _PRESETS else DEFAULT_STYLE_KEY


def style_prompt(style_key: str | None) -> str:
    key = normalize_style_key(style_key)
    return f"【统一画面风格：{key}】{_PRESETS[key]}"


def with_style_prompt(style_key: str | None, prompt: str) -> str:
    body = (prompt or "").strip()
    preset = style_prompt(style_key)
    return f"{preset}\n{body}" if body else preset


__all__ = [
    "DEFAULT_STYLE_KEY",
    "normalize_style_key",
    "style_prompt",
    "with_style_prompt",
]
