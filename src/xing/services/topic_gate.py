"""选定的闸门与就绪度：把「能不能选」收成一组纯函数。

为什么单独一个模块：这个判断有三处消费者 —— ``topic_service.select_topic``
（真正拒绝请求）、``chain_service.get_status``（决定按钮灰不灰）、
``topic_service.readiness``（告诉人还缺什么）。三处各写一遍的后果不是报错，
而是慢慢漂移：一处加了条件，另两处还在放行，界面说能选、接口返回 409。

这里只做纯计算，不碰数据库。输入是 ``topics.status`` 与 ``topics.brief``，
输出是**硬拦截原因**与**软缺项**：

- 硬（blocker）＝ 接口真的会 409，界面必须禁用按钮；
- 软（gap）＝ 可以选定，但选完写出来会虚，界面该提示而不是拦。

这两件事必须分开。把它们合成一个 ``can_select = False`` 就是现在的毛病：
一条「只有标题和摘要」的热点候选和一条「证据齐了只差舆论检测」的候选
看起来完全一样，人都不知道该去补什么。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from xing.models.topic import TopicStatus

#: 舆论检测允许选定的结论。UNGROUNDED 的题已经被置 REJECTED。
ALLOWED_VERDICTS: tuple[str, ...] = ("GROUNDED", "WEAK")

#: 硬拦截的机器可读原因 → 人话。前端不该自己维护一份文案。
BLOCK_DETAIL: dict[str, str] = {
    "TOPIC_NOT_SELECTABLE": "这个状态不能选定（已选定、已拒绝或已过期）",
    "OPINION_PENDING": "舆论检测还没跑完，现在选等于绕开闸门",
    "OPINION_UNGROUNDED": "这个切面没有通过舆论检测：公开讨论里站不住",
    "OPINION_FAILED": "舆论检测失败，需要先重跑",
}

#: 软缺项 → 人话。key 就是前端要显示的标签，不要另建一份映射。
GAP_DETAIL: dict[str, str] = {
    "brief": "只有标题和摘要，还没有调研简报；选它是在赌",
    "thesis": "简报里没有一句可被反驳的判断，写出来容易是材料平均值的复述",
    "evidence": "没有任何证据或立场池，正文里的具体事实无处可引",
}


@dataclass(frozen=True, slots=True)
class BriefFacts:
    """从 ``topics.brief`` 里抽出来的四件事。

    ``brief`` 是 JSONB，字段随 stage 变化（EXPANDED 有 stances，DEEPENED 有
    evidence_refs）。读取集中在这里，避免每个调用方各写一遍
    ``brief.get(...) or {}`` —— 那正是 ``checked`` 被误读成 ``can_select`` 的来路。
    """

    stage: str | None
    thesis: str | None
    #: 已检测且有结论才算；``checked=False`` 时一律当没有结论。
    verdict: str | None
    stance_count: int
    #: DEEPENED 之后才有：简报里带编号的引用材料条数。
    evidence_count: int


def brief_facts(brief: Any) -> BriefFacts:
    data = brief if isinstance(brief, dict) else {}

    opinion = data.get("opinion")
    opinion = opinion if isinstance(opinion, dict) else {}
    checked = bool(opinion.get("checked"))
    raw_verdict = opinion.get("verdict")
    verdict = str(raw_verdict) if checked and raw_verdict else None

    raw_thesis = data.get("thesis")
    thesis = raw_thesis.strip() if isinstance(raw_thesis, str) and raw_thesis.strip() else None

    stances = data.get("stances")
    evidence = data.get("evidence_refs")

    stage = data.get("stage")

    return BriefFacts(
        stage=str(stage) if stage else None,
        thesis=thesis,
        verdict=verdict,
        stance_count=len(stances) if isinstance(stances, list) else 0,
        evidence_count=len(evidence) if isinstance(evidence, list) else 0,
    )


def verdict_of(brief: Any) -> str | None:
    """只取结论。``chain_service`` 用它，避免两处解析口径分叉。"""
    return brief_facts(brief).verdict


def hard_block(*, status: str, verdict: str | None, opinion_failed: bool = False) -> str | None:
    """返回硬拦截原因；能选就是 ``None``。

    顺序是有意的：状态先于结论。一条已 SELECTED 的题不该被报成
    「舆论检测没跑完」，那会让人以为是检测出了问题。

    ``opinion_failed`` 由调用方从任务状态传入：同样是「没有结论」，
    「检测还在跑」和「检测挂了」要给人不同的下一步动作。
    """
    if status not in TopicStatus.SELECTABLE:
        return "TOPIC_NOT_SELECTABLE"
    if verdict is None:
        return "OPINION_FAILED" if opinion_failed else "OPINION_PENDING"
    if verdict not in ALLOWED_VERDICTS:
        return "OPINION_UNGROUNDED"
    return None


def soft_gaps(facts: BriefFacts) -> list[str]:
    """还缺什么。只报根因，不报派生项：没有 brief 时就不再单独报 thesis。"""
    if (
        facts.stage is None
        and facts.thesis is None
        and facts.stance_count == 0
        and facts.evidence_count == 0
    ):
        return ["brief"]

    gaps: list[str] = []
    if facts.thesis is None:
        gaps.append("thesis")
    if facts.stance_count == 0 and facts.evidence_count == 0:
        gaps.append("evidence")
    return gaps


#: 硬拦截原因 → 「还差哪一项」。和 ``GAP_DETAIL`` 共用一套词：
#: 前端只维护一份标签，按下标去查同一个字典。
BLOCK_MISSING: dict[str, tuple[str, ...]] = {
    "TOPIC_NOT_SELECTABLE": ("status",),
    "OPINION_PENDING": ("opinion",),
    "OPINION_FAILED": ("opinion",),
    "OPINION_UNGROUNDED": ("opinion",),
}


def missing_items(*, reason: str | None, gaps: list[str]) -> list[str]:
    """把「不能选的原因」和「选了会虚的缺项」合成一个可遍历的清单。

    前端拿到的是 ``["opinion", "evidence"]`` 这种下标，文案查 ``*_DETAIL``。
    分成两个字段返回也可以，但那样界面就得写两套渲染逻辑；合起来只需要一个循环。
    """
    items: list[str] = list(BLOCK_MISSING.get(reason, ())) if reason else []
    for gap in gaps:
        if gap not in items:
            items.append(gap)
    return items


def gap_detail(code: str) -> str | None:
    return GAP_DETAIL.get(code) or BLOCK_DETAIL.get(code)


def detail(code: str | None) -> str | None:
    return BLOCK_DETAIL.get(code) if code else None


__all__ = [
    "ALLOWED_VERDICTS",
    "BLOCK_DETAIL",
    "BLOCK_MISSING",
    "GAP_DETAIL",
    "BriefFacts",
    "brief_facts",
    "detail",
    "gap_detail",
    "hard_block",
    "missing_items",
    "soft_gaps",
    "verdict_of",
]
