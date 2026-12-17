"""统一发现页推荐：三路候选 → 同一把尺子打分 → 跨来源去重 → 多样性重排。

旧实现是「按 40/40/20 配额各取几条再交错」，问题不在比例，而在三件事：

1. **分数不可比**：资产分是 ``score/100``，匹配分是四因子加权，热点分直接是
   ``heat``。三个 0.6 含义不同，混在一起排序只是把来源顺序伪装成排名。
2. **配额决定上限**：某一路即使全是 0.2 的弱候选，也会占掉 40% 的坑位；
   另一路有 0.9 的强候选也只能按配额让位。
3. **去重只认精确标题**：同一事件在微博 / 新闻 / 旧文里换了措辞就会重复出现，
   而 ``cluster_id`` 这个现成的同题聚类没有被用上。

这里把三路都投影到同一组可解释的轴：

* ``fit``        与账号 / IP / 资产 / 战略的契合度（0~1）
* ``momentum``   新鲜度与热度势头（0~1）；资产的 ``novelty_score`` 同轴
* ``confidence`` 证据强度 / 可写程度（0~1）

统一分 ``score`` 是三者固定权重的线性组合，含义对三路完全一致。排名先按
统一分，再做两件事：

* **跨来源去重**：``event_id`` / ``cluster_id`` / 归一化标题任一相同即合并，
  保留分数更高的那条；
* **MMR 多样性重排**：每轮选 ``lambda * score - (1-lambda) * 与已选最高相似度``
  最大者，同时限制单一来源占比，避免资产或热点某一路刷屏；
* **历史反馈先验**：按栏目历史采纳率给线索的 ``fit`` 乘 0.85~1.15 的有界系数
  （``feedback_prior``），无历史时恒为 1.0，不影响冷启动。

没有再按旧分数体系调权重：权重只是最后一步，前面的分数口径统一了，排序才
有可解释性。
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.config import settings
from xing.schemas.creative import RecommendationOut
from xing.services import brief_service, creative_service, feedback_prior, lead_service

# ------------------------------------------------------------------ 统一打分

#: 统一分权重。三路共用，不允许任何一路单独开小灶。
_W_FIT = 0.45
_W_MOMENTUM = 0.35
_W_CONFIDENCE = 0.20

#: 未判定线索的置信度中性值。给 0 会让「还没判」等同于「判为无关」。
_UNJUDGED_CONFIDENCE = 0.30

#: MMR 里「相关性 vs 多样性」的权衡，越大越偏向高分。
_MMR_LAMBDA = 0.75

#: 单一来源最多占结果列表的比例。超过时优先选其他来源，其他来源枯竭才放行。
_MAX_SOURCE_SHARE = 0.60

_TITLE_NOISE = re.compile(
    r"[\s\u3000，。！？、；：·…—\-–—|丨/\\（）()【】\[\]「」“”\"'‘’]+"
)


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, value))


def utility_score(*, fit: float, momentum: float, confidence: float) -> float:
    """三轴合成统一分。入参按 0~1 理解为「本身已超界」，这里只做截断。"""
    return round(
        _W_FIT * _clamp01(fit)
        + _W_MOMENTUM * _clamp01(momentum)
        + _W_CONFIDENCE * _clamp01(confidence),
        4,
    )


# ------------------------------------------------------------------ 去重 / 多样性


def _title_key(title: str | None) -> str:
    return _TITLE_NOISE.sub("", (title or "").lower())


def _bigrams(text: str) -> set[str]:
    if not text:
        return set()
    if len(text) == 1:
        return {text}
    return {text[index : index + 2] for index in range(len(text) - 1)}


def title_similarity(left: str, right: str) -> float:
    """标题二元组 Jaccard。中文不需要分词，字数越长越稳定。"""
    a = _bigrams(_title_key(left))
    b = _bigrams(_title_key(right))
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


@dataclass(slots=True)
class _Candidate:
    item: RecommendationOut
    cluster_id: str | None = None


def dedupe_candidates(candidates: list[_Candidate]) -> list[_Candidate]:
    """按统一分从高到低去重：event / cluster / 归一化标题任一相同即合并。"""
    ordered = sorted(candidates, key=lambda c: c.item.score, reverse=True)
    seen_events: set[str] = set()
    seen_clusters: set[str] = set()
    seen_titles: set[str] = set()
    kept: list[_Candidate] = []
    for candidate in ordered:
        item = candidate.item
        key_title = _title_key(item.title)
        if item.event_id and item.event_id in seen_events:
            continue
        if candidate.cluster_id and candidate.cluster_id in seen_clusters:
            continue
        if key_title and key_title in seen_titles:
            continue
        kept.append(candidate)
        if item.event_id:
            seen_events.add(item.event_id)
        if candidate.cluster_id:
            seen_clusters.add(candidate.cluster_id)
        if key_title:
            seen_titles.add(key_title)
    return kept


def select_recommendations(candidates: list[_Candidate], *, limit: int) -> list[RecommendationOut]:
    """去重后做 MMR 重排并限制单一来源占比。"""
    if limit <= 0:
        return []
    remaining = dedupe_candidates(candidates)
    max_per_source = max(1, math.ceil(limit * _MAX_SOURCE_SHARE))
    source_counts: dict[str, int] = {}
    selected: list[_Candidate] = []

    while remaining and len(selected) < limit:
        eligible = [
            cand
            for cand in remaining
            if source_counts.get(cand.item.source, 0) < max_per_source
        ]
        if not eligible:
            # 其他来源已经枯竭：宁可打破占比，也不让结果页空着。
            eligible = remaining

        best_index = 0
        best_value = float("-inf")
        for index, cand in enumerate(eligible):
            redundancy = max(
                (title_similarity(cand.item.title, chosen.item.title) for chosen in selected),
                default=0.0,
            )
            value = _MMR_LAMBDA * cand.item.score - (1 - _MMR_LAMBDA) * redundancy
            if value > best_value:
                best_value, best_index = value, index

        chosen = eligible[best_index]
        selected.append(chosen)
        source_counts[chosen.item.source] = source_counts.get(chosen.item.source, 0) + 1
        remaining = [cand for cand in remaining if cand is not chosen]

    return [candidate.item for candidate in selected]


# ------------------------------------------------------------------ 三路候选


def _lead_reasons(item) -> list[str]:
    reasons = list(item.match_reasons or [])
    if item.verdict and item.verdict.reason:
        reasons.append(item.verdict.reason)
    if item.verdict and item.verdict.evidence:
        reasons.append(f"原文：{item.verdict.evidence}")
    return reasons[:3]


_Action = Literal["PROMOTE", "RESEARCH", "OBSERVE", "SAVE"]
_LeadSource = Literal["MATCH", "HOT"]


def _level_for(tier: str | None, *, source: _LeadSource) -> tuple[str, _Action]:
    if tier == "topic":
        return ("READY", "RESEARCH") if source == "MATCH" else ("HOT", "RESEARCH")
    if tier == "material":
        return ("MATERIAL", "SAVE") if source == "MATCH" else ("HOT_MATERIAL", "SAVE")
    return "OBSERVE", "OBSERVE"


async def build_recommendations(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    limit: int = 10,
) -> list[RecommendationOut]:
    # 候选池要比结果大一截：去重与 MMR 都需要「被淘汰后还有替补」。
    fetch_limit = max(limit * 3, 12)

    brief = await brief_service.get_brief(session, workspace_id, allow_compile=False)
    # 历史反馈先验：按栏目采纳率给 fit 一个 0.85~1.15 的有界修正；无历史时恒为 1.0。
    prior = await feedback_prior.load(
        session, workspace_id=workspace_id, brief_version=brief.version
    )
    pillar_names = {str(p.get("id")): str(p.get("name") or "") for p in brief.pillars}
    assets = await creative_service.list_asset_candidates(
        session, workspace_id=workspace_id, limit=fetch_limit
    )
    matches = await lead_service.list_leads(
        session,
        workspace_id=workspace_id,
        brief=brief,
        kind="match",
        limit=fetch_limit,
        hours=settings.lead_match_window_hours,
        judge=False,
    )
    hot = await lead_service.list_leads(
        session,
        workspace_id=workspace_id,
        brief=brief,
        kind="hot",
        limit=fetch_limit,
        hours=settings.lead_hot_window_hours,
        judge=False,
    )

    candidates: list[_Candidate] = []

    # 资产派生：fit=匹配分，momentum=新颖度，confidence=安全与省力程度（0~1）。
    for asset in assets:
        fit = _clamp01(asset.fit_score / 100)
        momentum = _clamp01(asset.novelty_score / 100)
        confidence = 0.6 * _clamp01(1 - asset.risk_score / 100) + 0.4 * _clamp01(
            1 - asset.effort_score / 100
        )
        candidates.append(
            _Candidate(
                item=RecommendationOut(
                    source="ASSET",
                    id=str(asset.id),
                    source_id=str(asset.id),
                    title=asset.title,
                    summary=asset.one_liner,
                    score=utility_score(
                        fit=fit, momentum=momentum, confidence=confidence
                    ),
                    fit_score=round(fit, 4),
                    momentum_score=round(momentum, 4),
                    tier="READY",
                    action="PROMOTE",
                    reasons=[
                        f"信号：{' / '.join(asset.signal_types) or '未标注'}",
                        f"来源 {len(asset.source_assets)} 篇资产",
                        f"拟合 {asset.fit_score}，新颖 {asset.novelty_score}",
                    ],
                    promoted_topic_id=(
                        str(asset.promoted_topic_id) if asset.promoted_topic_id else None
                    ),
                )
            )
        )

    # 外部线索：匹配线与热点线共用同一组轴，只是置信度的缺省值不同。
    lead_batches: list[tuple[_LeadSource, list]] = [("MATCH", matches), ("HOT", hot)]
    for source, leads in lead_batches:
        for lead in leads:
            verdict = lead.verdict
            pillar_id = verdict.pillar_id if verdict is not None else None
            prior_factor = prior.factor(pillar_id)
            fit = _clamp01(lead.personal_fit * prior_factor)
            momentum = _clamp01(lead.heat)
            confidence = (
                _clamp01(float(verdict.confidence))
                if verdict is not None
                else _UNJUDGED_CONFIDENCE
            )
            level, action = _level_for(verdict.tier if verdict else None, source=source)
            reasons = _lead_reasons(lead)
            if not reasons:
                reasons = [f"热度 {round(lead.heat * 100)}"]
            if prior_factor != 1.0:
                note = prior.reason(pillar_id, pillar_names.get(str(pillar_id)))
                if note:
                    reasons = [*reasons, note][:3]
            candidates.append(
                _Candidate(
                    item=RecommendationOut(
                        source=source,
                        id=str(lead.event_id),
                        source_id=str(lead.event_id),
                        title=lead.title,
                        summary=lead.summary,
                        score=utility_score(
                            fit=fit, momentum=momentum, confidence=confidence
                        ),
                        fit_score=round(fit, 4),
                        momentum_score=round(momentum, 4),
                        tier=level,
                        action=action,
                        reasons=reasons,
                        event_id=str(lead.event_id),
                        verdict_id=str(verdict.id) if verdict else None,
                        verdict_status=verdict.status if verdict else None,
                    ),
                    cluster_id=str(lead.cluster_id) if lead.cluster_id else None,
                )
            )

    return select_recommendations(candidates, limit=limit)
