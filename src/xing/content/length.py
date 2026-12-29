"""篇幅档位表。

原先这张表和 ``LengthGuide`` 躺在 ``agents/writer.py`` 里，而 ``agents/reviewer.py``
为了查长度下限需要 ``from xing.agents.writer import length_guide``。可 ``writer``
是重模块（它再 import ``agents.upstream`` → ``worker.context`` → ``worker.handlers``
→ ``reviewer``），于是形成环：

    writer → upstream → worker.context → worker.handlers → reviewer → writer

``import xing.agents.writer`` 单独跑能过，但只要先 import 了 ``worker`` 家族就会
``ImportError: cannot import name 'length_guide' from partially initialized module``。
把纯数据的档位表移到独立模块，两边都从这儿取，环就断了 —— 这里只依赖
``ContentType`` 与 ``dataclass``，不碰任何 worker/service。
"""

from __future__ import annotations

from dataclasses import dataclass

from xing.models.content import ContentType

__all__ = [
    "LENGTH_GUIDES",
    "VALID_CONTENT_TYPES",
    "LengthGuide",
    "guide_for",
    "length_guide",
]


@dataclass(frozen=True, slots=True)
class LengthGuide:
    """一种内容类型的篇幅要求。

    ``floor`` 是机检下限（审核会查），``target`` 是写给模型的数，``max_tokens``
    是输出预算 —— 中文 1 token 约 1.2~1.6 字，按 ``ceiling`` 留足余量，否则
    文章会卡在 token 上限处戛然而止，而这个断点模型自己看不见。

    之前没有这张表：``max_output_tokens`` 固定 1600，模型只拿到一句
    「类型：VIDEO_SCRIPT」，于是按口播稿的体量写，成稿普遍 700~1100 字。
    """

    label: str
    floor: int
    target: int
    ceiling: int
    max_tokens: int


#: 顺序即「写多长」的默认预期。公众号文章 1800 字是能讲透一件事的下限，
#: 不是上限 —— 下限卡在 1400 是为了容错，不是鼓励写短。
LENGTH_GUIDES: dict[str, LengthGuide] = {
    ContentType.ARTICLE: LengthGuide("公众号文章", 1400, 1800, 2600, 4000),
    ContentType.VIDEO_SCRIPT: LengthGuide("口播稿", 500, 700, 1000, 1800),
    ContentType.DIALOGUE: LengthGuide("对话稿", 500, 800, 1300, 2600),
    ContentType.AUDIO: LengthGuide("音频稿", 900, 1200, 1800, 2800),
    ContentType.POST: LengthGuide("短帖", 200, 320, 500, 900),
    ContentType.OTHER: LengthGuide("正文", 800, 1200, 2000, 3000),
}

_FALLBACK_GUIDE = LengthGuide("正文", 800, 1200, 2000, 3000)

#: 合法的内容类型 = 这张表的键。不再单独维护一份集合：多一份清单就多一处
#: 「新增了类型但忘了加篇幅档」的机会，而那种遗漏的表现是「文章莫名其妙很短」。
VALID_CONTENT_TYPES: frozenset[str] = frozenset(LENGTH_GUIDES)


def length_guide(content_type: str) -> LengthGuide:
    """按类型取篇幅档；未知类型走中性档，不按文章标准硬套。"""
    return LENGTH_GUIDES.get(str(content_type), _FALLBACK_GUIDE)

def guide_for(content_type: str, max_chars: int | None = None) -> LengthGuide:
    """Return a guide capped by the user's maximum length.

    ``max_chars`` is a ceiling, not a target: the default target/floor stay
    unless they exceed it. When the ceiling is lower than the default floor,
    the floor is scaled down so a deliberately short article can still pass.
    """
    base = length_guide(content_type)
    if max_chars is None:
        return base
    ceiling = max(200, int(max_chars))
    return LengthGuide(
        label=base.label,
        floor=min(base.floor, max(200, int(ceiling * 0.6))),
        target=min(base.target, ceiling),
        ceiling=ceiling,
        max_tokens=max(800, int(ceiling * 1.6)),
    )

