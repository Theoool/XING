"""Tavily 图片搜索的纯函数测试。"""

from __future__ import annotations

from xing.media.base import ImageSearchResult
from xing.media.tavily import _to_results
from xing.worker.graph_illustrator_support import _interleave, _select_web_for_inspection


def _item(provider: str, index: int) -> ImageSearchResult:
    return ImageSearchResult(
        provider=provider,
        external_id=f"{provider}-{index}",
        image_url=f"https://example.com/{provider}/{index}.jpg",
        page_url=None,
        source_domain="example.com",
        title=f"{provider} {index}",
        author=None,
        width=None,
        height=None,
        license_type="UNKNOWN",
    )


def test_tavily_parse_filters_duplicates_and_blocked_domains() -> None:
    body = {
        "images": [
            {"url": "https://example.com/a.jpg", "title": "A", "description": "desc"},
            {"url": "https://lookaside.instagram.com/x.jpg", "title": "IG"},
            {"url": "https://example.com/a.jpg", "title": "duplicate"},
            {"url": "https://cdn.example.com/b.jpg", "title": "B"},
        ]
    }
    results = _to_results(body)
    assert len(results) == 2
    assert results[0].provider == "tavily"
    assert results[0].license_type == "UNKNOWN"
    assert results[0].source_domain == "example.com"
    assert results[1].source_domain == "cdn.example.com"


def test_web_inspection_samples_both_providers() -> None:
    results = [_item("pexels", i) for i in range(2)] + [_item("tavily", i) for i in range(2)]
    selected = _select_web_for_inspection(results, 2)
    assert {item.provider for item in selected} == {"pexels", "tavily"}


def test_interleave_dedupes_and_alternates() -> None:
    buckets = {
        "pexels": [_item("pexels", 0), _item("pexels", 1)],
        "tavily": [_item("tavily", 0), _item("tavily", 1)],
    }
    ordered = _interleave(buckets, limit=3)
    assert [item.provider for item in ordered] == ["pexels", "tavily", "pexels"]
