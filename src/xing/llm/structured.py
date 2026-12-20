"""结构化输出：``with_structured_output`` + 三级降级 + ``output_mode`` 记账（规范 §5）。

调用方只写一行：

    llm = structured(runtime.context.model("self_check"), OpinionVerdicts, prompt=PROMPT)
    verdicts = await llm.ainvoke(await PROMPT.ainvoke({...}))

下面三件事都在 ``Structured.ainvoke`` 里，调用点不需要知道：

1. **降级链**：``json_schema`` → ``function_calling`` → ``json_mode``，按
   ``llm/capabilities`` 的能力表走；被网关明确拒过的档位记进进程内缓存。
2. **重试一次**：模型输出不合 schema（校验失败）时用同一档再问一次，
   两次都不合 → :class:`~xing.llm.ledger.InvalidOutput`（不可重试）。
3. **记账标签**：这次实际命中的档位 + schema 指纹 + prompt 版本写进 config 的
   metadata，``LedgerCallback`` 据此写 ``llm_calls.output_mode`` 等列。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from typing import Any, cast

from langchain_core.exceptions import OutputParserException
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.prompt_values import PromptValue
from langchain_core.runnables import Runnable, RunnableConfig
from pydantic import BaseModel, ValidationError

from xing.llm import capabilities
from xing.llm.capabilities import JSON_MODE
from xing.llm.factory import ChatModel
from xing.llm.ledger import InvalidOutput

#: 输出不合 schema 时框架重试的次数（规范 §5：「框架重试一次」）。
RETRIES = 1

#: 这些异常说明「模型答错了」（换一次调用可能对），而不是「链路坏了」。
_BAD_OUTPUT: tuple[type[Exception], ...] = (
    ValidationError,
    OutputParserException,
    json.JSONDecodeError,
)


class UnsupportedOutputMode(RuntimeError):
    """网关不接受这种结构化方式。由 :func:`structured` 捕获并降级到下一档。"""

    def __init__(self, mode: str, provider: str = "") -> None:
        super().__init__(f"provider {provider or '?'} 不支持结构化方式 {mode}")
        self.mode = mode


class Structured(Runnable[Any, Any]):
    """``with_structured_output`` 的可降级包装。一次调用 = 一次真实模型调用。"""

    def __init__(
        self,
        llm: BaseChatModel,
        schema: type[BaseModel],
        *,
        provider: str,
        model: str,
        base_metadata: dict[str, object] | None = None,
        mode: str | None = None,
        prompt: object | None = None,
        include_raw: bool = False,
    ) -> None:
        self._llm = llm
        self._schema = schema
        self._provider = provider
        self._model = model
        self._base_metadata = dict(base_metadata or {})
        self._mode = mode
        self._include_raw = include_raw
        prompt_id = getattr(prompt, "prompt_id", None)
        prompt_version = getattr(prompt, "version", None)
        if isinstance(prompt_id, str) and prompt_id:
            self._base_metadata["xing_prompt_id"] = prompt_id
        if isinstance(prompt_version, str) and prompt_version:
            self._base_metadata["xing_prompt_version"] = prompt_version
        self._schema_hash = _schema_hash(schema)

    # ------------------------------------------------------------ 降级链
    def _modes(self) -> tuple[str, ...]:
        chain = capabilities.modes_for(self._provider, self._model)
        if self._mode is None:
            return chain
        rest = tuple(item for item in chain if item != self._mode)
        return (self._mode, *rest)

    def _labels(self, method: str) -> dict[str, object]:
        labels = dict(self._base_metadata)
        labels.update(
            {
                "xing_output_mode": method,
                "xing_schema_id": self._schema.__name__,
                "xing_schema_hash": self._schema_hash,
            }
        )
        return labels

    # ------------------------------------------------------------ 调用
    async def _run_once(self, method: str, payload: Any, config: RunnableConfig | None) -> Any:
        request = _with_schema_instructions(method, payload, self._schema)
        call_config = _with_metadata(config, self._labels(method))
        try:
            runnable = self._llm.with_structured_output(
                self._schema, method=method, include_raw=self._include_raw
            )
            return await runnable.ainvoke(request, config=call_config)
        except Exception as exc:
            if capabilities.is_mode_unsupported(exc, method):
                capabilities.remember_unsupported(self._provider, self._model, method)
                raise UnsupportedOutputMode(method, self._provider) from exc
            raise

    async def ainvoke(
        self,
        input: Any,
        config: RunnableConfig | None = None,
        **kwargs: Any,
    ) -> Any:
        modes = self._modes()
        last_error: Exception | None = None
        for _attempt in range(RETRIES + 1):
            bad_output = False
            for method in modes:
                try:
                    return await self._run_once(method, input, config)
                except UnsupportedOutputMode:
                    continue
                except _BAD_OUTPUT as exc:
                    last_error = exc
                    bad_output = True
                    break
            if not bad_output:
                raise InvalidOutput(
                    f"provider {self._provider} 没有可用的结构化输出方式（{', '.join(modes)}）"
                )
        raise InvalidOutput(
            f"模型输出不合 schema {self._schema.__name__}，重试 {RETRIES} 次仍失败：{last_error}"
        )

    def invoke(
        self,
        input: Any,
        config: RunnableConfig | None = None,
        **kwargs: Any,
    ) -> Any:
        return asyncio.run(self.ainvoke(input, config, **kwargs))


def structured[ModelT: BaseModel](
    llm: ChatModel | BaseChatModel,
    schema: type[ModelT],
    *,
    mode: str | None = None,
    prompt: object | None = None,
    include_raw: bool = False,
) -> Structured:
    """把模型句柄包成「一定拿到 ``schema`` 实例」的可调用对象。

    ``mode`` 只在明确想指定首选档位时传（例如评测对比）；缺省按能力表走。
    ``prompt`` 传提示词对象（带 ``prompt_id`` / ``version``），它的版本会被
    记进 ``llm_calls.prompt_id/prompt_version``。
    """
    if isinstance(llm, ChatModel):
        return Structured(
            llm.llm,
            schema,
            provider=llm.provider,
            model=llm.model,
            base_metadata=llm.metadata(),
            mode=mode,
            prompt=prompt,
            include_raw=include_raw,
        )
    base = _unwrap(llm)
    return Structured(
        base,
        schema,
        provider=_provider_of(base),
        model=_model_of(base),
        mode=mode,
        prompt=prompt,
        include_raw=include_raw,
    )


def _unwrap(llm: Any) -> BaseChatModel:
    """``model.with_config(...)`` / ``.bind(...)`` 返回的是 RunnableBinding，剥到模型本体。"""
    current = llm
    while not isinstance(current, BaseChatModel) and hasattr(current, "bound"):
        current = current.bound
    return cast(BaseChatModel, current)


def _provider_of(llm: BaseChatModel) -> str:
    kind = str(getattr(llm, "_llm_type", "") or "")
    if kind.startswith("xing-stub"):
        return "stub"
    if kind.startswith("openai"):
        return "openai"
    return kind or "unknown"


def _model_of(llm: BaseChatModel) -> str:
    return str(getattr(llm, "model_name", "") or getattr(llm, "model", "") or "")


def _schema_hash(schema: type[BaseModel]) -> str:
    body = json.dumps(schema.model_json_schema(), sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()[:16]


def _with_metadata(config: RunnableConfig | None, extra: dict[str, object]) -> RunnableConfig:
    merged: dict[str, Any] = dict(config or {})
    metadata = dict(merged.get("metadata") or {})
    metadata.update(extra)
    merged["metadata"] = metadata
    return cast(RunnableConfig, merged)


def _with_schema_instructions(method: str, payload: Any, schema: type[BaseModel]) -> Any:
    """``json_mode`` 没有 schema 约束可用，只能把 JSON Schema 写进系统消息。

    这是框架层的兜底，不是业务 prompt —— 提示词里仍然不写任何 JSON 示例（规范 §6）。
    """
    if method != JSON_MODE:
        return payload
    instruction = SystemMessage(
        content=(
            "只输出一个 JSON 对象，不要解释，也不要 Markdown 代码围栏。"
            "字段与类型必须完全符合下面的 JSON Schema：\n"
            + json.dumps(schema.model_json_schema(), ensure_ascii=False)
        )
    )
    if isinstance(payload, str):
        return [instruction, HumanMessage(content=payload)]
    if isinstance(payload, PromptValue):
        return [instruction, *payload.to_messages()]
    if isinstance(payload, list):
        return [instruction, *payload]
    return payload


__all__ = ["RETRIES", "Structured", "UnsupportedOutputMode", "structured"]
