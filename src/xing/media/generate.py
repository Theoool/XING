"""AI 生图兜底（Qwen-Image）。

只有素材库和网络图都没有合适候选时才调用。生成的图同样走
``fetch_remote_image`` 下载、校验、去 EXIF、重编码，再入本地素材库。
"""

from __future__ import annotations

import httpx

from xing.core.config import settings
from xing.media.base import FetchedImage, MediaError
from xing.media.fetch import fetch_remote_image

_SIZE_BY_RATIO = {
    "2.35:1": "1920*817",
    "16:9": "1664*928",
    "4:3": "1472*1104",
    "1:1": "1328*1328",
}


async def generate_image(
    prompt: str,
    *,
    aspect_ratio: str = "16:9",
    negative_prompt: str | None = None,
    seed: int | None = None,
    timeout: float | None = None,
) -> FetchedImage:
    api_key = settings.image_api_key or settings.openai_api_key
    if not api_key:
        raise MediaError("IMAGE_API_KEY / OPENAI_API_KEY 未配置")

    size = _SIZE_BY_RATIO.get(aspect_ratio, "1664*928")
    payload = {
        "model": settings.image_model,
        "input": {"messages": [{"role": "user", "content": [{"text": prompt}]}]},
        "parameters": {
            "size": size,
            "n": 1,
            "negative_prompt": negative_prompt or settings.image_negative_prompt,
            "watermark": False,
            "prompt_extend": True,
            **({"seed": seed} if seed is not None else {}),
        },
    }
    try:
        async with httpx.AsyncClient(timeout=timeout or settings.image_timeout) as client:
            response = await client.post(
                settings.image_base_url,
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json=payload,
            )
    except httpx.HTTPError as exc:
        raise MediaError(f"AI 生图请求失败：{exc}") from exc

    if response.status_code >= 400:
        raise MediaError(
            f"AI 生图失败：HTTP {response.status_code} {response.text[:300]}"
        )
    try:
        body = response.json()
        content = body["output"]["choices"][0]["message"]["content"]
        image_url = next(item["image"] for item in content if item.get("type") == "image")
    except (KeyError, StopIteration, TypeError, ValueError) as exc:
        raise MediaError("AI 生图返回里没有图片 URL") from exc

    return await fetch_remote_image(image_url, timeout=120.0)


__all__ = ["generate_image"]
