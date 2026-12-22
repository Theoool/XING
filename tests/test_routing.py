"""调度决策的纯函数测试：选模型、失败分类、退避。

这些函数不碰数据库，也不调模型 —— 它们回答的是「调度凭什么做这个决定」，
是规格而不是集成行为，所以在没有容器的机器上也应该能跑。

真正需要数据库的部分（限流不消耗额度、优先级老化、并发消费）在
``tests/test_worker.py``，因为那几条只有实测才可信。
"""

from __future__ import annotations

from xing.core.config import settings
from xing.core.errors import NonRetryableError
from xing.models.runtime import LlmPurpose
from xing.worker import failures


def _spec(*, fast: str, smart: str):
    from xing.llm.factory import ModelSpec

    return ModelSpec(
        provider="openai",
        base_url="",
        api_key="k",
        fast_model=fast,
        smart_model=smart,
    )


def test_mechanical_purposes_use_the_cheap_tier():
    spec = _spec(fast="gpt-4o-mini", smart="gpt-4o")
    # 判断错一次代价是「产出废掉」的，走贵的那档
    assert spec.model_for(LlmPurpose.PLAN) == "gpt-4o"
    assert spec.model_for(LlmPurpose.GENERATE) == "gpt-4o"
    assert spec.model_for(LlmPurpose.REPAIR) == "gpt-4o"
    # 判断错一次代价是「多问一次」的，走便宜的那档
    assert spec.model_for(LlmPurpose.ANALYZE) == "gpt-4o-mini"
    assert spec.model_for(LlmPurpose.SELF_CHECK) == "gpt-4o-mini"
    assert spec.model_for(LlmPurpose.TOOL_DECISION) == "gpt-4o-mini"


def test_unknown_purpose_defaults_to_smart():
    """新加的用途不该在没人验证过的情况下悄悄降级。"""
    spec = _spec(fast="gpt-4o-mini", smart="gpt-4o")
    assert spec.model_for("brand_new_purpose") == "gpt-4o"


def test_escalate_moves_up_and_stops_at_the_top():
    spec = _spec(fast="gpt-4o-mini", smart="gpt-4o")
    assert spec.model_for(LlmPurpose.SELF_CHECK, escalate=1) == "gpt-4o"
    # 已经在最贵那档：再升也只是停在原处，不该报错或换到别的模型
    assert spec.model_for(LlmPurpose.PLAN, escalate=3) == "gpt-4o"
    assert spec.model_for(LlmPurpose.ANALYZE, escalate=-1) == "gpt-4o-mini"


def test_unset_tiers_collapse_to_one_model(monkeypatch):
    """两条都留空 = 行为与改造前一致。这是默认部署的形态。"""
    from xing.llm.factory import platform_spec

    monkeypatch.setattr(settings, "llm_provider", "openai")
    monkeypatch.setattr(settings, "openai_api_key", "sk-test")
    monkeypatch.setattr(settings, "llm_model", "stub-1")
    monkeypatch.setattr(settings, "llm_model_smart", "")
    monkeypatch.setattr(settings, "llm_model_fast", "")
    spec = platform_spec()
    assert spec.model_for(LlmPurpose.PLAN) == "stub-1"
    assert spec.model_for(LlmPurpose.SELF_CHECK) == "stub-1"


def test_smart_without_fast_falls_back_to_smart(monkeypatch):
    from xing.llm.factory import platform_spec

    monkeypatch.setattr(settings, "llm_provider", "openai")
    monkeypatch.setattr(settings, "openai_api_key", "sk-test")
    monkeypatch.setattr(settings, "llm_model", "stub-1")
    monkeypatch.setattr(settings, "llm_model_smart", "gpt-4o")
    monkeypatch.setattr(settings, "llm_model_fast", "")
    assert platform_spec().model_for(LlmPurpose.SELF_CHECK) == "gpt-4o"


def test_downgrade_only_from_the_smart_tier():
    from xing.llm import direct

    spec = _spec(fast="gpt-4o-mini", smart="gpt-4o")
    assert direct._downgrade(spec, "gpt-4o") == "gpt-4o-mini"  # noqa: SLF001
    assert direct._downgrade(spec, "gpt-4o-mini") is None  # noqa: SLF001
    # 不认识的模型名不猜：那可能是调用方显式指定的
    assert direct._downgrade(spec, "some-other-model") is None  # noqa: SLF001


class _RateLimited(Exception):
    status_code = 429


class _BadGateway(Exception):
    status_code = 502


class _Timeout(Exception):
    pass


def test_rate_limit_is_transient():
    d = failures.classify(_RateLimited("429 Too Many Requests"))
    assert d.code == failures.RATE_LIMIT
    assert d.transient is True
    assert d.permanent is False


def test_server_error_and_timeout_are_transient():
    assert failures.classify(_BadGateway("bad gateway")).transient is True
    assert failures.classify(_Timeout("Request timed out")).code == failures.PROVIDER_TIMEOUT


def test_wrapped_exception_is_still_classified():
    """SDK 常把底层错误包一层。只看最外层会把它误判成普通失败。"""
    try:
        try:
            raise _RateLimited("429")
        except _RateLimited as inner:
            raise RuntimeError("provider call failed") from inner
    except RuntimeError as exc:
        d = failures.classify(exc)
    assert d.code == failures.RATE_LIMIT
    assert d.transient is True


def test_permanent_error_keeps_its_code():
    d = failures.classify(NonRetryableError("两次都不合法", code="INVALID_OUTPUT"))
    assert d.permanent is True
    assert d.transient is False
    assert d.code == "INVALID_OUTPUT"


def test_unknown_error_keeps_the_class_name():
    """改造前就是拿类名当错误码——排查时能直接对上是哪种异常。"""
    d = failures.classify(RuntimeError("boom"))
    assert d.code == "RuntimeError"
    assert d.permanent is False
    assert d.transient is False


def test_retry_delay_grows_then_caps():
    for attempt in (1, 2, 3):
        ceiling = min(300.0, 10.0 * 2 ** (attempt - 1))
        delay = failures.retry_delay(attempt, base=10.0, cap=300.0)
        # 抖动区间是 [ceiling/2, ceiling]：只往下抖，不会超过封顶
        assert ceiling / 2 <= delay <= ceiling

    capped = failures.retry_delay(50, base=10.0, cap=300.0)
    assert 150.0 <= capped <= 300.0


def test_retry_delay_does_not_go_below_base_for_zero_attempt():
    delay = failures.retry_delay(0, base=10.0, cap=300.0)
    assert 5.0 <= delay <= 10.0


def test_grace_attempts_reads_previous_error():
    assert failures.grace_attempts(None) == 0
    assert failures.grace_attempts({}) == 0
    assert failures.grace_attempts({"grace_attempts": 2}) == 2
    # 脏数据不能把调度带进负数次数
    assert failures.grace_attempts({"grace_attempts": "3"}) == 0
    assert failures.grace_attempts({"grace_attempts": -1}) == 0
