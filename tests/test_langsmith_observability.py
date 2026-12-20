"""F1：LangSmith trace 隐私开关与 feedback 回写。"""

from __future__ import annotations

import asyncio

from pydantic import SecretStr

from xing.core.config import settings
from xing.llm import observability


def test_feedback_is_disabled_in_tests() -> None:
    assert observability.feedback_enabled() is False
    assert (
        asyncio.run(observability.send_feedback("run-1", key="user_feedback", score=1.0)) is False
    )


def test_feedback_uses_langsmith_client_when_explicitly_enabled(
    monkeypatch,
) -> None:
    calls: list[dict] = []

    class FakeClient:
        def __init__(self, **kwargs) -> None:
            self.kwargs = kwargs

        def create_feedback(self, run_id: str, **kwargs) -> None:
            calls.append({"run_id": run_id, **kwargs})

    import langsmith

    monkeypatch.setattr(settings, "langsmith_tracing", True)
    monkeypatch.setattr(settings, "langsmith_api_key", SecretStr("test-key"))
    monkeypatch.setattr(langsmith, "Client", FakeClient)
    assert asyncio.run(
        observability.send_feedback(
            "ls-run-1", key="user_feedback", score=0.0, comment="标题被拒绝"
        )
    )
    assert calls and calls[0]["run_id"] == "ls-run-1"
    assert calls[0]["key"] == "user_feedback"
