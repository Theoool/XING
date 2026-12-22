"""输出契约的静态校验。

这一组测的不是业务逻辑，是「stub 按 schema 合成的响应能过真正的校验器」。

旧实现维护两份表达（Pydantic 模型 + 手工形状镜像），两份手写就会漂；
图栈改成 ``with_structured_output`` 后只剩 Pydantic 一份真相，stub 直接按
``model_json_schema()`` 合成。这里逐对验「合成 → 校验」不会在运行期才炸。
"""

from __future__ import annotations

import pytest
from pydantic import BaseModel

from xing.core.errors import NonRetryableError
from xing.llm.ledger import InvalidOutput
from xing.llm.stub import synthesize
from xing.schemas.brief import BriefDoc
from xing.schemas.deepener import DeepenResult, SearchPlan
from xing.schemas.expander import GroundedCandidates, OpinionPlan, StanceSet
from xing.schemas.opinion import OpinionVerdicts
from xing.schemas.review import ReviewVerdict

MODELS: tuple[type[BaseModel], ...] = (
    ReviewVerdict,
    SearchPlan,
    DeepenResult,
    OpinionPlan,
    StanceSet,
    GroundedCandidates,
    OpinionVerdicts,
    BriefDoc,
)


@pytest.mark.parametrize("model_cls", MODELS)
def test_stub_schema_synthesizes_a_valid_model(model_cls: type[BaseModel]) -> None:
    schema = model_cls.model_json_schema()
    payload = synthesize(schema, schema.get("$defs") or {})
    assert model_cls.model_validate(payload) is not None


def test_invalid_output_is_not_retryable() -> None:
    assert issubclass(InvalidOutput, NonRetryableError)
    assert InvalidOutput.code == "INVALID_OUTPUT"
