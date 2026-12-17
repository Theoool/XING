"""匹配算法的可行性边界：相关项保留、热点噪声拒绝、无补齐、热榜可归并。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

from xing.services.hotlist_candidates import (
    HotlistCandidateEvent,
    HotlistCandidateSource,
)
from xing.services.lead_relevance import LeadContext, score_lead
from xing.services.lead_service import (
    StoryGroup,
    build_groups,
    match_pool_by_relevance,
)

_NOW = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)


def _event(
    title: str,
    *,
    summary: str | None = None,
    hours_ago: float = 1.0,
    embedding: list[float] | None = None,
):
    moment = _NOW - timedelta(hours=hours_ago)
    return SimpleNamespace(
        id=uuid4(),
        workspace_id=uuid4(),
        title=title,
        summary=summary,
        url=f"https://example.test/{uuid4()}",
        discovered_at=moment,
        source_published_at=moment,
        rss_source_id=None,
        feed_kind=None,
        heat_rank=None,
        source_type="NEWS",
        source_kind="MEDIA",
        embedding=embedding,
    )


def _group(event, *, heat: float = 0.3) -> StoryGroup:
    return StoryGroup(
        representative=event,
        members=[event],
        sources={event.id: "测试源"},
        weights=[0.6],
        heat=heat,
    )


def _matching_context() -> LeadContext:
    return LeadContext(
        has_profile=True,
        has_strategy=True,
        brief_terms={"地铁": 0.3},
        strategy_terms={"地铁", "通勤"},
    )


def test_match_prefilter_keeps_relevant_story_and_rejects_hot_noise() -> None:
    relevant = _group(_event("地铁新规今天开始实施"), heat=0.3)
    hot_noise = _group(_event("明星综艺今晚开播"), heat=1.0)

    picked = match_pool_by_relevance([hot_noise, relevant], _matching_context())

    assert [group.representative.title for group, _score in picked] == [
        "地铁新规今天开始实施"
    ]
    # 匹配线不再用无关热点补齐：宁可返回不足。
    assert len(picked) == 1


def test_match_prefilter_rejects_banned_term_even_when_relevant() -> None:
    ctx = _matching_context()
    ctx.banned_terms = {"地铁"}
    story = _group(_event("地铁新规今天开始实施"))

    assert match_pool_by_relevance([story], ctx) == []


def test_match_prefilter_requires_asset_or_semantic_when_context_missing() -> None:
    ctx = LeadContext()
    hot = _group(_event("一条很热但无关的热搜"), heat=1.0)
    asset = _group(_event("旧资产里写过的通勤话题"), heat=0.2)
    semantic = _group(
        _event("表述不同但语义相近的通勤故事", embedding=[0.95, 0.05]),
        heat=0.2,
    )
    ctx.asset_terms = {uuid4(): {"通勤"}}
    ctx.query_vector = [1.0, 0.0]

    picked = match_pool_by_relevance([hot, asset, semantic], ctx)
    titles = {group.representative.title for group, _score in picked}

    assert "一条很热但无关的热搜" not in titles
    assert "旧资产里写过的通勤话题" in titles
    assert "表述不同但语义相近的通勤故事" in titles


def test_semantic_boost_is_optional_and_can_lift_personal_fit() -> None:
    ctx = LeadContext(
        has_profile=True,
        profile_terms={"通勤"},
        semantic_query="写通勤现场",
        query_vector=[1.0, 0.0],
    )
    def _score(semantic: float | None):
        return score_lead(
            ctx=ctx,
            title="通勤故事",
            summary=None,
            source_type="RSS",
            source_kind="MEDIA",
            occurred_at=_NOW,
            url="https://example.test/a",
            now=_NOW,
            semantic=semantic,
        )

    lexical = _score(None)
    semantic = _score(1.0)

    assert semantic.personal_fit > lexical.personal_fit
    assert semantic.match_score > lexical.match_score


def test_hotlist_and_rss_reports_merge_into_one_story_group() -> None:
    rss_event: Any = _event("【独家】地铁新规今天开始实施")
    hot_event = HotlistCandidateEvent(
        id=uuid4(),
        workspace_id=uuid4(),
        source_type="SOCIAL",
        source_kind="UGC",
        external_id=f"newsnow:weibo:{uuid4()}",
        title="地铁新规今天开始实施！",
        summary=None,
        url="https://example.test/hot",
        source_published_at=_NOW,
        discovered_at=_NOW,
        raw_payload={"platform": "weibo", "item_key": "k1", "rank": 1},
        source_platform="newsnow:weibo",
        feed_kind="HOT_LIST",
        heat_rank=1,
        heat_value=1_000_000,
    )
    rss_source: Any = SimpleNamespace(
        name="示例媒体",
        category="科技",
        feed_kind="ARTICLE",
        source_platform="RSS",
    )
    hot_source = HotlistCandidateSource(
        name="微博热榜",
        category="综合",
        source_platform="newsnow:weibo",
    )

    groups = build_groups(
        [(rss_event, rss_source), (hot_event, hot_source)],
        now=_NOW,
    )

    assert len(groups) == 1
    assert groups[0].source_count == 2
    assert groups[0].social == 1.0


def test_default_windows_split_hot_and_match() -> None:
    from xing.core.config import settings
    from xing.services import lead_service

    assert lead_service.resolve_window_hours("hot") == settings.lead_hot_window_hours == 48
    assert lead_service.resolve_window_hours("match") == settings.lead_match_window_hours == 168
    assert lead_service.resolve_window_hours("match", 72) == 72
    assert lead_service.candidate_event_limit("match") > lead_service.candidate_event_limit("hot")
