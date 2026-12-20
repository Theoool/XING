"""结构化输出：三级降级、重试一次、output_mode 记账（规范 §5 / §15）。

全部走 ``StubChatModel``，**禁网络**：它按 JSON Schema 合成合法 payload，
所以「模型答错」这件事只能靠 ``script`` 脚本化 —— 这正好让每条降级/重试
路径都是确定的。
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import pytest
from langchain_core.callbacks import AsyncCallbackHandler
from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel, Field

from xing.llm import capabilities
from xing.llm.factory import ModelSpec, chat_model
from xing.llm.ledger import InvalidOutput
from xing.llm.structured import structured
from xing.llm.stub import StubChatModel
from xing.models.runtime import LlmPurpose

STUB_SPEC = ModelSpec(
    provider="stub",
    base_url="",
    api_key="",
    fast_model="stub-1",
    smart_model="stub-1",
    max_output_tokens=2048,
)


class Answer(BaseModel):
    answer: str = Field(description="一句话回答", min_length=1, max_length=200)
    confidence: float = Field(description="把握程度", ge=0, le=1)


class Capture(AsyncCallbackHandler):
    """只收 metadata 的回调：断言记账标签，不做别的。"""

    def __init__(self) -> None:
        self.metas: list[dict[str, Any]] = []

    async def on_chat_model_start(
        self,
        serialized: dict[str, Any],
        messages: Any,
        *,
        run_id: UUID,
        metadata: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        self.metas.append(dict(metadata or {}))


def _chat(**kwargs: Any) -> Any:
    return chat_model(STUB_SPEC, purpose=LlmPurpose.SELF_CHECK, **kwargs)


@pytest.fixture(autouse=True)
def _fresh_capabilities() -> Any:
    capabilities.forget_degraded()
    yield
    capabilities.forget_degraded()


async def test_structured_returns_schema_instance_and_records_labels() -> None:
    chat = _chat()
    llm = structured(chat, Answer)
    capture = Capture()
    out = await llm.ainvoke("问题：今年 AI 最大的变化是什么？", config={"callbacks": [capture]})

    assert isinstance(out, Answer)
    assert 0.0 <= out.confidence <= 1.0
    assert capture.metas, "结构化调用没有触发 chat model 回调"
    meta = capture.metas[0]
    assert meta["xing_output_mode"] == "json_schema"
    assert meta["xing_schema_id"] == "Answer"
    assert meta["xing_schema_hash"]
    assert meta["xing_purpose"] == LlmPurpose.SELF_CHECK
    assert meta["xing_model"] == "stub-1"
    assert meta["xing_billing_mode"] == "PLATFORM"


async def test_json_mode_also_works_and_is_labelled() -> None:
    chat = _chat()
    llm = structured(chat, Answer, mode="json_mode")
    capture = Capture()
    out = await llm.ainvoke("随便问点什么", config={"callbacks": [capture]})
    assert isinstance(out, Answer)
    assert capture.metas[0]["xing_output_mode"] == "json_mode"


async def test_invalid_output_retries_once_then_raises() -> None:
    # 两次都给空对象：缺必填字段 → 两次都不合 schema
    stub = StubChatModel(script=["{}", "{}"])
    llm = structured(stub, Answer)
    with pytest.raises(InvalidOutput) as exc:
        await llm.ainvoke("问题")
    assert exc.value.code == "INVALID_OUTPUT"


async def test_invalid_output_recovers_on_retry() -> None:
    stub = StubChatModel(script=["{}", '{"answer": "修好了", "confidence": 0.5}'])
    llm = structured(stub, Answer)
    out = await llm.ainvoke("问题")
    assert out.answer == "修好了"
    assert out.confidence == 0.5
    assert stub.script == [], "重试用掉的脚本条目应当恰好两条"


class _NoJsonSchemaModel(BaseChatModel):
    """模拟「网关不支持 response_format=json_schema」：只在那一档上 400。"""

    model_name: str = "gateway-model"

    @property
    def _llm_type(self) -> str:
        return "xing-stub"

    def with_structured_output(
        self, schema: Any = None, *, method: str = "json_schema", **kwargs: Any
    ) -> Any:
        if method == "json_schema":
            raise _BadRequest("response_format json_schema is not supported by this gateway")
        return StubChatModel().with_structured_output(schema, method=method, **kwargs)

    def _generate(self, *args: Any, **kwargs: Any) -> Any:  # pragma: no cover - 不会被调到
        raise AssertionError("不应直接调用 _generate")


class _BadRequest(Exception):
    status_code = 400


async def test_unsupported_mode_falls_back_to_next_and_is_remembered() -> None:
    model = _NoJsonSchemaModel()
    llm = structured(model, Answer)
    out = await llm.ainvoke("问题")
    assert isinstance(out, Answer)
    # 降级被记住：同一 (provider, model) 下次直接跳过 json_schema
    assert "json_schema" not in capabilities.modes_for("stub", "gateway-model")
    assert capabilities.modes_for("stub", "gateway-model")[0] == "function_calling"


def test_unknown_provider_starts_from_function_calling() -> None:
    modes = capabilities.modes_for("some-compatible-gateway", "m")
    assert modes == ("function_calling", "json_mode")
    assert capabilities.capabilities_for("openai").json_schema is True
    assert capabilities.capabilities_for("dashscope").modes()[0] == "function_calling"


def test_rate_limit_is_not_a_capability_problem() -> None:
    class _TooMany(Exception):
        status_code = 429

    limited = _TooMany("response_format unsupported")
    assert capabilities.is_mode_unsupported(limited, "json_schema") is False
    rejected = _BadRequest("tools not supported")
    assert capabilities.is_mode_unsupported(rejected, "function_calling") is True
