"""模型厂商预设。

只收录 OpenAI-compatible 端点。它们共享同一套 ``/chat/completions`` 与
``/embeddings`` 协议，因此 ``llm/factory.py``（chat）与 ``llm/embedding.py``
可以直接对接；接入
Anthropic/Gemini 原生协议是后续独立适配器的事，不塞进这张表假装兼容。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ProviderPreset:
    key: str
    label: str
    base_url: str | None
    requires_base_url: bool = False


PRESETS: dict[str, ProviderPreset] = {
    "openai": ProviderPreset("openai", "OpenAI", "https://api.openai.com/v1"),
    "dashscope": ProviderPreset(
        "dashscope", "阿里云百炼 / DashScope", "https://dashscope.aliyuncs.com/compatible-mode/v1"
    ),
    "deepseek": ProviderPreset("deepseek", "DeepSeek", "https://api.deepseek.com/v1"),
    "moonshot": ProviderPreset("moonshot", "Moonshot / Kimi", "https://api.moonshot.cn/v1"),
    "zhipu": ProviderPreset(
        "zhipu", "智谱 GLM", "https://open.bigmodel.cn/api/paas/v4"
    ),
    "siliconflow": ProviderPreset(
        "siliconflow", "硅基流动", "https://api.siliconflow.cn/v1"
    ),
    "openrouter": ProviderPreset(
        "openrouter", "OpenRouter", "https://openrouter.ai/api/v1"
    ),
    "custom": ProviderPreset("custom", "自定义 OpenAI 兼容端点", None, True),
}


def get_preset(key: str) -> ProviderPreset | None:
    return PRESETS.get(key.strip().lower())


def public_presets() -> list[dict[str, object]]:
    return [
        {
            "key": item.key,
            "label": item.label,
            "base_url": item.base_url,
            "requires_base_url": item.requires_base_url,
        }
        for item in PRESETS.values()
    ]


__all__ = ["PRESETS", "ProviderPreset", "get_preset", "public_presets"]
