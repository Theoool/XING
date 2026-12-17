"""相关性加权：语料稀有度（IDF）与标题优先。

对应两个实测泄漏点：
1. 泛词（到处都出现）把不相干线索顶到前面；
2. 摘要里顺带提一句和标题直接命中拿到同样权重。
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from xing.services.lead_relevance import LeadContext, build_corpus, score_lead

_NOW = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)


def _score(ctx: LeadContext, *, title: str, summary: str | None = None) -> float:
    return score_lead(
        ctx=ctx,
        title=title,
        summary=summary,
        source_type="NEWS",
        source_kind="MEDIA",
        occurred_at=_NOW,
        url=f"https://example.test/{uuid4()}",
        now=_NOW,
    ).profile_match


def test_common_term_weighs_less_than_rare_term_in_corpus() -> None:
    ctx = LeadContext(brief_terms={"泛词": 0.3, "稀缺词": 0.3})
    ctx.corpus = build_corpus(["泛词 每天都在说"] * 20 + ["稀缺词 只出现一次"])

    common = _score(ctx, title="泛词又来了")
    rare = _score(ctx, title="稀缺词出现了")
    assert rare > common > 0


def test_without_corpus_rarity_is_neutral() -> None:
    ctx = LeadContext(brief_terms={"泛词": 0.3, "稀缺词": 0.3})
    assert _score(ctx, title="泛词又来了") == _score(ctx, title="稀缺词出现了")


def test_title_hit_beats_summary_hit() -> None:
    ctx = LeadContext(brief_terms={"通勤": 0.3})

    in_title = _score(ctx, title="通勤路上遇到的事", summary="无关")
    in_summary = _score(ctx, title="今天发生的事", summary="同事聊到通勤")
    assert in_title > in_summary > 0


def test_corpus_rarity_bounds() -> None:
    docs = ["AI 芯片 出口"] * 10 + ["体检 报告"]
    corpus = build_corpus(docs)
    assert corpus.rarity("体检") == 1.0
    assert 0.15 <= corpus.rarity("ai") < 0.5
    assert corpus.rarity("从未出现的词") == 1.0
