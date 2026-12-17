"""推荐排序纯函数：统一分、去重、MMR 多样性、来源占比上限。"""

from __future__ import annotations

from xing.schemas.creative import RecommendationOut
from xing.services.recommendation_service import (
    _Candidate,
    dedupe_candidates,
    select_recommendations,
    title_similarity,
    utility_score,
)


def _rec(
    *,
    source: str = "HOT",
    id_: str = "e1",
    title: str = "标题",
    score: float,
    event_id: str | None = None,
    verdict_status: str | None = "NEW",
) -> RecommendationOut:
    return RecommendationOut(
        source=source,
        id=id_,
        source_id=id_,
        title=title,
        summary=None,
        score=score,
        tier="OBSERVE",
        action="OBSERVE",
        event_id=event_id or id_,
        verdict_status=verdict_status,
    )


def test_utility_score_is_bounded_linear_combination() -> None:
    assert utility_score(fit=1, momentum=1, confidence=1) == 1.0
    assert utility_score(fit=0, momentum=0, confidence=0) == 0.0
    assert utility_score(fit=0.5, momentum=0.5, confidence=0.5) == 0.5
    # 超界值被截断而不是穿透
    assert utility_score(fit=2, momentum=-1, confidence=0.5) == 0.55


def test_title_similarity_matches_near_duplicates() -> None:
    assert title_similarity("AI 短剧开始收费了", "AI短剧开始收费了！") == 1.0
    assert title_similarity("AI 短剧开始收费了", "今天天气不错") < 0.2


def test_dedupe_by_event_cluster_and_title() -> None:
    items = [
        _Candidate(item=_rec(id_="a", title="同一事件", score=0.9, event_id="e1")),
        _Candidate(item=_rec(id_="b", title="同一事件", score=0.8, event_id="e2")),
        _Candidate(
            item=_rec(id_="c", title="另一个标题", score=0.7, event_id="e3"),
            cluster_id="c1",
        ),
        _Candidate(
            item=_rec(id_="d", title="换了个说法", score=0.6, event_id="e4"),
            cluster_id="c1",
        ),
    ]
    kept = dedupe_candidates(items)
    assert [c.item.id for c in kept] == ["a", "c"]


def test_selection_keeps_high_score_and_limits_single_source() -> None:
    source_a = [
        _rec(source="ASSET", id_=f"a{i}", title=f"资产 {i}", score=0.9 - i * 0.01)
        for i in range(8)
    ]
    source_b = [
        _rec(source="HOT", id_=f"h{i}", title=f"热点 {i}", score=0.5, event_id=f"h{i}")
        for i in range(4)
    ]
    picked = select_recommendations(
        [_Candidate(item=item) for item in source_a + source_b], limit=5
    )
    assert len(picked) == 5
    # 单一来源最多 60% → ceil(5*0.6)=3
    assert sum(1 for item in picked if item.source == "ASSET") <= 3
    # 高分在前（首个仍是最高分）
    assert picked[0].id == "a0"


def test_selection_backfills_when_other_sources_exhausted() -> None:
    items = [
        _Candidate(item=_rec(source="ASSET", id_=f"a{i}", title=f"资产 {i}", score=0.9))
        for i in range(6)
    ]
    picked = select_recommendations(items, limit=5)
    assert len(picked) == 5


def test_mmr_demotes_near_duplicate_of_already_selected() -> None:
    items = [
        _Candidate(item=_rec(id_="first", title="某地出台新规限制直播带货", score=1.0)),
        _Candidate(item=_rec(id_="dup", title="某地出台新规限制直播带货啦", score=0.98)),
        _Candidate(item=_rec(id_="diverse", title="芯片出口管制再度升级", score=0.9)),
    ]
    picked = select_recommendations(items, limit=2)
    assert [item.id for item in picked] == ["first", "diverse"]
