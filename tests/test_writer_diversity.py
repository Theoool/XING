"""写稿后的重复检查：针对 ``graphs/writer.py`` 的 review_draft / rewrite_edge / rewrite_structure。

旧 ``worker/graph_writer_support._reduce_repetition`` 已删除；同样的断言改为对着图
里的实现跑（节点不碰 DB，用假 runtime 注入模型回复即可）。
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from xing.graphs import writer as writer_graph
from xing.models.runtime import LlmPurpose
from xing.style import shape as shape_tools


class _FakeLLM:
    def __init__(self, reply: str) -> None:
        self.reply = reply
        self.calls: list[Any] = []

    async def ainvoke(self, messages: Any, config: Any = None) -> Any:
        self.calls.append((messages, config))
        return SimpleNamespace(content=self.reply)


class _FakeChat:
    def __init__(self, llm: _FakeLLM, meta: dict[str, Any]) -> None:
        self.llm = llm
        self._meta = meta

    def config(self) -> dict[str, Any]:
        return {"metadata": self._meta}


class _FakeContext:
    def __init__(self, reply: str) -> None:
        self.llm = _FakeLLM(reply)
        self.model_calls: list[tuple[str, dict[str, Any]]] = []

    def model(self, purpose: str, **kwargs: Any) -> _FakeChat:
        self.model_calls.append((purpose, kwargs))
        return _FakeChat(self.llm, {"purpose": purpose})


class _FakeRuntime:
    def __init__(self, reply: str) -> None:
        self.context = _FakeContext(reply)


def _recent(
    *, opening: str, closing: str, shape: dict[str, Any] | None = None
) -> list[dict[str, Any]]:
    return [
        {
            "title": "旧文",
            "opening": opening,
            "middle": "",
            "closing": closing,
            "shape": shape,
        }
    ]


@pytest.mark.asyncio
async def test_review_draft_rewrites_similar_opening() -> None:
    body = "周末去超市，挑了一块不错的五花肉。\n\n第二段。\n\n第三段。"
    review = writer_graph.review_draft(
        body,
        _recent(opening="周末去超市，挑了一块不错的五花肉。", closing="旧结尾。"),
    )
    assert review["needs"] == "edge"
    assert review["part"] == "opening"

    runtime = _FakeRuntime("新开头。")
    update = await writer_graph.rewrite_edge(
        {"draft": body, "review": review, "profile": "风格"}, runtime
    )
    assert str(update["draft"]).startswith("新开头。")
    record = update["history"][0]
    assert record["rewritten"] is True
    assert record["part"] == "opening"
    assert runtime.context.model_calls[0][0] == LlmPurpose.REPAIR


def test_review_draft_keeps_body_when_not_similar() -> None:
    body = "地铁里听到两个女生聊天。\n\n第二段。\n\n第三段。"
    review = writer_graph.review_draft(
        body,
        _recent(opening="周末去超市，挑了一块不错的五花肉。", closing="旧结尾。"),
    )
    assert review["needs"] == "done"
    assert review["structure_score"] == 0.0


@pytest.mark.asyncio
async def test_rewrite_structure_rewrites_homogeneous_structure() -> None:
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
    candidate = f"## 早晨\n\n{p1}{p2}\n\n{p3}{o1}\n\n{o2}{o3}"
    body = "\n\n".join([p1, p2, p3])
    old_body = "\n\n".join([o1, o2, o3])
    works = _recent(
        opening="周二清晨，我又去了另一家早餐店。",
        closing="最后我把空碗放回柜台。",
        shape=shape_tools.signature(old_body),
    )
    review = writer_graph.review_draft(body, works)
    assert review["needs"] == "structure"
    assert review["part"] == "structure"

    runtime = _FakeRuntime(candidate)
    update = await writer_graph.rewrite_structure(
        {"draft": body, "review": review, "recent_works": works, "round": 0, "profile": "风格"},
        runtime,
    )
    assert update["draft"] == candidate
    record = update["history"][0]
    assert record["rewritten"] is True
    assert record["part"] == "structure"
    assert record["score"] == 1.0
    assert record["score_after"] < record["score"]
    assert runtime.context.model_calls[0][0] == LlmPurpose.REPAIR
