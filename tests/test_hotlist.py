"""热榜纯函数：热度与时间的解析。"""

from datetime import UTC, datetime

from xing.hotlist.client import parse_heat, parse_published_at


def test_parse_heat_units() -> None:
    assert parse_heat("123") == 123
    assert parse_heat("1,234") == 1234
    assert parse_heat("12.5万") == 125_000
    assert parse_heat("1.2亿") == 120_000_000
    assert parse_heat("3.4w") == 34_000
    assert parse_heat(None) is None
    assert parse_heat("热门") is None


def test_parse_published_at_ms_and_seconds() -> None:
    ms = 1_765_600_000_000
    seconds = 1_765_600_000
    assert parse_published_at(ms) == datetime.fromtimestamp(seconds, tz=UTC)
    assert parse_published_at(seconds) == datetime.fromtimestamp(seconds, tz=UTC)
    assert parse_published_at("2026-12-13T10:00:00Z") == datetime(2026, 12, 13, 10, 0, tzinfo=UTC)
    assert parse_published_at(None) is None
    assert parse_published_at("not-a-date") is None
