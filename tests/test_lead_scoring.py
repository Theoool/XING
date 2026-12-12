"""打分公式的契约。

这三条守的是「写入分与读取分是同一个数」。旧实现各写一份：
写入 rank = 0.4*hot + 0.6*(0.3*strategy + 0.2*profile)，读取
relevance = 0.5*fit + 0.3*strategy + 0.2*profile，于是 SQL 按写入分预筛
300 条、页面按读取分排序，好线索在预筛阶段就被丢掉了。
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

from xing.models.event import ExternalEvent
from xing.models.rss import RssSource
from xing.services import cluster_service as service
from xing.services import lead_cluster_service as leads
from xing.services.cluster_service import _DraftCluster


def _source(
    url: str,
    *,
    category: str | None = None,
    authority: str | None = None,
    platform: str = "RSS",
    feed_kind: str = "ARTICLE",
) -> RssSource:
    return RssSource(
        id=uuid4(),
        workspace_id=uuid4(),
        name=url,
        url=url,
        category=category,
        source_platform=platform,
        feed_kind=feed_kind,
        created_by=uuid4(),
        authority=Decimal(authority) if authority is not None else None,
    )


def _event(
    source: RssSource,
    *,
    hours_ago: float = 1.0,
    title: str = "某地轨道交通开通运营",
) -> ExternalEvent:
    return ExternalEvent(
        id=uuid4(),
        workspace_id=uuid4(),
        source_type="RSS",
        external_id=str(uuid4()),
        title=title,
        url=f"https://example.com/{uuid4()}",
        rss_source_id=source.id,
        feed_kind=source.feed_kind,
        discovered_at=datetime.now(UTC) - timedelta(hours=hours_ago),
    )


def _values(sources: list[RssSource], *, assets: dict | None = None, titles: dict | None = None):
    events = [_event(source) for source in sources]
    draft = _DraftCluster(
        key=f"k-{uuid4()}",
        title=events[0].title,
        summary=None,
        tokens={"轨道交通"},
        events=events,
    )
    return service._cluster_values(
        uuid4(),
        draft,
        {source.id: source for source in sources},
        datetime.now(UTC),
        set(),
        set(),
        assets or {},
        titles or {},
    )


# ------------------------------------------------------------ 来源权威度


def test_explicit_authority_wins_over_inference():
    """填了 authority 就用它，推断规则不该覆盖人工判断。"""
    source = _source("https://example.com/feed", authority="0.62")
    assert service._source_weight(source) == 0.62


def test_authority_inferred_by_host_kind_and_platform():
    """五档推断：机构媒体 / 行业 / 社区 / 博客 / 未知，各走各的依据。"""
    assert service._source_weight(_source("https://www.thepaper.cn/feed")) == 1.0
    assert service._source_weight(_source("https://36kr.com/feed")) == 0.9
    assert service._source_weight(_source("https://www.zhihu.com/rss")) == 0.75
    assert service._source_weight(_source("https://someone.github.io/atom.xml")) == 0.5
    assert service._source_weight(_source("https://unknown-site.example/feed")) == 0.4
    # 热榜反映讨论量而非事实核实，按社区档；公众号按行业档起步。
    assert service._source_weight(_source("https://x/feed", feed_kind="HOT_LIST")) == 0.75
    assert service._source_weight(_source("https://x/feed", platform="WECHAT")) == 0.9
    # 播客没有编辑流程
    assert service._source_weight(_source("https://x/feed", category="播客")) == 0.5
    # 没有源的事件不能静默计零
    assert service._source_weight(None) == service.AUTHORITY_UNKNOWN


def test_coverage_is_weighted_not_counted():
    """5 家个人博客转载 ≠ 5 家机构媒体独立报道。"""
    blogs = [_source(f"https://blog{i}.github.io/atom.xml") for i in range(5)]
    media = [
        _source(url)
        for url in (
            "https://www.thepaper.cn/feed",
            "https://www.caixin.com/feed",
            "https://www.reuters.com/feed",
            "https://www.yicai.com/feed",
            "https://www.36kr.com/feed",
        )
    ]

    blog_values = _values(blogs)
    media_values = _values(media)

    # 5 × 0.5 / 5 = 0.5；权威 4 × 1.0 + 行业 1 × 0.9 = 4.9 → 0.98
    assert float(blog_values["coverage_score"]) == pytest.approx(0.5, abs=1e-4)
    assert float(media_values["coverage_score"]) == pytest.approx(0.98, abs=1e-4)
    # 来源条数相同，覆盖度必须不同 —— 这就是旧实现的错误所在
    assert blog_values["source_count"] == media_values["source_count"] == 5


# ------------------------------------------------------------ 资产匹配与公式


def test_asset_match_is_computed_at_write_time():
    """建簇时就要算资产匹配：文档 §6.6 的 hot 含 0.10 × asset_match。"""
    source = _source("https://www.thepaper.cn/feed")
    empty = _values([source])
    assert float(empty["asset_match_score"]) == 0.0

    asset_id = uuid4()
    # 资产词取标题分词后的真实形态：_tier 要求至少命中 2 个词才算有交集，
    # 少于两个词时 _fit 会（正确地）返回 NONE。
    hard_coded = {asset_id: {"轨道交通", "开通", "运营"}}
    titles = {asset_id: "东海岸铁路"}
    matched = _values([source], assets=hard_coded, titles=titles)

    assert float(matched["asset_match_score"]) > 0
    assert float(matched["hot_score"]) > float(empty["hot_score"])
    assert float(matched["relevance_score"]) > float(empty["relevance_score"])


def test_written_scores_follow_the_shared_formula():
    """写入的 hot / relevance / rank 必须由同一组函数算出。"""
    sources = [_source("https://www.thepaper.cn/feed"), _source("https://36kr.com/feed")]
    asset_id = uuid4()
    values = _values(
        sources,
        assets={asset_id: {"轨道交通", "开通运营"}},
        titles={asset_id: "东海岸铁路"},
    )

    hot = float(values["hot_score"])
    relevance = float(values["relevance_score"])
    assert float(values["rank_score"]) == pytest.approx(
        leads.compose_rank(hot, relevance), abs=2e-4
    )
    assert relevance == pytest.approx(
        leads.compose_relevance(
            float(values["asset_match_score"]),
            float(values["strategy_match_score"]),
            float(values["profile_match_score"]),
        ),
        abs=2e-4,
    )


def test_hot_keeps_the_asset_weight_from_the_doc():
    """hot 的五项权重必须和为 1，且资产项确实是 0.10。"""
    base = leads.compose_hot(0.4, 0.2, 0.1, 0.5, 0.0)
    with_asset = leads.compose_hot(0.4, 0.2, 0.1, 0.5, 1.0)
    assert with_asset - base == pytest.approx(0.10, abs=1e-4)
    # 全 1 的极端值可以到 1.0，说明权重确实归一
    assert leads.compose_hot(1.0, 1.0, 1.0, 1.0, 1.0) == 1.0
