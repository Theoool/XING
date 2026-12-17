"""线索相关性评分：把 IP 画像、内容支柱、战略、资产和风格放在同一把尺子上。

热点线索和匹配线索原来各算各的：
- hot_topic_service 只看资产 token 交集；
- topic_service 只看战略配置字符串的精确子串。

加入社媒后，前者被社媒热度带偏，后者因为整句匹配几乎恒为 0。
这个模块只做纯计算 + 一次上下文加载，两个入口共用，避免再次漂移。
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any
from uuid import UUID

import jieba
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.models.content import Content
from xing.models.lead import WorkspaceBrief
from xing.models.profile import IpContentPillar, IpProfile, PillarStatus
from xing.models.strategy import Strategy, StrategyStatus
from xing.models.taxonomy import ContentAssetTag, ContentTag
from xing.services import event_embedding

_STOP = {
    "这个", "那个", "我们", "你们", "他们", "因为", "所以", "但是", "可以",
    "不是", "没有", "一个", "以及", "对于", "关于", "如何", "什么", "现在",
    "今天", "已经", "正在", "还是", "就是", "这种", "那种", "自己",
    "一条", "一次", "一点", "一种", "一下", "不过", "这些",
    "那些", "东西", "事情", "问题", "时候", "地方", "方式", "状态", "价值",
    "关系", "工作", "生活", "内容", "用户", "技术", "体系", "外部", "强调",
    "保持", "增强", "重新", "发生", "带来", "提供", "基于", "具体", "官方",
    "当前", "优先", "升级", "参数", "数据", "公司", "市场", "产品", "平台",
    "服务", "系统", "模式", "能力", "通过", "进行", "实现", "需要", "应该",
    "可能", "因此", "其中", "同时", "并且", "或者", "如果", "虽然", "然而",
}
_TOKEN_RE = re.compile(r"[\u4e00-\u9fffA-Za-z0-9]{2,}")

_SOURCE_WEIGHT = {
    "NEWS": 1.0,
    "RSS": 0.92,
    "API": 0.82,
    "MANUAL": 0.72,
    "SOCIAL": 0.55,
    "OTHER": 0.55,
    "SEARCH": 0.35,
}
_KIND_WEIGHT = {
    "MEDIA": 1.0,
    "OFFICIAL": 0.96,
    "VESTED": 0.86,
    "UGC": 0.78,
    "UNKNOWN": 0.7,
}

#: 语料统计的样本上限：取最近的几百条就足以估「这个词是不是到处都有」。
_CORPUS_DOCS = 300
#: 每条文档只截取开头若干字符参与统计（标题 + 摘要开头）。
_CORPUS_CHARS = 240
#: 出现在所有文档里的词的相对权重下限，避免泛词权重归零以外的抖动。
_MIN_RARITY = 0.15
#: 命中摘要而非标题时的折算系数。标题命中是更强的信号。
_SUMMARY_FACTOR = 0.6


def corpus_texts(rows: Iterable[tuple[Any, ...]]) -> list[str]:
    """把 ``load_candidates`` 的事件行转成用于 DF 统计的纯文本。"""
    texts: list[str] = []
    for row in rows:
        event = row[0]
        title = getattr(event, "title", None) or ""
        summary = getattr(event, "summary", None) or ""
        texts.append(f"{title} {summary}")
    return texts


@dataclass(slots=True)
class Corpus:
    """候选语料的文档频次（按需计算）。

    与 BM25 的 IDF 同一目的：出现在每条候选里的词（「AI」「回应」）不应
    和只在这一条里出现的词（「体检报告」）拿到同样分量。这里不预扫全量：
    只有真正命中的词才去数「有多少条文档也在说它」。
    """

    texts: tuple[str, ...]
    _df: dict[str, int] = field(default_factory=dict)

    def rarity(self, term: str) -> float:
        """0.15~1.0；语料为空或词未出现时按 1.0（退化为不加权）。"""
        if not self.texts:
            return 1.0
        df = self._df.get(term)
        if df is None:
            df = sum(1 for text in self.texts if _contains_term(text, term))
            self._df[term] = df
        if df <= 0:
            return 1.0
        size = len(self.texts)
        max_idf = math.log1p((size + 1) / 2.0)
        if max_idf <= 0:
            return 1.0
        idf = math.log1p((size + 1) / (df + 1.0))
        return max(_MIN_RARITY, min(1.0, idf / max_idf))


def build_corpus(texts: Iterable[str]) -> Corpus:
    cleaned: list[str] = []
    for text in texts:
        value = (text or "").strip().lower()[:_CORPUS_CHARS]
        if value:
            cleaned.append(value)
        if len(cleaned) >= _CORPUS_DOCS:
            break
    return Corpus(texts=tuple(cleaned))


@lru_cache(maxsize=20_000)
def terms_of(text: str | None) -> set[str]:
    if not text:
        return set()
    return {
        token.lower()
        for token in jieba.cut(text)
        if len(token.strip()) >= 2
        and token.strip() not in _STOP
        and not token.strip().isdigit()
        and _TOKEN_RE.search(token.strip())
    }


def _walk_strings(value: Any) -> list[str]:
    out: list[str] = []
    if isinstance(value, str):
        text = value.strip()
        if len(text) >= 2:
            out.append(text)
    elif isinstance(value, (list, tuple, set)):
        for item in value:
            out.extend(_walk_strings(item))
    elif isinstance(value, dict):
        for item in value.values():
            out.extend(_walk_strings(item))
    return out


def _terms_from_any(value: Any) -> set[str]:
    result: set[str] = set()
    for text in _walk_strings(value):
        result |= terms_of(text)
    return result


def _contains_term(text: str, term: str) -> bool:
    """中文按子串命中；英文/数字要求词边界，避免 ``AI`` 命中 ``said``。"""
    if not term:
        return False
    if not term.isascii():
        return term in text
    start = 0
    size = len(term)
    while True:
        index = text.find(term, start)
        if index < 0:
            return False
        before = text[index - 1] if index > 0 else ""
        after = text[index + size] if index + size < len(text) else ""
        if not (before.isascii() and before.isalnum()) and not (
            after.isascii() and after.isalnum()
        ):
            return True
        start = index + 1


def _hit_factor(term: str, title: str, summary: str) -> float:
    """命中位置折算：标题命中记 1.0，仅摘要命中记 0.6，未命中 0。"""
    if _contains_term(title, term):
        return 1.0
    if summary and _contains_term(summary, term):
        return _SUMMARY_FACTOR
    return 0.0


def _overlap(
    title: str,
    summary: str,
    target_terms: set[str],
    *,
    full_at: float = 2.0,
    ctx: LeadContext | None = None,
) -> tuple[float, list[str]]:
    """用子串命中替代逐条分词，并按标题/摘要与词稀有度加权。

    目标词表本身就是从画像/战略/资产里分词得到的短语，再对每条新闻做一次
    jieba 分词（实测 48 小时 3000 条要 4.6 秒）没有额外收益。直接判断
    「短语是否出现在标题或摘要里」对中文更稳，也把单次排序压到亚秒级。

    计入语料 DF 后，到处都是的泛词只剩下限权重，只在这一条里出现的词拿
    满权重 —— 误顶到前面的通常是泛词，而不是真正相关的线索。
    """
    hits: list[tuple[float, str]] = []
    for term in target_terms:
        factor = _hit_factor(term, title, summary)
        if factor <= 0:
            continue
        rarity = ctx.rarity(term) if ctx is not None else 1.0
        hits.append((factor * rarity, term))
    if not hits:
        return 0.0, []
    hits.sort(key=lambda pair: (-pair[0], pair[1]))
    total = sum(weight for weight, _ in hits)
    return min(1.0, total / max(full_at, 0.01)), [term for _, term in hits]


def _weighted_overlap(
    title: str,
    summary: str,
    weighted: dict[str, float],
    *,
    full_at: float = 0.30,
    ctx: LeadContext | None = None,
) -> tuple[float, list[str]]:
    hits: list[tuple[float, str]] = []
    for term, base in weighted.items():
        if base <= 0:
            continue
        factor = _hit_factor(term, title, summary)
        if factor <= 0:
            continue
        rarity = ctx.rarity(term) if ctx is not None else 1.0
        hits.append((base * factor * rarity, term))
    if not hits:
        return 0.0, []
    hits.sort(key=lambda pair: (-pair[0], pair[1]))
    score = min(1.0, sum(weight for weight, _ in hits) / max(full_at, 0.01))
    return score, [term for _, term in hits]


@dataclass(slots=True)
class LeadContext:
    has_profile: bool = False
    has_strategy: bool = False
    profile_terms: set[str] = field(default_factory=set)
    strategy_terms: set[str] = field(default_factory=set)
    style_terms: set[str] = field(default_factory=set)
    banned_terms: set[str] = field(default_factory=set)
    pillar_terms: set[str] = field(default_factory=set)
    pillar_names: list[tuple[str, set[str], float]] = field(default_factory=list)
    brief_terms: dict[str, float] = field(default_factory=dict)
    asset_terms: dict[UUID, set[str]] = field(default_factory=dict)
    asset_titles: dict[UUID, str] = field(default_factory=dict)
    #: 候选语料统计；为 None 时所有词权重 1.0（退化为旧的纯命中计数）。
    corpus: Corpus | None = None
    #: 工作区兴趣文本（画像 + 战略 + 判据），用于算语义向量；为空表示不启用语义路。
    semantic_query: str | None = None
    #: 懒加载的兴趣向量；None 表示还没算或算失败（不当作 0 分）。
    query_vector: list[float] | None = None
    workspace_id: UUID | None = None

    def rarity(self, term: str) -> float:
        return self.corpus.rarity(term) if self.corpus is not None else 1.0


def _semantic_query_text(
    profile: IpProfile | None, strategy: Strategy | None, brief: WorkspaceBrief | None
) -> str | None:
    """把「我是谁 / 写什么方向 / 栏目要什么」压成一段用于向量化的短文本。

    不塞整份配置：标题规则、风险说明、口吻示例会把语义拉散。只取方向性字段，
    与词表口径（profile / strategy / brief）保持一致，但这里允许保留整句 —— 向量
    模型需要的是句意，不是分词结果。
    """
    parts: list[str] = []
    if brief is not None:
        parts.append(brief.identity or "")
        for pillar in brief.pillars or []:
            if not isinstance(pillar, dict):
                continue
            parts.append(str(pillar.get("name") or ""))
            must_have = pillar.get("must_have")
            if isinstance(must_have, (list, tuple)):
                parts.extend(str(x) for x in must_have[:4])
            terms = pillar.get("content_terms")
            if isinstance(terms, (list, tuple)):
                parts.extend(str(x) for x in terms[:8])
    if profile is not None:
        parts.extend(
            str(value or "")
            for value in (
                profile.positioning,
                profile.differentiation,
                profile.audience_pain,
                profile.target_audience,
                profile.domain,
            )
        )
    if strategy is not None and strategy.current_version is not None:
        config = strategy.current_version.strategy_config or {}
        system = config.get("strategy_config_for_system") or {}
        parts.append(str(system.get("content_directions") or ""))
        parts.append(str(system.get("positioning") or ""))
        parts.append(str(config.get("content_directions") or ""))
        parts.append(str(config.get("target_audience") or ""))
        if isinstance(config.get("positioning"), str):
            parts.append(config["positioning"])
        audience = config.get("audience")
        if isinstance(audience, dict):
            parts.append(str(audience.get("primary") or ""))
    text = " ".join(part.strip() for part in parts if part and part.strip())
    return text[:1500] or None


async def load_context(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    corpus: Iterable[str] | None = None,
) -> LeadContext:
    """加载 IP / 战略 / 资产词表；传入候选文本时同时建立 DF 统计。"""
    ctx = LeadContext()

    profile = await session.scalar(
        select(IpProfile).where(IpProfile.workspace_id == workspace_id)
    )
    if profile is not None:
        ctx.has_profile = True
        # display_name / bio 不进词表：前者是笔名，后者常是大段自我叙述，
        # 会带进大量泛词。定位、差异化、受众与痛点是可解释的匹配依据。
        ctx.profile_terms |= _terms_from_any(
            [
                profile.headline,
                profile.domain,
                profile.positioning,
                profile.differentiation,
                profile.target_audience,
                profile.audience_pain,
                profile.business_goal,
            ]
        )
        voice = profile.voice if isinstance(profile.voice, dict) else {}
        ctx.style_terms |= _terms_from_any(voice.get("tone"))
        ctx.style_terms |= _terms_from_any(
            voice.get("preferred_expressions") or voice.get("preferred")
        )
        ctx.banned_terms |= _terms_from_any(
            voice.get("banned_expressions") or voice.get("banned")
        )

        pillars = (
            await session.execute(
                select(IpContentPillar).where(
                    IpContentPillar.workspace_id == workspace_id,
                    IpContentPillar.profile_id == profile.id,
                    IpContentPillar.status == PillarStatus.ACTIVE,
                )
            )
        ).scalars().all()
        for pillar in pillars:
            names = terms_of(f"{pillar.name} {pillar.description or ''}")
            ctx.pillar_terms |= names
            ctx.pillar_names.append((pillar.name, names, float(pillar.weight or 0)))
        ctx.profile_terms |= ctx.pillar_terms

    strategy = await session.scalar(
        select(Strategy).where(
            Strategy.workspace_id == workspace_id,
            Strategy.status == StrategyStatus.ACTIVE,
        )
    )
    if strategy is not None and strategy.current_version is not None:
        ctx.has_strategy = True
        config = strategy.current_version.strategy_config or {}
        # 只取方向性字段。整包 config 会把标题规则、数字、风险说明、
        # 口吻示例全塞进词表，任何新闻都能命中两个泛词。
        system = config.get("strategy_config_for_system") or {}
        positioning = config.get("positioning")
        selected: list[Any] = [
            system.get("content_directions"),
            system.get("positioning"),
            (
                config.get("audience", {}).get("primary")
                if isinstance(config.get("audience"), dict)
                else None
            ),
            # 早期版本（以及 API 直接写入）的战略是扁平结构：
            # {"positioning": str, "content_directions": [...], "target_audience": [...]}。
            # 少了这三项，旧工作区的 relevance 会恒为 0。
            positioning if isinstance(positioning, str) else None,
            config.get("content_directions"),
            config.get("target_audience"),
        ]
        for cfg_pillar in config.get("pillars") or []:
            if isinstance(cfg_pillar, dict):
                selected.append(cfg_pillar.get("name"))
        ctx.strategy_terms |= _terms_from_any(selected)

    brief = await session.scalar(
        select(WorkspaceBrief).where(
            WorkspaceBrief.workspace_id == workspace_id,
            WorkspaceBrief.is_active.is_(True),
        )
    )
    if brief is not None:
        for brief_pillar in brief.pillars or []:
            if not isinstance(brief_pillar, dict):
                continue
            raw_share = brief_pillar.get("share")
            try:
                share = float(str(raw_share)) if raw_share is not None else 0.0
            except ValueError:
                share = 0.0
            raw_terms = brief_pillar.get("content_terms")
            if not isinstance(raw_terms, (list, tuple)):
                continue
            for term in raw_terms:
                text = str(term).strip().lower()
                if len(text) >= 2:
                    ctx.brief_terms[text] = max(ctx.brief_terms.get(text, 0.0), share)

    contents = (
        await session.execute(
            select(Content).where(
                Content.workspace_id == workspace_id,
                Content.deleted_at.is_(None),
                Content.status != "ARCHIVED",
            )
        )
    ).scalars().all()
    tag_rows = (
        await session.execute(
            select(ContentAssetTag.content_id, ContentTag.name)
            .join(ContentTag, ContentTag.id == ContentAssetTag.tag_id)
            .where(ContentAssetTag.workspace_id == workspace_id)
        )
    ).all()
    tags_by_content: dict[UUID, list[str]] = {}
    for content_id, tag_name in tag_rows:
        tags_by_content.setdefault(content_id, []).append(tag_name)
    for content in contents:
        ctx.asset_titles[content.id] = content.title
        blob = " ".join(
            [
                content.title or "",
                content.summary or "",
                *tags_by_content.get(content.id, []),
            ]
        )
        ctx.asset_terms[content.id] = terms_of(blob)

    if corpus is not None:
        ctx.corpus = build_corpus(corpus)
    ctx.workspace_id = workspace_id
    ctx.semantic_query = _semantic_query_text(profile, strategy, brief)
    return ctx


async def prepare_semantic(
    session: AsyncSession,
    ctx: LeadContext,
    events: Iterable[Any],
    *,
    allow_remote: bool = True,
) -> None:
    """候选里至少有一条带向量时，才去算工作区兴趣向量（带缓存）。

    没有向量的事件（旧数据/回填前/模型不可用）完全跳过这一步：不产生网络调用，
    也不改变 ``score_lead`` 的结果 —— 语义是可选增强，不是必经之路。
    """
    if ctx.query_vector is not None or not ctx.semantic_query or ctx.workspace_id is None:
        return
    if not any(getattr(event, "embedding", None) is not None for event in events):
        return
    ctx.query_vector = await event_embedding.query_vector(
        session,
        workspace_id=ctx.workspace_id,
        text=ctx.semantic_query,
        allow_remote=allow_remote,
    )


def semantic_match(ctx: LeadContext, event: Any) -> float | None:
    """事件与兴趣向量的语义匹配分（0~1）；缺向量时返回 None，不参与加权。"""
    if ctx.query_vector is None:
        return None
    embedding = getattr(event, "embedding", None)
    if embedding is None:
        return None
    return event_embedding.semantic_score(event_embedding.cosine(ctx.query_vector, embedding))


@dataclass(slots=True)
class LeadScore:
    profile_match: float
    strategy_match: float
    asset_match: float
    style_match: float
    freshness: float
    material: float
    source_weight: float
    personal_fit: float
    hot_score: float
    match_score: float
    suitable: bool
    reasons: list[str]
    matched_terms: list[str]
    best_asset_id: UUID | None
    best_asset_title: str | None
    context_missing: bool
    #: 语义匹配分（0~1）；无向量或模型不可用时为 None。
    semantic: float | None = None


def score_lead(
    *,
    ctx: LeadContext,
    title: str,
    summary: str | None,
    source_type: str | None,
    source_kind: str | None,
    occurred_at: datetime | None,
    url: str | None,
    now: datetime | None = None,
    semantic: float | None = None,
) -> LeadScore:
    now = now or datetime.now(UTC)
    title_text = (title or "").lower()
    summary_text = (summary or "").lower()
    text = f"{title_text} {summary_text}"
    # brief.content_terms 是从 IP 画像 + 战略栏目编译出来的“可检索题材词”。
    # 有 brief 时，它是 profile_match 的主词表；只有缺 brief 时才退回
    # 画像原文分词，避免“体系/外部/强调”这类泛词把所有线索打成 1.0。
    brief_match, brief_hits = _weighted_overlap(
        title_text, summary_text, ctx.brief_terms, full_at=0.60, ctx=ctx
    )
    profile_terms_score, profile_terms_hits = _overlap(
        title_text, summary_text, ctx.profile_terms, full_at=5, ctx=ctx
    )
    if ctx.brief_terms:
        profile_match = brief_match
        profile_hits = brief_hits
    else:
        profile_match = profile_terms_score * 0.6
        profile_hits = profile_terms_hits
    strategy_match, strategy_hits = _overlap(
        title_text, summary_text, ctx.strategy_terms, full_at=3, ctx=ctx
    )
    style_match, style_hits = _overlap(
        title_text, summary_text, ctx.style_terms, full_at=2, ctx=ctx
    )

    best_id: UUID | None = None
    best_title: str | None = None
    best_hits: list[str] = []
    best_score = 0.0
    for content_id, asset_terms in ctx.asset_terms.items():
        score, hits = _overlap(
            title_text, summary_text, asset_terms, full_at=4, ctx=ctx
        )
        if score > best_score:
            best_score = score
            best_id = content_id
            best_title = ctx.asset_titles.get(content_id)
            best_hits = hits

    pillar_hits = sorted(term for term in ctx.pillar_terms if _contains_term(text, term))
    banned_hits = sorted(term for term in ctx.banned_terms if _contains_term(text, term))

    if occurred_at is None:
        freshness = 0.0
    else:
        anchor = occurred_at
        if anchor.tzinfo is None:
            anchor = anchor.replace(tzinfo=UTC)
        age_days = max(0.0, (now - anchor).total_seconds() / 86400)
        freshness = math.exp(-age_days / 7)

    material = (
        (0.4 if summary else 0.0)
        + (0.3 if url else 0.0)
        + (0.3 if occurred_at else 0.0)
    )
    source_weight = _SOURCE_WEIGHT.get(source_type or "OTHER", 0.55) * _KIND_WEIGHT.get(
        source_kind or "UNKNOWN", 0.7
    )

    profile_weight = 0.45 if ctx.has_profile else 0.0
    strategy_weight = 0.30 if ctx.has_strategy else 0.0
    style_weight = 0.05 if ctx.style_terms else 0.0
    asset_weight = 0.25
    semantic_value = (
        max(0.0, min(1.0, semantic)) if semantic is not None else None
    )
    # 语义是加分项的第六个权重，不是替代词表：没有向量时权重为 0，结果与旧口径一致。
    semantic_weight = 0.20 if semantic_value is not None else 0.0
    total_weight = profile_weight + strategy_weight + style_weight + asset_weight + semantic_weight
    personal_fit = (
        profile_weight * profile_match
        + strategy_weight * strategy_match
        + style_weight * style_match
        + asset_weight * best_score
        + semantic_weight * (semantic_value or 0.0)
    ) / max(total_weight, 0.01)

    hot_score = 0.55 * personal_fit + 0.30 * freshness + 0.15 * source_weight
    if semantic_value is None:
        match_score = (
            0.45 * profile_match
            + 0.30 * strategy_match
            + 0.15 * best_score
            + 0.10 * style_match
        )
    else:
        match_score = (
            0.40 * profile_match
            + 0.25 * strategy_match
            + 0.15 * best_score
            + 0.05 * style_match
            + 0.15 * semantic_value
        )
    if ctx.has_profile or ctx.has_strategy:
        suitable = personal_fit >= 0.12 and (
            profile_match > 0
            or strategy_match > 0
            or best_score >= 0.25
            or (semantic_value is not None and semantic_value >= 0.55)
        )
    else:
        suitable = best_score > 0 or (semantic_value is not None and semantic_value >= 0.55)
    if banned_hits:
        suitable = False

    reasons: list[str] = []
    if profile_terms_hits and not ctx.brief_terms:
        reasons.append("IP：" + "、".join(profile_terms_hits[:4]))
    if brief_hits:
        reasons.append("IP 题材：" + "、".join(brief_hits[:4]))
    if strategy_hits:
        reasons.append("战略：" + "、".join(strategy_hits[:4]))
    if pillar_hits:
        names = [name for name, terms, _ in ctx.pillar_names if terms & set(pillar_hits)]
        if names:
            reasons.append("内容支柱：" + "、".join(names[:3]))
    if best_hits and best_title:
        reasons.append(f"资产《{best_title}》：" + "、".join(best_hits[:3]))
    if style_hits:
        reasons.append("风格：" + "、".join(style_hits[:3]))
    if banned_hits:
        reasons.insert(0, "触及禁区：" + "、".join(banned_hits[:3]))
    if semantic_value is not None and semantic_value >= 0.45:
        reasons.append(f"语义相近 {round(semantic_value, 2)}")
    if not reasons:
        if (source_type or "").upper() == "SOCIAL":
            reasons.append("社媒热度高，但与你的 IP / 战略 / 资产没有明确交集")
        else:
            reasons.append("与 IP / 战略 / 资产没有明确交集")

    matched_terms = sorted(set(profile_hits + strategy_hits + pillar_hits + best_hits + style_hits))
    return LeadScore(
        profile_match=round(profile_match, 4),
        strategy_match=round(strategy_match, 4),
        asset_match=round(best_score, 4),
        style_match=round(style_match, 4),
        freshness=round(freshness, 4),
        material=round(material, 4),
        source_weight=round(source_weight, 4),
        personal_fit=round(personal_fit, 4),
        hot_score=round(hot_score, 4),
        match_score=round(match_score, 4),
        suitable=suitable,
        reasons=reasons[:4],
        matched_terms=matched_terms[:12],
        best_asset_id=best_id,
        best_asset_title=best_title,
        context_missing=not (ctx.has_profile or ctx.has_strategy),
        semantic=round(semantic_value, 4) if semantic_value is not None else None,
    )
