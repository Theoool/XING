"""热榜势头纯函数：名次变化、热度增长、新上榜三种情形。"""

from __future__ import annotations

from datetime import UTC, datetime

from xing.hotlist.momentum import compute_momentum

_REF = datetime(2026, 12, 16, 10, 0, tzinfo=UTC)


def test_no_reference_is_neutral() -> None:
    result = compute_momentum(
        rank=3, heat=1000, ref_rank=None, ref_heat=None, ref_captured_at=None
    )
    assert result.score == 0.5
    assert result.rank_change is None
    assert result.ref_captured_at is None


def test_rising_rank_and_heat() -> None:
    result = compute_momentum(
        rank=5, heat=2000, ref_rank=15, ref_heat=1000, ref_captured_at=_REF
    )
    # 名次 +10 → rank_signal=1.0；热度 +100% → heat_signal=1.0
    assert result.rank_change == 10
    assert result.heat_change == 1.0
    assert result.score == 1.0
    assert result.new_in_window is False


def test_falling_rank_is_below_neutral() -> None:
    result = compute_momentum(
        rank=20, heat=800, ref_rank=10, ref_heat=1600, ref_captured_at=_REF
    )
    assert result.rank_change == -10
    assert result.heat_change == -0.5
    assert result.score == 0.1  # 0.5 + 0.5 * (0.6*-1 + 0.4*-0.5)
    assert result.score < 0.5


def test_new_entry_gets_bonus() -> None:
    result = compute_momentum(
        rank=12, heat=None, ref_rank=None, ref_heat=None, ref_captured_at=_REF
    )
    assert result.new_in_window is True
    assert result.rank_change is None
    assert result.score == 0.65


def test_heat_missing_only_uses_rank() -> None:
    result = compute_momentum(
        rank=8, heat=None, ref_rank=8, ref_heat=500, ref_captured_at=_REF
    )
    assert result.rank_change == 0
    assert result.heat_change is None
    assert result.score == 0.5


def test_blend_trend_falls_back_to_freshness_without_momentum() -> None:
    from xing.hotlist.event_momentum import blend_trend

    assert blend_trend(0.8, None) == 0.8
    assert blend_trend(1.0, 0.5) == 0.75
    assert blend_trend(0.4, 0.8) == 0.6


def test_parse_hotlist_origin_from_external_id_and_payload() -> None:
    from types import SimpleNamespace

    from xing.hotlist.event_momentum import parse_hotlist_origin

    assert parse_hotlist_origin(
        SimpleNamespace(external_id="newsnow:weibo:abc123", raw_payload=None)
    ) == ("weibo", "abc123")
    assert parse_hotlist_origin(
        SimpleNamespace(
            external_id="rss:42", raw_payload={"platform": "douyin", "item_key": "k1"}
        )
    ) == ("douyin", "k1")
    assert parse_hotlist_origin(SimpleNamespace(external_id="rss:42", raw_payload={})) is None
