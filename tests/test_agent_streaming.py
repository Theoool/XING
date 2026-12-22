"""流式输出契约：增量 → runtime 记账 / 失败留痕。

用确定性的 stub，所以能逐段断言「增量拼接 == 完整文本」，同时验证
llm_calls 里仍然是与非流式同口径的一行明细。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID, uuid4

import pytest
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessageChunk
from langchain_core.outputs import ChatGenerationChunk
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.db.worker import bind_worker_tenant, privileged_worker_session
from xing.db.worker import dispose as dispose_worker
from xing.llm import direct as runtime
from xing.llm.factory import ChatModel
from xing.models.runtime import LlmCall, LlmCallStatus


@pytest.fixture(autouse=True)
async def _dispose_worker_engine():
    yield
    await dispose_worker()


@pytest.fixture
async def workspace():
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        user_id = (
            await conn.execute(
                text(
                    "insert into users (email, display_name) "
                    "values (:email, 'stream-test') returning id"
                ),
                {"email": f"stream-{uuid4()}@x.test"},
            )
        ).scalar_one()
        ws_id = (
            await conn.execute(
                text(
                    "insert into workspaces (name, created_by) "
                    "values ('stream-test', :uid) returning id"
                ),
                {"uid": user_id},
            )
        ).scalar_one()
        await conn.execute(
            text(
                "insert into workspace_members (workspace_id, user_id, role) "
                "values (:ws, :uid, 'OWNER')"
            ),
            {"ws": ws_id, "uid": user_id},
        )

    yield ws_id, user_id

    async with admin.begin() as conn:
        await conn.execute(text("delete from workspaces where id = :id"), {"id": ws_id})
    await admin.dispose()


async def _calls(run_id: UUID) -> list[LlmCall]:
    async with privileged_worker_session() as session:
        return list(
            (
                await session.execute(
                    select(LlmCall).where(LlmCall.run_id == run_id).order_by(LlmCall.call_seq)
                )
            )
            .scalars()
            .all()
        )


class _FailingMidStreamChat(BaseChatModel):
    """吐两段之后断开的聊天模型：验证失败留痕与已生成部分不丢。"""

    @property
    def _llm_type(self) -> str:
        return "failing-mid-stream"

    def _generate(self, messages: Any, stop: Any = None, run_manager: Any = None, **kwargs: Any):
        raise RuntimeError("供应商断了")

    async def _astream(
        self, messages: Any, stop: Any = None, run_manager: Any = None, **kwargs: Any
    ) -> AsyncIterator[ChatGenerationChunk]:
        for piece in ("第一段", "第二段"):
            yield ChatGenerationChunk(message=AIMessageChunk(content=piece))
        raise RuntimeError("供应商断了")


async def test_call_model_stream_emits_deltas_and_settles(workspace):
    ws, user = workspace
    with bind_worker_tenant(workspace_id=ws, user_id=user):
        run_id = await runtime.start_run(
            runtime.RunSpec(workspace_id=ws, agent_name="t", goal="stream")
        )
        step = await runtime.begin_step(run_id)
        pieces: list[str] = []

        async def on_delta(piece: str) -> None:
            pieces.append(piece)

        response = await runtime.call_model_stream(
            run_id,
            purpose="generate",
            step_no=step,
            prompt="写一段关于取舍的话" * 8,
            on_delta=on_delta,
        )

        assert len(pieces) > 1, "stub 单包也要按固定尺寸切片，保证首屏体验"
        assert "".join(pieces) == response.text
        calls = await _calls(run_id)
        assert len(calls) == 1
        assert calls[0].status == LlmCallStatus.SUCCEEDED
        assert calls[0].output_tokens == response.output_tokens
        assert calls[0].cost > 0


async def test_call_model_stream_failure_keeps_partial_text(workspace, monkeypatch):
    ws, user = workspace
    with bind_worker_tenant(workspace_id=ws, user_id=user):
        run_id = await runtime.start_run(
            runtime.RunSpec(workspace_id=ws, agent_name="t", goal="boom")
        )
        step = await runtime.begin_step(run_id)
        pieces: list[str] = []

        async def collect(piece: str) -> None:
            pieces.append(piece)

        bad = ChatModel(
            llm=_FailingMidStreamChat(),
            purpose="generate",
            provider="stub",
            model="stub-1",
            price=None,
            billing_mode="PLATFORM",
        )
        monkeypatch.setattr(runtime, "_chat_for", lambda *args, **kwargs: bad)

        with pytest.raises(RuntimeError):
            await runtime.call_model_stream(
                run_id,
                purpose="generate",
                step_no=step,
                prompt="失败了也要留痕",
                on_delta=collect,
            )

        assert "".join(pieces) == "第一段第二段"
        calls = await _calls(run_id)
        assert len(calls) == 1
        call = calls[0]
        assert call.status == LlmCallStatus.FAILED
        assert call.error is not None and call.error["code"] == "RuntimeError"
