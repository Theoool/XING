"""聚合重建的不变量。

这三条守的是一次真实的数据事故：同一个「中国和老挝警方…」在 75 分钟里长出
4 条 cluster（分别含 5/4/3/2 个事件），因为簇 key 取自窗口内最早事件的 URL，
窗口一滑动 key 就变，而旧簇的 last_seen_at 落在窗口外、永远删不掉。
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from xing.models.event import ExternalEvent
from xing.services import cluster_service as service
from xing.services.cluster_service import _DraftCluster


def _event(
    discovered_at: datetime,
    *,
    source: object | None = None,
    title: str = "同一件事",
    summary: str | None = None,
    url: str = "https://example.com/a",
) -> ExternalEvent:
    return ExternalEvent(
        id=uuid4(),
        workspace_id=uuid4(),
        source_type="RSS",
        external_id=str(uuid4()),
        title=title,
        summary=summary,
        url=url,
        rss_source_id=source,
        feed_kind="ARTICLE",
        discovered_at=discovered_at,
    )


def test_same_title_merges_even_when_summaries_differ():
    """同题不同摘要是常态：只看「标题+摘要」的 Jaccard 会把它们判成两条。"""
    now = datetime.now(UTC)
    title = "马来西亚东海岸铁路首段工程正式开通运营"
    first = _event(
        now - timedelta(hours=6),
        title=title,
        summary="铁路全长六百多公里，连接东海岸主要城市。",
        url="https://example.com/1",
    )
    second = _event(
        now - timedelta(hours=1),
        title=title,
        summary="通车后两地通行时间缩短至四小时，货运能力提升。",
        url="https://example.com/2",
    )

    drafts = service._build_drafts([first, second])

    assert len(drafts) == 1
    assert len(drafts[0].events) == 2


def test_same_title_far_apart_stays_separate():
    """同名每日专栏不能跨周合并成一条事件。

    两期标题相同、摘要不同；标题规则必须被时间半径挡住。
    """
    now = datetime.now(UTC)
    title = "瞎扯 · 如何正确地吐槽"
    old = _event(
        now - timedelta(days=5),
        title=title,
        summary="本周吐槽了加班、地铁和周一早会，以及那些永远开不完的会。",
        url="https://example.com/old",
    )
    new = _event(
        now - timedelta(hours=1),
        title=title,
        summary="这一期聊的是租房、装修和邻居半夜的脚步声，还有物业的回复模板。",
        url="https://example.com/new",
    )

    drafts = service._build_drafts([old, new])

    assert len(drafts) == 2


def _draft(key: str, events: list[ExternalEvent]) -> _DraftCluster:
    return _DraftCluster(
        key=key,
        title="同一件事",
        summary=None,
        tokens={"同一件事"},
        title_sets=[({"同一件事"}, events[0].discovered_at)],
        events=events,
    )


def test_draft_adopts_the_key_its_events_already_belong_to():
    """窗口滑动不该改变归属：沿用旧 key，而不是按最早事件重新生成。"""
    now = datetime.now(UTC)
    events = [_event(now - timedelta(hours=8)), _event(now - timedelta(hours=2))]
    draft = _draft("https://example.com/newest-event", events)
    batch = [draft]

    service._adopt_keys(batch, {events[0].id: "https://example.com/story"})

    assert batch[0].key == "https://example.com/story"


def test_adoption_takes_the_majority_and_breaks_ties_by_oldest_event():
    now = datetime.now(UTC)
    events = [_event(now - timedelta(hours=i)) for i in range(4)]
    draft = _draft("generated", events)
    # 3 条属于 A，1 条属于 B → 取 A
    service._adopt_keys([draft], {events[0].id: "B", events[1].id: "A", events[2].id: "A"})
    assert draft.key == "A"

    # 平票时取「最早出现」的那条事件所属的 key
    tie = _draft("generated", events)
    service._adopt_keys([tie], {events[0].id: "OLD", events[1].id: "NEWER"})
    assert tie.key == "OLD"


def test_drafts_sharing_a_key_are_merged():
    """同一 key 不能出现两行：ON CONFLICT DO UPDATE 会拒绝同一批里的重复键。"""
    now = datetime.now(UTC)
    left = _draft("same", [_event(now - timedelta(hours=3))])
    right = _draft("same", [_event(now - timedelta(hours=1))])

    merged = service._merge_same_key([left, right])

    assert len(merged) == 1
    assert len(merged[0].events) == 2


def test_single_event_cluster_is_not_automatically_hot():
    """单条事件的扩散速度必须接近 0 —— 旧公式恒为 0.667，等于把发布时间当热度。"""
    now = datetime.now(UTC)
    single = _draft("k1", [_event(now - timedelta(minutes=10), source=uuid4())])
    values = service._cluster_values(uuid4(), single, {}, now, set(), set())

    assert float(values["velocity_score"]) < 0.4


def test_spread_across_recent_sources_raises_velocity():
    now = datetime.now(UTC)
    events = [_event(now - timedelta(hours=1), source=uuid4()) for _ in range(4)]
    spreading = _draft("k2", events)
    values = service._cluster_values(uuid4(), spreading, {}, now, set(), set())

    assert float(values["velocity_score"]) > 0.7
    assert values["source_count"] == 4
