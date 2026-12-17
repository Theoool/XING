"""事件语义向量纯函数测试：输入文本、余弦、校准与 score_lead 语义项。"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

from xing.services.event_embedding import cosine, embedding_text, semantic_score
from xing.services.lead_relevance import LeadContext, score_lead, semantic_match

_NOW = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)


def _score(ctx: LeadContext, *, semantic: float | None = None):
    return score_lead(
        ctx=ctx,
        title="养老金追缴风波",
        summary=None,
        source_type="NEWS",
        source_kind="MEDIA",
        occurred_at=_NOW,
        url="https://example.test/a",
        now=_NOW,
        semantic=semantic,
    )


def test_embedding_text_joins_strips_and_truncates() -> None:
    assert embedding_text(" 标题 ", " 摘要 内容 ") == "标题 摘要 内容"
    assert embedding_text("标题", None) == "标题"
    assert embedding_text(None, "摘要") == "摘要"
    assert embedding_text(None, None) == ""
    assert len(embedding_text("x" * 400, "y" * 400)) == 500


def test_cosine_handles_orthogonal_zero_and_mismatch() -> None:
    assert cosine([1.0, 0.0], [1.0, 0.0]) == 1.0
    assert cosine([1.0, 0.0], [0.0, 1.0]) == 0.0
    assert cosine([0.0, 0.0], [1.0, 0.0]) == 0.0
    assert cosine([1.0], [1.0, 2.0]) == 0.0
    assert cosine([], [1.0]) == 0.0


def test_semantic_score_clamps_and_is_linear_in_range() -> None:
    assert semantic_score(0.1) == 0.0
    assert semantic_score(0.20) == 0.0
    assert semantic_score(0.75) == 1.0
    assert semantic_score(0.95) == 1.0
    assert semantic_score((0.20 + 0.75) / 2) == 0.5


def test_semantic_match_requires_context_and_event_vectors() -> None:
    ctx = LeadContext(query_vector=[1.0, 0.0])
    assert semantic_match(ctx, SimpleNamespace(embedding=[1.0, 0.0])) == 1.0
    assert semantic_match(ctx, SimpleNamespace(embedding=None)) is None
    assert semantic_match(LeadContext(), SimpleNamespace(embedding=[1.0, 0.0])) is None
    # 无关向量映射到 0 分而不是负分
    assert semantic_match(ctx, SimpleNamespace(embedding=[0.0, 1.0])) == 0.0


def test_without_semantic_behavior_is_unchanged() -> None:
    ctx = LeadContext(brief_terms={"题材": 0.3})
    base = _score(ctx, semantic=None)
    assert base.semantic is None
    assert _score(ctx) == base
    # 语义 0 分是「有信号但没相似度」，不能拉低原有词表匹配
    assert _score(ctx, semantic=0.0).profile_match == base.profile_match


def test_semantic_alone_can_make_lead_suitable_and_is_recorded() -> None:
    ctx = LeadContext()  # 无画像 / 战略 / 资产词表命中
    without = _score(ctx, semantic=None)
    assert without.suitable is False
    assert not any(reason.startswith("语义相近") for reason in without.reasons)

    matched = _score(ctx, semantic=0.8)
    assert matched.suitable is True
    assert matched.semantic == 0.8
    assert matched.personal_fit > without.personal_fit
    assert any(reason.startswith("语义相近") for reason in matched.reasons)


def test_semantic_below_threshold_does_not_claim_related_reason() -> None:
    low = _score(LeadContext(), semantic=0.3)
    assert low.suitable is False
    assert low.semantic == 0.3
    assert not any(reason.startswith("语义相近") for reason in low.reasons)


def test_semantic_is_clamped_to_unit_interval() -> None:
    ctx = LeadContext()
    assert _score(ctx, semantic=1.5).semantic == 1.0
    assert _score(ctx, semantic=-0.4).semantic == 0.0
