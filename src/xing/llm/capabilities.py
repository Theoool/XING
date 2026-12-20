"""provider 能力表：结构化输出三级降级链的唯一知识来源。

``structured()`` 的降级顺序不是猜的，而是按 (provider, model) 查这张表：

    json_schema（strict）→ function_calling → json_mode

两件事决定了它必须是代码里的常量，而不是写死在调用点：

1. **能力是网关的属性，不是模型的属性。** 同一个 qwen 模型，在 DashScope
   兼容模式上没有 ``response_format=json_schema``，换一个自建网关可能就有。
   所以表的键是 provider（= ``model_connections.provider``）。
2. **表会过时。** 网关今天加了 strict 支持，代码里的「不支持」第二天就错了。
   所以真正被网关拒过一次的档位会记进进程内缓存 ``_DEGRADED``，后续调用
   直接跳过它 —— 不必每次都拿一次 400 去试探。进程重启后重新试探，代价一次。
"""

from __future__ import annotations

from dataclasses import dataclass

#: 三个结构化档位 + 纯文本。写进 ``llm_calls.output_mode`` 的就是这四个值。
JSON_SCHEMA = "json_schema"
FUNCTION_CALLING = "function_calling"
JSON_MODE = "json_mode"
TEXT = "text"

#: 降级方向：从最强约束到最弱约束。
MODE_ORDER: tuple[str, ...] = (JSON_SCHEMA, FUNCTION_CALLING, JSON_MODE)

#: 写进 ``llm_calls.output_mode`` 的合法取值（数据库 CHECK 也认这四个）。
OUTPUT_MODES: tuple[str, ...] = (JSON_SCHEMA, FUNCTION_CALLING, JSON_MODE, TEXT)


@dataclass(frozen=True, slots=True)
class ProviderCapabilities:
    """一个 provider 能支持的结构化方式。默认保守：只当真支持才写 True。"""

    json_schema: bool = False
    function_calling: bool = True
    json_mode: bool = True
    tools: bool = False

    def supports(self, mode: str) -> bool:
        if mode == JSON_SCHEMA:
            return self.json_schema
        if mode == FUNCTION_CALLING:
            return self.function_calling
        if mode == JSON_MODE:
            return self.json_mode
        return mode == TEXT

    def modes(self) -> tuple[str, ...]:
        """本 provider 支持的降级链（强约束在前）。"""
        return tuple(mode for mode in MODE_ORDER if self.supports(mode))


#: 未知 provider 用 DEFAULT：function_calling + json_mode。
#: OpenAI 兼容网关几乎都支持 tools（function calling），但不一定支持 strict
#: json_schema —— 保守从第二档起步，而不是先撞一次 400。
DEFAULT_CAPABILITIES = ProviderCapabilities(
    json_schema=False, function_calling=True, json_mode=True, tools=False
)

CAPABILITIES: dict[str, ProviderCapabilities] = {
    # 官方 OpenAI（gpt-4o 及以后）支持结构化输出 strict。
    "openai": ProviderCapabilities(
        json_schema=True, function_calling=True, json_mode=True, tools=True
    ),
    # DashScope 兼容模式：tools 可用；response_format 只到 json_object，没有 strict。
    "dashscope": ProviderCapabilities(
        json_schema=False, function_calling=True, json_mode=True, tools=True
    ),
    # DeepSeek：function calling 可用，没有 json_schema。
    "deepseek": ProviderCapabilities(
        json_schema=False, function_calling=True, json_mode=True, tools=True
    ),
    # 离线确定性模型：三档全支持，测试才能覆盖每一条降级路径。
    "stub": ProviderCapabilities(
        json_schema=True, function_calling=True, json_mode=True, tools=True
    ),
}

#: (provider, model) → 已确认不支持的档位。进程内有效。
_DEGRADED: dict[tuple[str, str], set[str]] = {}


def capabilities_for(provider: str) -> ProviderCapabilities:
    return CAPABILITIES.get((provider or "").strip().lower(), DEFAULT_CAPABILITIES)


def modes_for(provider: str, model: str = "") -> tuple[str, ...]:
    """按能力表 + 运行时实测结果，给出这次调用可走的档位顺序。"""
    banned: set[str] = _DEGRADED.get((provider.lower(), model), set())
    return tuple(mode for mode in capabilities_for(provider).modes() if mode not in banned)


def remember_unsupported(provider: str, model: str, mode: str) -> None:
    """网关明确拒了这一档：本进程内不再试它（规范 §5 的「能力降级」）。"""
    _DEGRADED.setdefault((provider.lower(), model), set()).add(mode)


def forget_degraded() -> None:
    """清空运行时降级缓存。测试与「网关升级后重新试探」用。"""
    _DEGRADED.clear()


#: 命中这些词才认为是「这种方式不被接受」，而不是「模型答错了」。
_UNSUPPORTED_MARKERS: tuple[str, ...] = (
    "response_format",
    "json_schema",
    "json_object",
    "tool_choice",
    "function_call",
    "tools",
    "unsupported",
    "not support",
    "not_supported",
)

#: 只有这些状态码才可能是「能力问题」。鉴权失败（401）与限流（429）不是。
_UNSUPPORTED_STATUS: frozenset[int] = frozenset({400, 404, 422})


def is_mode_unsupported(exc: BaseException, mode: str) -> bool:
    """这次失败是「网关不接受这种结构化方式」吗？

    分不清这两种情况，降级链就两种坏法：要么把 401 当能力问题悄悄降级
    （真问题被盖住），要么把不支持的 400 原样抛出（整条链白配）。
    """
    status = getattr(exc, "status_code", None)
    if status is None:
        response = getattr(exc, "response", None)
        status = getattr(response, "status_code", None)
    if not isinstance(status, int) or status not in _UNSUPPORTED_STATUS:
        return False
    message = str(exc).lower()
    if mode in message:
        return True
    return any(marker in message for marker in _UNSUPPORTED_MARKERS)


__all__ = [
    "CAPABILITIES",
    "DEFAULT_CAPABILITIES",
    "FUNCTION_CALLING",
    "JSON_MODE",
    "JSON_SCHEMA",
    "MODE_ORDER",
    "OUTPUT_MODES",
    "TEXT",
    "ProviderCapabilities",
    "capabilities_for",
    "forget_degraded",
    "is_mode_unsupported",
    "modes_for",
    "remember_unsupported",
]
