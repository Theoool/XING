"""工作区兴趣向量缓存：进程内清空后仍从 Redis 复用，避免重复调用模型。"""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest

from xing.services import event_embedding


async def test_query_vector_reuses_persisted_cache_across_process_cache(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace_id = uuid4()
    expected_workspace = workspace_id
    text = f"只属于这个测试的兴趣描述-{uuid4().hex}"

    class FakeProvider:
        calls = 0
        dimensions = 4

        async def embed(self, *, model: str, texts: list[str], dimensions: int):
            self.calls += 1
            return SimpleNamespace(vectors=[[1.0, 0.0, 0.0, 0.0] for _ in texts])

    provider = FakeProvider()
    resolved = SimpleNamespace(
        provider=provider,
        model="test-embedding-model",
        dimensions=provider.dimensions,
    )

    async def fake_embedding_for(_session, *, workspace_id):
        assert workspace_id == expected_workspace
        return resolved

    monkeypatch.setattr(event_embedding, "embedding_for", fake_embedding_for)
    event_embedding.clear_cache()

    first = await event_embedding.query_vector(
        None, workspace_id=workspace_id, text=text  # type: ignore[arg-type]
    )
    assert first == [1.0, 0.0, 0.0, 0.0]
    assert provider.calls == 1

    # 模拟进程重启：只清内存，Redis L2 应命中且不再花模型费用。
    event_embedding.clear_cache()
    second = await event_embedding.query_vector(
        None, workspace_id=workspace_id, text=text  # type: ignore[arg-type]
    )
    assert second == first
    assert provider.calls == 1



async def test_query_vector_readonly_mode_never_calls_embedding_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace_id = uuid4()
    provider_calls = 0

    class FakeProvider:
        dimensions = 4

        async def embed(self, **_kwargs):
            nonlocal provider_calls
            provider_calls += 1
            return SimpleNamespace(vectors=[[1.0, 0.0, 0.0, 0.0]])

    async def fake_embedding_for(_session, *, workspace_id):
        assert workspace_id
        return SimpleNamespace(
            provider=FakeProvider(),
            model="readonly-test-model",
            dimensions=4,
        )

    monkeypatch.setattr(event_embedding, "embedding_for", fake_embedding_for)
    event_embedding.clear_cache()

    result = await event_embedding.query_vector(
        None,
        workspace_id=workspace_id,
        text=f"只读查询不能触发模型-{uuid4().hex}",
        allow_remote=False,
    )

    assert result is None
    assert provider_calls == 0
