"""输出契约的静态校验。

这一组测的不是业务逻辑，是「契约的两种表达没有漂移」：

- ``schemas.XxxModel`` 是真正的校验器；
- ``schemas.XXX_SHAPE`` 是给 stub provider 合成响应用的形状镜像。

两份东西手写就会漂。漂了的后果很隐蔽：stub 合成的 JSON 过不了校验，
于是所有用 stub 的端到端测试都会走 repair 分支 —— 测试仍然是绿的，
但它们测的已经是修复路径，不是主路径。所以这里逐对验。
"""

from __future__ import annotations

import pytest

from xing.core.errors import NonRetryableError
from xing.llm.ledger import InvalidOutput
from xing.llm.provider import fill
from xing.llm.schemas import CONTRACTS


@pytest.mark.parametrize(("model_cls", "shape"), CONTRACTS)
def test_stub_shape_satisfies_the_model(model_cls, shape):
    payload = fill(shape)
    parsed = model_cls.model_validate(payload)
    assert parsed is not None


def test_invalid_output_is_not_retryable():
    assert issubclass(InvalidOutput, NonRetryableError)
    assert InvalidOutput.code == "INVALID_OUTPUT"
