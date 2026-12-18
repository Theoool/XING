"""写稿后的重复检查：只重写太像的开头/结尾。"""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest

from xing.agents import writer
from xing.context.builder import WritingContext
from xing.creative.diversity import RecentWork


def _context(recent: tuple[RecentWork, ...]) -> WritingContext:
    return WritingContext(
        profile_text="作者",
        pillars=(),
        knowledge=(),
        evidence=(),
        budget=1000,
        used_tokens=0,
        dropped={},
        style="风格",
        recent_works=recent,
    )


@pytest.mark.asyncio
async def test_reduce_repetition_rewrites_similar_opening(monkeypatch) -> None:
    calls: list[dict] = []

    async def fake_begin_step(_run_id):
        return 2

    async def fake_call_model(_run_id, **kwargs):
        calls.append(kwargs)
        return SimpleNamespace(text="新开头。")

    monkeypatch.setattr(writer.runtime, "begin_step", fake_begin_step)
    monkeypatch.setattr(writer.runtime, "call_model", fake_call_model)

    body = "周末去超市，挑了一块不错的五花肉。\n\n第二段。\n\n第三段。"
    context = _context(
        (
            RecentWork(
                title="旧文",
                opening="周末去超市，挑了一块不错的五花肉。",
                middle="",
                closing="旧结尾。",
            ),
        )
    )
    new_body, info = await writer._reduce_repetition(  # noqa: SLF001
        run_id=uuid4(), body=body, context=context
    )
    assert new_body.startswith("新开头。")
    assert info["rewritten"] is True
    assert info["part"] == "opening"
    assert calls and calls[0]["purpose"] == "repair"


@pytest.mark.asyncio
async def test_reduce_repetition_keeps_body_when_not_similar(monkeypatch) -> None:
    async def fail_begin_step(_run_id):
        raise AssertionError("不应该调用模型")

    monkeypatch.setattr(writer.runtime, "begin_step", fail_begin_step)

    body = "地铁里听到两个女生聊天。\n\n第二段。\n\n第三段。"
    context = _context(
        (
            RecentWork(
                title="旧文",
                opening="周末去超市，挑了一块不错的五花肉。",
                middle="",
                closing="旧结尾。",
            ),
        )
    )
    new_body, info = await writer._reduce_repetition(  # noqa: SLF001
        run_id=uuid4(), body=body, context=context
    )
    assert new_body == body
    assert info["rewritten"] is False
    assert info["structure_score"] == 0.0
