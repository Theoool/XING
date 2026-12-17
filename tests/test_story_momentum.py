"""非热榜故事覆盖势头纯函数测试。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from xing.services.story_momentum import coverage_momentum

_NOW = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)


def _event(
    age_hours: float,
    source: str | None = None,
    *,
    source_age_hours: float | None = None,
    naive: bool = False,
) -> SimpleNamespace:
    discovered = _NOW - timedelta(hours=age_hours)
    published = _NOW - timedelta(hours=age_hours if source_age_hours is None else source_age_hours)
    return SimpleNamespace(
        id=f"evt-{age_hours}-{source_age_hours}-{source}",
        rss_source_id=source,
        source_published_at=published if source_age_hours is not None else None,
        discovered_at=discovered.replace(tzinfo=None) if naive else discovered,
    )


def test_single_member_has_no_coverage_momentum() -> None:
    assert coverage_momentum([], now=_NOW) is None
    assert coverage_momentum([_event(1, "s1")], now=_NOW) is None


def test_recent_multi_source_story_has_high_momentum() -> None:
    members = [_event(1, "s1"), _event(2, "s2"), _event(3, "s3")]
    # (recent=3 + 2) / (3 + 4)
    assert coverage_momentum(members, now=_NOW) == round(5 / 7, 4)


def test_older_coverage_scores_lower_than_recent() -> None:
    recent = [_event(1, "s1"), _event(2, "s2")]
    older = [_event(8, "s1"), _event(10, "s2")]
    assert coverage_momentum(recent, now=_NOW) == round(4 / 6, 4)
    assert coverage_momentum(older, now=_NOW) == round(2 / 6, 4)
    assert coverage_momentum(recent, now=_NOW) > coverage_momentum(older, now=_NOW)


def test_mixed_recent_and_prior_sits_in_between() -> None:
    members = [_event(1, "s1"), _event(2, "s2"), _event(8, "s3"), _event(9, "s4")]
    # recent=2, prior=2 → 4 / 8
    assert coverage_momentum(members, now=_NOW) == 0.5


def test_same_source_is_counted_once() -> None:
    same = [_event(1, "s1"), _event(2, "s1")]
    distinct = [_event(1, "s1"), _event(2, "s2")]
    assert coverage_momentum(same, now=_NOW) == round(3 / 5, 4)
    assert coverage_momentum(same, now=_NOW) < coverage_momentum(distinct, now=_NOW)


def test_stale_members_and_missing_timestamps_return_none() -> None:
    stale = [_event(26, "s1"), _event(30, "s2")]
    assert coverage_momentum(stale, now=_NOW) is None
    missing = [
        SimpleNamespace(id="a", rss_source_id="s1"),
        SimpleNamespace(id="b", rss_source_id="s2"),
    ]
    assert coverage_momentum(missing, now=_NOW) is None


def test_window_boundaries_are_inclusive() -> None:
    # 恰好 6 小时算 recent；刚过 6 小时落到 prior
    at_boundary = [_event(0, "s1"), _event(6, "s2")]
    past_boundary = [_event(0, "s1"), _event(6.1, "s2")]
    assert coverage_momentum(at_boundary, now=_NOW) == round(4 / 6, 4)
    assert coverage_momentum(past_boundary, now=_NOW) == round(3 / 6, 4)
    # 恰好 24 小时仍算 prior；超过 24 小时忽略
    at_prior = [_event(0, "s1"), _event(24, "s2")]
    past_prior = [_event(0, "s1"), _event(24.5, "s2")]
    assert coverage_momentum(at_prior, now=_NOW) == round(3 / 6, 4)
    assert coverage_momentum(past_prior, now=_NOW) == round(3 / 5, 4)


def test_source_published_at_wins_over_discovered_at() -> None:
    # 刚抓到但原始发布时间是 30 小时前：不能算近期扩散
    members = [
        _event(1, "s1"),
        SimpleNamespace(
            id="late-pickup",
            rss_source_id="s2",
            source_published_at=_NOW - timedelta(hours=30),
            discovered_at=_NOW - timedelta(hours=1),
        ),
    ]
    assert coverage_momentum(members, now=_NOW) == round(3 / 5, 4)


def test_naive_timestamps_are_treated_as_utc() -> None:
    naive = [_event(1, "s1", naive=True), _event(2, "s2", naive=True)]
    aware = [_event(1, "s1"), _event(2, "s2")]
    assert coverage_momentum(naive, now=_NOW) == coverage_momentum(aware, now=_NOW)
