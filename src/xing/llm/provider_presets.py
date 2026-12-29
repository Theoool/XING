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


#: 官方域名后缀。部分网络里 DNS 会把官方域名解析到保留段（如代理的
#: 198.18.0.0/15），SSRF 校验会把它当内网拒绝；来自这些后缀的 Base URL
#: 按「已知官方地址」放行。只列厂商自己的域，不含用户可自填的域名。
TRUSTED_HOST_SUFFIXES: tuple[str, ...] = (".aliyuncs.com",)


def get_preset(key: str) -> ProviderPreset | None:
    return PRESETS.get(key.strip().lower())


def is_trusted_host(host: str | None) -> bool:
    name = (host or "").strip().lower().rstrip(".")
    if not name:
        return False
    return any(
        name == suffix.lstrip(".") or name.endswith(suffix)
        for suffix in TRUSTED_HOST_SUFFIXES
    )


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


__all__ = [
    "PRESETS",
    "TRUSTED_HOST_SUFFIXES",
    "ProviderPreset",
    "get_preset",
    "is_trusted_host",
    "public_presets",
]
