"""线索打分的不变量：没达到档位就不能算命中。

这几条保护的是一次真实事故 —— 发现页把「与任一资产共享一个词」的时政新闻
标成可写线索，原因是 ``_fit`` 在 tier=NONE 时仍然把命中的词回传给下游，
下游又把词数算进了相关性。分数看起来有值，但那个值没有任何含义。
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.services import lead_cluster_service as service


def test_fit_returns_no_terms_when_no_asset_qualifies():
    asset_id = uuid4()
    assets = {asset_id: {"热情", "分手"}}
    titles = {asset_id: "越热情越易分手"}

    score, matched_id, terms, reason, tier = service._fit(
        "巴勒斯坦与真正的伙伴",
        "双方就地区局势交换意见",
        assets,
        titles,
        tokens=({"巴勒斯坦", "伙伴"}, {"地区", "局势"}),
    )

    assert tier == "NONE"
    assert score == 0.0
    assert matched_id is None
    # 关键：词必须清空，否则下游会把「失败的结果」当成命中
    assert terms == set()
    assert "不适合写" in reason


def test_fit_keeps_terms_when_tier_is_real():
    asset_id = uuid4()
    assets = {asset_id: {"远程", "信任"}}
    titles = {asset_id: "远程办公的信任折扣"}

    score, matched_id, terms, _reason, tier = service._fit(
        "远程协作", "", assets, titles, tokens=({"远程", "信任"}, set())
    )

    assert tier == "STRONG"
    assert matched_id == asset_id
    assert terms == {"远程", "信任"}
    assert score > 0


def test_phrase_is_added_whole_and_not_split_into_two_char_tokens():
    """主题名不再拆成 2 字词 —— 拆完「现场」「观影」就能单独凑出相关性。"""
    terms: set[str] = set()
    service._add_phrase(terms, "中年处境")

    assert "中年处境" in terms
    assert "中年" not in terms
    assert "处境" not in terms


def test_vocab_score_weights_specific_phrase_above_two_char_word():
    specific, _ = service._vocab_score(
        "中年处境的现场", "", {"中年处境"}, set(), {"中年处境"}
    )
    generic, _ = service._vocab_score("中年处境的现场", "", {"现场"}, set(), {"现场"})

    assert specific > generic
    assert generic < 0.2


# ---------------------------------------------------------------- 接口契约


@pytest.fixture
async def workspace(client):
    created = await client.post(
        "/api/v1/workspaces", json={"name": f"leads-{uuid4()}"}
    )
    assert created.status_code == 201, created.text
    workspace = created.json()
    yield workspace
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(
            text("delete from workspaces where id = :id"), {"id": workspace["id"]}
        )
    await admin.dispose()


async def test_hot_and_match_defaults_do_not_500(client, workspace) -> None:
    """tier 不传时必须能解析：hot 默认不筛，match 默认只给 STRONG。

    这条守的是「默认值随 kind 变化」这个约定 —— 它一旦写错，
    发现页两个 tab 会有一个直接 422/500。
    """
    base = f"/api/v1/workspaces/{workspace['id']}/lead-clusters"
    for kind in ("hot", "match"):
        response = await client.get(base, params={"kind": kind})
        assert response.status_code == 200, response.text
        assert response.json() == []
