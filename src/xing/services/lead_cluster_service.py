"""发现页线索读取：把 event_clusters 变成前端可展示的热点/匹配线索。

聚类只负责「同题归一」；这个服务负责在读取时叠加资产交集与选题占用状态，
避免把用户资产写进 cluster 表（cluster 是外部世界的事实，不该被某次请求污染）。

匹配分两档：
- STRONG：至少 2 个词命中且标题加权分 >= 5%；
- EXPLORE：至少 2 个词命中且标题加权分 >= 2%。

标题权重是摘要的 2 倍，避免长摘要把真实交集稀释掉。
"""

from __future__ import annotations

import hashlib
import math
import re
import time
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.models.cluster import EventCluster
from xing.models.content import Content
from xing.models.event import ExternalEvent
from xing.models.profile import IpProfile
from xing.models.rss import RssSource
from xing.models.strategy import Strategy
from xing.models.taxonomy import ContentAssetTag, ContentTag
from xing.models.topic import Topic
from xing.schemas.lead import ClusterMemberOut, LeadClusterDetail, LeadClusterOut
from xing.services.hot_topic_service import _tokens

_VISIBLE_WINDOW = timedelta(days=7)
_MAX_MATCH_CLUSTERS = 6000

#: 同一条 cluster 的标题/摘要分词只做一次；文案不变就一直复用。
_TOKEN_CACHE: dict[tuple[str, str], tuple[set[str], set[str]]] = {}
#: 资产拟合结果缓存。key 里**不能**放 cluster.updated_at：重建每 10 分钟改一次
#: 这个字段，缓存等于永远失效，于是每次刷新都要重算 600×4000 次交集。
_FIT_CACHE: dict[tuple[UUID, str, str], tuple[float, tuple]] = {}
_FIT_TTL_SECONDS = 300
#: 拟合逻辑一改就必须换版本号，否则 5 分钟内的旧缓存会继续返回旧结论。
_FIT_VERSION = "v3"
#: 资产分词结果。key 是「便宜的一致性指纹」，避免每次刷新都重新读 4000 行再分词。
_ASSET_CACHE: dict[
    tuple[UUID, int, datetime],
    tuple[float, tuple[dict[UUID, set[str]], dict[UUID, str]]],
] = {}
_ASSET_TTL_SECONDS = 300
#: 匹配时不作为「资产交集」的通用词。它们会把时政新闻误判成可写线索。
_MATCH_STOP = {
    "关系",
    "通过",
    "指出",
    "表示",
    "认为",
    "进行",
    "已经",
    "目前",
    "同时",
    "其中",
    "此外",
    "开始",
    "成为",
    "导致",
    "引发",
    "无法",
    "这种",
    "不仅",
    "避免",
    "坚定",
    "健康",
    "能力",
    "相互尊重",
    "重要",
    "工作",
    "会议",
    "经济",
    "发展",
    "建设",
    "推进",
    "加强",
    "实现",
    "两个",
    "完整",
    "加速",
    "完美",
    "尊重",
    "产生",
    "安全感",
    "保持",
    "之外",
    "变成",
    "陷入",
    "一种",
    "而是",
    "并非",
}


def _now() -> datetime:
    return datetime.now(UTC)


def _clamp(value: float) -> float:
    return round(max(0.0, min(1.0, value)), 4)


# ---------------------------------------------------------------- 打分公式
#
# 写入（聚类重建）与读取（列表/详情）必须用同一套公式。旧的实现是两套：
# 写入 rank = 0.4*hot + 0.6*(0.3*strategy + 0.2*profile)（不含资产，上限 0.5），
# 读取 relevance = 0.5*fit + 0.3*strategy + 0.2*profile。结果是 SQL 按写入分
# 预筛 300 条、页面按读取分排序，好线索在预筛阶段就被丢掉了。
#
# 三个函数集中在这里，cluster_service 写入时直接 import，不允许各写一份。


def compose_relevance(fit: float, strategy: float, profile: float) -> float:
    """相关性 = 0.5 资产 + 0.3 战略 + 0.2 画像。"""
    return _clamp(0.5 * fit + 0.3 * strategy + 0.2 * profile)


def compose_hot(
    coverage: float,
    social: float,
    velocity: float,
    freshness: float,
    asset_match: float,
) -> float:
    """热度 = 覆盖 0.30 + 社媒 0.25 + 速度 0.20 + 时效 0.15 + 资产 0.10。

    资产这一维是设计文档 §6.6 的定义，不是新增：它回答「你能写」，
    缺了它热度就只是「媒体发了多少」。
    """
    return _clamp(
        0.30 * coverage + 0.25 * social + 0.20 * velocity + 0.15 * freshness + 0.10 * asset_match
    )


def compose_rank(hot: float, relevance: float) -> float:
    """综合排序分 = 0.4 热度 + 0.6 相关性。热度线和匹配线共用它。"""
    return _clamp(0.40 * hot + 0.60 * relevance)


def _token_pair(title: str | None, summary: str | None) -> tuple[set[str], set[str]]:
    key = (title or "", summary or "")
    cached = _TOKEN_CACHE.get(key)
    if cached is not None:
        return cached
    title_tokens = _tokens(title)
    summary_tokens = _tokens(summary) - title_tokens
    if len(_TOKEN_CACHE) > 8000:
        _TOKEN_CACHE.clear()
    _TOKEN_CACHE[key] = (title_tokens, summary_tokens)
    return title_tokens, summary_tokens


def _asset_fingerprint(assets: dict[UUID, set[str]]) -> str:
    parts = [
        f"{content_id}:{','.join(sorted(tokens))}"
        for content_id, tokens in sorted(assets.items(), key=lambda item: str(item[0]))
    ]
    return hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()


async def _asset_tokens(
    session: AsyncSession, workspace_id: UUID
) -> tuple[dict[UUID, set[str]], dict[UUID, str]]:
    """当前工作区全部资产的词集。

    先用一条聚合查询算出「条数 + 最后更新时间」当指纹，命中缓存就不再把
    4000 多行内容读出来重新分词 —— 那是发现页冷启动的主要成本。
    """
    stamp = (
        await session.execute(
            select(func.count(Content.id), func.max(Content.updated_at)).where(
                Content.workspace_id == workspace_id,
                Content.deleted_at.is_(None),
                Content.status != "ARCHIVED",
            )
        )
    ).one()
    cache_key = (workspace_id, int(stamp[0] or 0), stamp[1])
    cached = _ASSET_CACHE.get(cache_key)
    if cached is not None and cached[0] > time.monotonic():
        return cached[1]  # type: ignore[return-value]

    contents = (
        (
            await session.execute(
                select(Content).where(
                    Content.workspace_id == workspace_id,
                    Content.deleted_at.is_(None),
                    Content.status != "ARCHIVED",
                )
            )
        )
        .scalars()
        .all()
    )
    tag_rows = (
        await session.execute(
            select(ContentAssetTag.content_id, ContentTag.name)
            .join(ContentTag, ContentTag.id == ContentAssetTag.tag_id)
            .where(ContentAssetTag.workspace_id == workspace_id)
        )
    ).all()
    tags: dict[UUID, list[str]] = {}
    for content_id, tag_name in tag_rows:
        tags.setdefault(content_id, []).append(tag_name)
    tokens = {
        content.id: _tokens(
            " ".join([content.title or "", content.summary or "", *tags.get(content.id, [])])
        )
        for content in contents
    }
    titles = {content.id: content.title or "未命名资产" for content in contents}
    if len(_ASSET_CACHE) > 16:
        _ASSET_CACHE.clear()
    _ASSET_CACHE[cache_key] = (time.monotonic() + _ASSET_TTL_SECONDS, (tokens, titles))
    return tokens, titles


def _tier(score: float, matched_count: int) -> str:
    if matched_count >= 2 and score >= 0.05:
        return "STRONG"
    if matched_count >= 2 and score >= 0.02:
        return "EXPLORE"
    return "NONE"


_TIER_RANK = {"NONE": 0, "EXPLORE": 1, "STRONG": 2}
#: 这些词是主题的一部分，但单独命中不足以说明相关（时政新闻也常有“现场/网络”）。
_WEAK_RELEVANCE_TERMS = {"现场", "网络", "日常", "平台", "观察"}


def _fit(
    title: str,
    summary: str | None,
    assets: dict[UUID, set[str]],
    titles: dict[UUID, str],
    *,
    tokens: tuple[set[str], set[str]] | None = None,
    cache_key: tuple[UUID, str, str] | None = None,
) -> tuple[float, UUID | None, set[str], str, str]:
    if cache_key is not None:
        cached = _FIT_CACHE.get(cache_key)
        if cached is not None and cached[0] > time.monotonic():
            return cached[1]  # type: ignore[return-value]

    title_tokens, summary_tokens = tokens or _token_pair(title, summary)
    event_tokens = title_tokens | summary_tokens
    if not event_tokens:
        result: tuple[float, UUID | None, set[str], str, str] = (
            0.0,
            None,
            set(),
            "这条线索还没有可比较的标题/摘要",
            "NONE",
        )
        if cache_key is not None:
            _FIT_CACHE[cache_key] = (time.monotonic() + _FIT_TTL_SECONDS, result)
        return result

    denominator = max(1, 2 * len(title_tokens) + len(summary_tokens))
    best_score = 0.0
    best_id: UUID | None = None
    best_terms: set[str] = set()
    best_tier = "NONE"

    for content_id, asset_tokens in assets.items():
        title_matches = (title_tokens & asset_tokens) - _MATCH_STOP
        summary_matches = (summary_tokens & asset_tokens) - _MATCH_STOP
        matched = title_matches | summary_matches
        if not matched:
            continue
        score = (2 * len(title_matches) + len(summary_matches)) / denominator
        tier = _tier(score, len(matched))
        if (_TIER_RANK[tier], score, len(matched)) > (
            _TIER_RANK[best_tier],
            best_score,
            len(best_terms),
        ):
            best_tier = tier
            best_score = score
            best_id = content_id
            best_terms = matched

    if best_id is None or best_tier == "NONE":
        if best_id is None:
            reason = "你不适合写：与现有资产没有交集"
        else:
            reason = f"资产交集不足：只命中 {len(best_terms)} 个词，不构成可写线索"
        # 关键：未达档位时**不能**把 best_terms 回传。它曾被下游当成命中，
        # 让「共享一个通用词」的时政新闻拿到 EXPLORE。
        result = (0.0, None, set(), reason, "NONE")
    elif best_tier == "STRONG":
        result = (
            _clamp(best_score),
            best_id,
            best_terms,
            f"与《{titles[best_id]}》有资产交集",
            "STRONG",
        )
    else:
        result = (
            _clamp(best_score),
            best_id,
            best_terms,
            f"可探索：与《{titles[best_id]}》命中 {len(best_terms)} 个词，但交集较弱",
            "EXPLORE",
        )

    if cache_key is not None:
        _FIT_CACHE[cache_key] = (time.monotonic() + _FIT_TTL_SECONDS, result)
    return result


#: 战略/画像词库里的通用词。它们不构成“这个账号该写什么”的信号。
_RELEVANCE_STOP = _MATCH_STOP | {
    "自己",
    "这种",
    "因为",
    "需要",
    "一种",
    "什么",
    "那么",
    "就是",
    "可能",
    "可以",
    "没有",
    "不是",
    "一个",
    "以及",
    "对于",
    "关于",
    "如何",
    "提供",
    "建立",
    "导致",
    "无法",
    "应该",
    "真正",
    "而是",
    "并非",
    "陷入",
    "生活",
    "方式",
    "社会",
    "观察",
    "成长",
    "个人",
    "内容",
    "写作",
    "平台",
    "价值",
    "关系",
    "孩子",
    "时间",
    "人生",
    "判断",
    "感受",
    "证据",
    "行业",
    "稳定",
    "重点",
    "准确",
    "必须",
    "地方",
    "具体",
    "所有",
    "升级",
    "执行",
    "阅读",
    "画面",
    "原来",
    "白天",
    "宏观",
    "基本",
}


def _add_term(terms: set[str], raw: str | None) -> None:
    term = (raw or "").strip().strip("，。；、：:,.!?！？ ")
    if 2 <= len(term) <= 16 and term not in _RELEVANCE_STOP:
        terms.add(term)


def _add_phrase(terms: set[str], phrase: str | None) -> None:
    """主题名按整词入词库，不再拆成 2 字词。

    拆词曾是主要污染源：《中年处境》被拆成「中年 / 处境」后，标题里出现
    「现场」「观影」这类 2 字词就能凑够命中数。2 字词只允许来自用户显式
    填写的 keywords，不允许从主题名里长出来。
    """
    _add_term(terms, phrase)


def _split_variants(value: object) -> list[str]:
    if isinstance(value, str):
        return [item.strip() for item in re.split(r"[/／、|｜]", value) if item.strip()]
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    return []


_QUOTED_PHRASE = re.compile(r"[“\"「]([^”\"」]{2,14})[”\"」]")


async def _relevance_vocab(
    session: AsyncSession, workspace_id: UUID
) -> tuple[set[str], set[str], str | None]:
    """读取当前生效战略与 IP 画像，产出两个可解释的词组库。

    只取「主题名、关键词、内容方向、领域、引号里的判断」，不拿整段规则文本
    做分词——否则「必须 / 具体 / 地铁 / 孩子」会把时政新闻也匹配成相关。
    """
    strategy_terms: set[str] = set()
    profile_terms: set[str] = set()
    profile_domain: str | None = None

    strategies = (
        (
            await session.execute(
                select(Strategy).where(
                    Strategy.workspace_id == workspace_id,
                    Strategy.status == "ACTIVE",
                )
            )
        )
        .scalars()
        .all()
    )
    for strategy in strategies:
        version = strategy.current_version
        config = version.strategy_config if version is not None else {}
        if not isinstance(config, dict):
            continue
        pillars = config.get("pillars")
        if isinstance(pillars, list):
            for pillar in pillars:
                if isinstance(pillar, str):
                    _add_phrase(strategy_terms, pillar)
                elif isinstance(pillar, dict):
                    _add_phrase(strategy_terms, str(pillar.get("name") or ""))
        for key in ("keywords", "content_directions"):
            for item in _split_variants(config.get(key)):
                _add_term(strategy_terms, item)
        account = config.get("account")
        if isinstance(account, dict):
            for item in _split_variants(account.get("genre")):
                _add_term(strategy_terms, item)

    profile = (
        await session.execute(select(IpProfile).where(IpProfile.workspace_id == workspace_id))
    ).scalar_one_or_none()
    if profile is not None:
        profile_domain = profile.domain
        for item in _split_variants(profile.domain):
            _add_term(profile_terms, item)
        for field in (profile.differentiation, profile.audience_pain, profile.positioning):
            for phrase in _QUOTED_PHRASE.findall(field or ""):
                _add_term(profile_terms, phrase)
    return strategy_terms, profile_terms, profile_domain


def _term_weight(term: str) -> tuple[float, float]:
    """词的具体度决定分值：整词越具体，越说明「这个账号该写」。

    3 字以上按 0.35 / 摘要 0.11；2 字词只可能来自用户显式 keywords，
    按 0.12 / 0.04，避免「现场」这一级通用词顶起相关性。
    """
    if len(term) >= 3:
        return 0.35, 0.11
    return 0.12, 0.04


def _vocab_score(
    title: str,
    summary: str | None,
    title_tokens: set[str],
    summary_tokens: set[str],
    terms: set[str],
) -> tuple[float, set[str]]:
    """按词组命中计分：具体整词权重高，2 字通用词权重低，封顶 1。"""
    if not terms:
        return 0.0, set()
    title_text = title or ""
    summary_text = summary or ""
    title_hits: set[str] = set()
    summary_hits: set[str] = set()
    score = 0.0
    for term in terms:
        title_weight, summary_weight = _term_weight(term)
        if len(term) == 2:
            if term in title_tokens:
                title_hits.add(term)
                score += title_weight
            elif term in summary_tokens:
                summary_hits.add(term)
                score += summary_weight
        elif term in title_text:
            title_hits.add(term)
            score += title_weight
        elif term in summary_text:
            summary_hits.add(term)
            score += summary_weight
    if not title_hits and not summary_hits:
        return 0.0, set()
    return _clamp(score), title_hits | summary_hits


async def _present(
    session: AsyncSession,
    clusters: list[EventCluster],
    *,
    workspace_id: UUID,
    candidates_only: bool = False,
) -> list[LeadClusterOut]:
    if not clusters:
        return []
    asset_tokens, asset_titles = await _asset_tokens(session, workspace_id)
    asset_key = _asset_fingerprint(asset_tokens)
    strategy_tokens, profile_tokens, profile_domain = await _relevance_vocab(session, workspace_id)

    # 第一阶段：只算分，不查成员/选题。匹配模式扫全量时，这一步必须轻。
    prepared: dict[UUID, tuple] = {}
    for cluster in clusters:
        stored_tokens: tuple[set[str], set[str]] | None = None
        if cluster.title_tokens or cluster.summary_tokens:
            title_part = set(cluster.title_tokens or [])
            stored_tokens = (title_part, set(cluster.summary_tokens or []) - title_part)
        title_tokens, summary_tokens = stored_tokens or _token_pair(cluster.title, cluster.summary)
        fit_score, asset_id, asset_terms, asset_reason, _asset_tier = _fit(
            cluster.title,
            cluster.summary,
            asset_tokens,
            asset_titles,
            tokens=stored_tokens,
            cache_key=(cluster.id, asset_key, _FIT_VERSION),
        )
        strategy_score, strategy_terms = _vocab_score(
            cluster.title, cluster.summary, title_tokens, summary_tokens, strategy_tokens
        )
        profile_score, profile_terms = _vocab_score(
            cluster.title, cluster.summary, title_tokens, summary_tokens, profile_tokens
        )
        relevance = compose_relevance(fit_score, strategy_score, profile_score)
        combined_terms = len(asset_terms) + len(strategy_terms) + len(profile_terms)
        specific_terms = (strategy_terms | profile_terms) - _WEAK_RELEVANCE_TERMS
        specific_count = len(asset_terms) + len(specific_terms)
        asset_strong = fit_score >= 0.08 and len(asset_terms) >= 2
        asset_explore = fit_score >= 0.04 and len(asset_terms) >= 2
        relevant_strong = relevance >= 0.08 and combined_terms >= 2 and specific_count >= 2
        relevant_explore = relevance >= 0.03 and combined_terms >= 2 and specific_count >= 1
        if asset_strong or relevant_strong:
            tier = "STRONG"
        elif asset_explore or relevant_explore:
            tier = "EXPLORE"
        else:
            tier = "NONE"

        if tier == "NONE":
            reason = "与战略、画像和现有资产都没有明显交集"
        elif strategy_score >= profile_score and strategy_score >= fit_score and strategy_terms:
            reason = "命中战略主题：" + "、".join(sorted(strategy_terms)[:5])
        elif profile_score >= fit_score and profile_terms:
            reason = (
                f"命中画像领域：{profile_domain or 'IP 画像'}"
                f"（{'、'.join(sorted(profile_terms)[:4])}）"
            )
        elif asset_id is not None:
            reason = asset_reason
        else:
            reason = "与战略或画像有交集"

        prepared[cluster.id] = (
            fit_score,
            asset_id,
            asset_terms,
            strategy_score,
            strategy_terms,
            profile_score,
            profile_terms,
            relevance,
            tier,
            reason,
        )

    if candidates_only:
        clusters = [c for c in clusters if prepared[c.id][8] != "NONE"]
    if not clusters:
        return []

    cluster_ids = [cluster.id for cluster in clusters]
    member_rows = (
        await session.execute(
            select(ExternalEvent.id, ExternalEvent.cluster_id, ExternalEvent.url).where(
                ExternalEvent.cluster_id.in_(cluster_ids)
            )
        )
    ).all()
    members_by_cluster: dict[UUID, list[UUID]] = {}
    url_by_cluster: dict[UUID, str] = {}
    for event_id, cluster_id, url in member_rows:
        members_by_cluster.setdefault(cluster_id, []).append(event_id)
        if url and cluster_id not in url_by_cluster:
            url_by_cluster[cluster_id] = url

    event_to_cluster = {
        event_id: cluster_id
        for cluster_id, event_ids in members_by_cluster.items()
        for event_id in event_ids
    }
    all_event_ids = list(event_to_cluster)
    topic_by_event: dict[UUID, UUID] = {}
    if all_event_ids:
        topic_rows = (
            await session.execute(
                select(Topic.id, Topic.seed_event_id, Topic.primary_event_id, Topic.created_at)
                .where(
                    Topic.workspace_id == workspace_id,
                    or_(
                        Topic.seed_event_id.in_(all_event_ids),
                        Topic.primary_event_id.in_(all_event_ids),
                    ),
                )
                .order_by(Topic.created_at.asc())
            )
        ).all()
        for topic_id, seed_event_id, primary_event_id, _created in topic_rows:
            if seed_event_id in event_to_cluster:
                topic_by_event[seed_event_id] = topic_id
            if primary_event_id in event_to_cluster:
                topic_by_event[primary_event_id] = topic_id

    now = _now()
    results: list[LeadClusterOut] = []
    for cluster in clusters:
        (
            fit_score,
            asset_id,
            asset_terms,
            strategy_score,
            strategy_terms,
            profile_score,
            profile_terms,
            relevance,
            tier,
            reason,
        ) = prepared[cluster.id]
        age_hours = max(0.0, (now - cluster.last_seen_at).total_seconds() / 3600.0)
        freshness = math.exp(-age_hours / 48.0)
        coverage = float(cluster.coverage_score)
        social = float(cluster.social_score)
        velocity = float(cluster.velocity_score)
        effective_relevance = relevance if tier != "NONE" else 0.0
        # 资产项也按 tier 归零：NONE 表示「与任何资产都没有可用的交集」，
        # 让 fit 的小数尾巴进热度，等于把噪声重新放回排序里。
        effective_asset = fit_score if tier != "NONE" else 0.0
        hot = compose_hot(coverage, social, velocity, freshness, effective_asset)
        rank = compose_rank(hot, effective_relevance)
        # match_score 与 rank_score 统一：同一条线索不该有两个综合分。
        match = rank
        member_ids = members_by_cluster.get(cluster.id, [])
        topic_id = next(
            (topic_by_event[event_id] for event_id in member_ids if event_id in topic_by_event),
            None,
        )
        results.append(
            LeadClusterOut(
                id=cluster.id,
                title=cluster.title,
                summary=cluster.summary,
                representative_event_id=cluster.representative_event_id,
                evidence_url=url_by_cluster.get(cluster.id),
                event_count=cluster.event_count,
                source_count=cluster.source_count,
                platform_count=cluster.platform_count,
                source_names=list(cluster.source_names or []),
                platforms=list(cluster.platforms or []),
                heat_ranks={key: int(value) for key, value in (cluster.heat_ranks or {}).items()},
                first_seen_at=cluster.first_seen_at,
                last_seen_at=cluster.last_seen_at,
                hot_score=hot,
                coverage_score=coverage,
                social_score=social,
                velocity_score=velocity,
                freshness_score=_clamp(freshness),
                asset_match_score=fit_score,
                strategy_match_score=strategy_score,
                profile_match_score=profile_score,
                relevance_score=relevance,
                match_score=match,
                rank_score=rank,
                match_tier=tier,
                suitable=tier == "STRONG",
                fit_reason=reason,
                matched_asset_ids=[asset_id] if asset_id else [],
                matched_terms=sorted(asset_terms | strategy_terms | profile_terms)[:8],
                already_researched=topic_id is not None,
                topic_id=topic_id,
            )
        )
    return results


async def list_clusters(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    limit: int = 30,
    kind: str = "hot",
    tier: str = "strong",
) -> list[LeadClusterOut]:
    now = _now()
    conditions = (
        EventCluster.workspace_id == workspace_id,
        EventCluster.status != "ARCHIVED",
        EventCluster.last_seen_at >= now - _VISIBLE_WINDOW,
    )
    if kind == "match":
        # 匹配模式扫全部可见 cluster；先算分、过滤 NONE，再查成员和选题。
        clusters = (
            (
                await session.execute(
                    select(EventCluster)
                    .where(*conditions)
                    .order_by(EventCluster.last_seen_at.desc())
                    .limit(_MAX_MATCH_CLUSTERS)
                )
            )
            .scalars()
            .all()
        )
        results = await _present(
            session, list(clusters), workspace_id=workspace_id, candidates_only=True
        )
        wanted = {"STRONG"} if tier == "strong" else {"STRONG", "EXPLORE"}
        results = [item for item in results if item.match_tier in wanted]
        results.sort(key=lambda item: (_TIER_RANK[item.match_tier], item.match_score), reverse=True)
        return results[:limit]

    # 热点模式：相关性前 300 + 热度前 300，避免只按 hot_score 截断。
    relevant = (
        (
            await session.execute(
                select(EventCluster)
                .where(*conditions)
                .order_by(EventCluster.rank_score.desc(), EventCluster.hot_score.desc())
                .limit(300)
            )
        )
        .scalars()
        .all()
    )
    hottest = (
        (
            await session.execute(
                select(EventCluster)
                .where(*conditions)
                .order_by(EventCluster.hot_score.desc(), EventCluster.last_seen_at.desc())
                .limit(300)
            )
        )
        .scalars()
        .all()
    )
    seen: set[UUID] = set()
    clusters = []
    for cluster in [*relevant, *hottest]:
        if cluster.id not in seen:
            seen.add(cluster.id)
            clusters.append(cluster)
    results = await _present(session, clusters, workspace_id=workspace_id)
    # 热点页按真实热度排，tier 只作为标签。
    # 旧实现把 tier 放在排序第一位，18 家来源的头条被排到单源噪声之后，
    # 页面顶部 10 条全是「hot 0.34 / src 1」。
    # 默认不过滤 NONE：热点页回答的是「外面在发生什么」，不是「你能写
    # 什么」。真过滤掉，这个工作区会直接得到空页面（战略与采集源零交集）。
    # 想只看能写的，显式传 tier=strong。
    if tier == "strong":
        results = [item for item in results if item.match_tier != "NONE"]
    results.sort(
        key=lambda item: (item.hot_score, item.rank_score, item.last_seen_at),
        reverse=True,
    )
    return results[:limit]


async def get_cluster(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    cluster_id: UUID,
) -> LeadClusterDetail:
    cluster = (
        await session.execute(
            select(EventCluster).where(
                EventCluster.id == cluster_id,
                EventCluster.workspace_id == workspace_id,
            )
        )
    ).scalar_one_or_none()
    if cluster is None:
        from xing.core.errors import ApiError

        raise ApiError(404, "LEAD_CLUSTER_NOT_FOUND", "线索不存在")
    presented = (await _present(session, [cluster], workspace_id=workspace_id))[0]

    events = (
        (
            await session.execute(
                select(ExternalEvent)
                .where(ExternalEvent.cluster_id == cluster.id)
                .order_by(ExternalEvent.discovered_at.desc())
                .limit(50)
            )
        )
        .scalars()
        .all()
    )
    source_ids = {event.rss_source_id for event in events if event.rss_source_id}
    sources = (
        (await session.execute(select(RssSource).where(RssSource.id.in_(source_ids))))
        .scalars()
        .all()
        if source_ids
        else []
    )
    source_names = {source.id: source.name for source in sources}
    members = [
        ClusterMemberOut(
            event_id=event.id,
            title=event.title,
            summary=event.summary,
            url=event.url,
            source_name=source_names.get(event.rss_source_id) if event.rss_source_id else None,
            source_platform=event.source_platform,
            feed_kind=event.feed_kind,
            heat_rank=event.heat_rank,
            source_published_at=event.source_published_at,
            discovered_at=event.discovered_at,
        )
        for event in events
    ]
    return LeadClusterDetail(**presented.model_dump(), members=members)


__all__ = ["get_cluster", "list_clusters"]
