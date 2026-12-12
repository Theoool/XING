"""同题聚合的规则测试：不连数据库，只验证可解释的判定。"""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

from xing.services.cluster_service import _build_drafts, _jaccard, _tokens, canonicalize_url


def _event(title: str, url: str | None = None, summary: str | None = None):
    return SimpleNamespace(
        id=uuid4(),
        title=title,
        summary=summary,
        url=url,
        feed_kind="ARTICLE",
        source_platform="RSS",
        rss_source_id=None,
        heat_rank=None,
        source_published_at=None,
        discovered_at=__import__("datetime").datetime.now(__import__("datetime").UTC),
    )


def test_canonical_url_strips_tracking_and_normalizes_zhihu() -> None:
    assert canonicalize_url("https://example.com/a/?utm_source=x&b=2") == "https://example.com/a?b=2"
    assert canonicalize_url("https://www.zhihu.com/question/123/answer/456") == "zhihu://question/123"


def test_similar_titles_merge() -> None:
    events = [
        _event("英伟达发布新一代 AI 芯片，算力提升三倍", "https://a.example/1"),
        _event("英伟达发布新一代 AI 芯片 算力提升三倍", "https://b.example/2"),
        _event("今天天气不错，适合出门散步", "https://c.example/3"),
    ]
    drafts = _build_drafts(events)
    assert len(drafts) == 2
    assert max(len(draft.events) for draft in drafts) == 2


def test_same_url_always_merges() -> None:
    events = [
        _event("完全不同的一种说法", "https://same.example/x?utm_source=a"),
        _event("另一种标题", "https://same.example/x"),
    ]
    drafts = _build_drafts(events)
    assert len(drafts) == 1


def test_jaccard_is_symmetric_and_bounded() -> None:
    left = _tokens("苹果 发布 新款 手机")
    right = _tokens("苹果 发布 新款 电脑")
    assert 0 < _jaccard(left, right) < 1
    assert _jaccard(left, right) == _jaccard(right, left)
