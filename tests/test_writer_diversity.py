"""写稿后的重复检查：只重写太像的开头/结尾。"""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest

from xing.context.builder import WritingContext
from xing.creative.diversity import RecentWork
from xing.style import shape as shape_tools
from xing.worker import graph_writer_support as writer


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

@pytest.mark.asyncio
async def test_reduce_repetition_rewrites_homogeneous_structure(monkeypatch) -> None:
    calls: list[dict] = []
    p1 = (
        "我周一早晨走进巷口那家理发店，玻璃门上还挂着昨夜的雨珠，"
        "老板把收音机开得很小声，镜子里只剩下一张没睡醒的脸。"
        "窗外的车声一阵一阵，我把手放在热水杯旁边，等它慢慢变温。"
    )
    p2 = (
        "我坐在靠窗的位置等水烧开，忽然想起很多年前第一次搬来这座城市时，"
        "也曾在这样的早晨找不到一家可以安静坐下的店，只好在路边把面包吃完。"
        "那时我以为留下很容易，后来才知道，每一次留下都要重新适应一种声音。"
    )
    p3 = (
        "等我回过神，杯子里的水已经凉了，门外的人流开始变密，"
        "老板把围裙重新系好，我也起身推门走进上班的人群，没有回头。"
        "风从背后吹过来的时候，我忽然觉得这个早晨已经结束了。"
    )
    o1 = (
        "周二清晨，我又去了另一家早餐店，豆浆刚滚，桌面有一点潮，"
        "墙上的钟比手机慢两分钟，屋里的人都在低头吃自己的东西。"
        "门外的风把招牌吹得轻轻响，我低头看了一眼手表，时间还早。"
    )
    o2 = (
        "我端着碗站在门口，忽然想起去年冬天离开的那间办公室，"
        "也是这样的光线和声音，谁都没有说再见，门禁却已经失效。"
        "我那时没有带走桌上的杯子，后来也没有再回去看过一眼。"
    )
    o3 = (
        "最后我把空碗放回柜台，老板问要不要再来一碗，我说不用了，"
        "推门出去时风有点大，街边的树影刚好落在脚边。"
        "我知道明天还会经过这里，但不一定还会记得今天坐在哪一张桌子。"
    )
    candidate = (
        f"## 早晨\n\n{p1}{p2}\n\n{p3}{o1}\n\n{o2}{o3}"
    )

    async def fake_begin_step(_run_id):
        return 2

    async def fake_call_model(_run_id, **kwargs):
        calls.append(kwargs)
        return SimpleNamespace(text=candidate)

    monkeypatch.setattr(writer.runtime, "begin_step", fake_begin_step)
    monkeypatch.setattr(writer.runtime, "call_model", fake_call_model)

    body = "\n\n".join([p1, p2, p3])
    old_body = "\n\n".join([o1, o2, o3])
    context = _context(
        (
            RecentWork(
                title="旧文",
                opening="周二清晨，我又去了另一家早餐店。",
                middle="",
                closing="最后我把空碗放回柜台。",
                shape=shape_tools.signature(old_body),
            ),
        )
    )
    new_body, info = await writer._reduce_repetition(  # noqa: SLF001
        run_id=uuid4(), body=body, context=context
    )
    assert new_body == candidate
    assert info["rewritten"] is True
    assert info["part"] == "structure"
    assert info["structure_rewritten"] is True
    assert info["structure_before"] == 1.0
    assert info["structure_after"] < info["structure_before"]
    assert calls and calls[0]["purpose"] == "repair"
