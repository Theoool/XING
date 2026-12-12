"""同题聚合：把同一事件的多个报道合成一条线索。

一期只用可解释规则：
- canonical URL 完全相同 → 合并；
- 标题 Jaccard ≥ 0.72 → 合并；
- 标题 Jaccard ≥ 0.55 且 SimHash 汉明距离 ≤ 6 → 合并；
- 标题 Jaccard ≥ 0.30 且 SimHash 汉明距离 ≤ 2 → 合并（短标题的近似重复）。

不调用 embedding。每次重建只处理最近 ``window_hours`` 的事件，避免全表 O(N²)。
"""

from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse
from uuid import UUID

import jieba
from sqlalchemy import delete, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from xing.models.cluster import EventCluster
from xing.models.event import LEAD_SOURCE_TYPES, ExternalEvent
from xing.models.rss import RssSource

#: 停用词：不承载事件身份的词。
_STOP = {
    "这个",
    "那个",
    "我们",
    "你们",
    "他们",
    "因为",
    "所以",
    "但是",
    "可以",
    "不是",
    "没有",
    "一个",
    "以及",
    "对于",
    "关于",
    "如何",
    "什么",
    "表示",
    "进行",
    "已经",
    "目前",
    "同时",
    "其中",
    "此外",
    "今日",
    "今天",
    "昨日",
}
_TOKEN_RE = re.compile(r"[\u4e00-\u9fffA-Za-z0-9]{2,}")

#: 标题末尾常见的媒体后缀。只在这些已知词命中时去掉，避免误删正文。
_MEDIA_SUFFIXES = (
    "36氪",
    "虎嗅",
    "钛媒体",
    "极客公园",
    "少数派",
    "界面新闻",
    "澎湃新闻",
    "IT之家",
    "知乎",
    "微博",
    "新浪科技",
    "腾讯科技",
    "网易科技",
    "第一财经",
)

#: 追踪参数。canonical URL 只保留内容参数。
_TRACKING_KEYS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "spm",
    "from",
    "share",
    "share_source",
    "ref",
    "referer",
    "source",
    "fbclid",
    "gclid",
    "igshid",
    "mkt_tok",
}

_WINDOW_HOURS = 72
#: 标题近似即可合并的时间半径。超过这个跨度，同名专栏就是不同的一期。
_TITLE_MERGE_HOURS = 48
#: 72 小时窗口现在有 5000+ 条事件。上限必须大于窗口常态量，否则「按时间升序
#: 截断」会丢掉最新的一批 —— 那些事件不会消失，只是永远不会被重新聚合。
_MAX_EVENTS = 9000
_MAX_COMPARE_CLUSTERS = 600


def _now() -> datetime:
    return datetime.now(UTC)


def _normalize_title(title: str) -> str:
    text = re.sub(r"\s+", " ", title or "").strip()
    for suffix in _MEDIA_SUFFIXES:
        for sep in ("｜", "|", " - ", " – "):
            ending = f"{sep}{suffix}"
            if text.endswith(ending):
                text = text[: -len(ending)].strip()
    return text


def _tokens(text: str | None) -> set[str]:
    if not text:
        return set()
    result: set[str] = set()
    for raw in jieba.cut(text):
        token = raw.strip().lower()
        if len(token) >= 2 and token not in _STOP and _TOKEN_RE.search(token):
            result.add(token)
    return result


def _jaccard(left: set[str], right: set[str]) -> float:
    if not left or not right:
        return 0.0
    union = left | right
    return len(left & right) / len(union)


def _simhash(tokens: set[str]) -> int:
    bits = [0] * 64
    for token in tokens:
        digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
        value = int.from_bytes(digest, "big")
        for index in range(64):
            bits[index] += 1 if (value >> index) & 1 else -1
    return sum(1 << index for index in range(64) if bits[index] > 0)


def _hamming(left: int, right: int) -> int:
    return (left ^ right).bit_count()


def canonicalize_url(url: str | None) -> str:
    """去掉追踪参数、片段和末尾斜杠；保留有内容意义的 query。"""
    if not url:
        return ""
    parsed = urlparse(url.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return url.strip().lower()
    query = [
        (key, value)
        for key, value in parse_qsl(parsed.query, keep_blank_values=True)
        if key.lower() not in _TRACKING_KEYS and not key.lower().startswith("utm_")
    ]
    # 知乎问题页：只保留 question id，忽略回答/评论等锚点。
    zhihu = re.search(r"/question/(\d+)", parsed.path)
    if "zhihu.com" in parsed.netloc and zhihu:
        return f"zhihu://question/{zhihu.group(1)}"
    path = parsed.path.rstrip("/") or "/"
    return urlunparse(
        (
            parsed.scheme.lower(),
            parsed.netloc.lower(),
            path,
            "",
            urlencode(sorted(query)),
            "",
        )
    )


@dataclass
class _DraftCluster:
    key: str
    title: str
    summary: str | None
    tokens: set[str]
    token_sets: list[tuple[set[str], int]] = field(default_factory=list)
    #: (标题词集, 该事件的发生时间)。标题匹配必须带时间，否则「每日专栏」
    #: 会被合并成一条跨越一周的事件。
    title_sets: list[tuple[set[str], datetime]] = field(default_factory=list)
    simhash: int = 0
    events: list[ExternalEvent] = field(default_factory=list)


def _cluster_key(event: ExternalEvent, title_tokens: set[str]) -> str:
    canonical = canonicalize_url(event.url)
    if canonical:
        return canonical
    normalized = _normalize_title(event.title)
    return "title:" + hashlib.sha1(normalized.encode("utf-8")).hexdigest()[:20]


def _matches(
    candidate: _DraftCluster,
    tokens: set[str],
    simhash: int,
    title_tokens: set[str],
    at: datetime,
) -> bool:
    # 标题几乎相同、且发生在同一两天内，就是同一件事。
    # 只看「标题+摘要」会把同题不同摘要的报道判成两条 —— 实测里
    # 「马来西亚东海岸铁路首段工程正式开通运营」被拆成 3 条、每条 1 个来源。
    for other_title, other_at in candidate.title_sets:
        if abs((at - other_at).total_seconds()) > _TITLE_MERGE_HOURS * 3600:
            continue
        if _jaccard(title_tokens, other_title) >= 0.85:
            return True
    for other_tokens, other_simhash in candidate.token_sets:
        jaccard = _jaccard(tokens, other_tokens)
        if jaccard >= 0.72:
            return True
        distance = _hamming(simhash, other_simhash)
        if jaccard >= 0.55 and distance <= 6:
            return True
        if jaccard >= 0.30 and distance <= 2:
            return True
    return False


def _signature(tokens: set[str]) -> list[str]:
    # 长词更具体，适合作倒排索引的键；短词（公司/发布）会把候选集放大。
    return sorted(tokens, key=len, reverse=True)[:6]


def _build_drafts(events: list[ExternalEvent]) -> list[_DraftCluster]:
    drafts: list[_DraftCluster] = []
    url_index: dict[str, int] = {}
    token_index: dict[str, set[int]] = {}
    for event in events:
        normalized = _normalize_title(event.title)
        tokens = _tokens(f"{normalized} {event.summary or ''}")
        title_tokens = _tokens(normalized)
        if not tokens:
            tokens = {event.title.strip().lower()} if event.title.strip() else set()
        if not title_tokens:
            title_tokens = tokens
        simhash = _simhash(tokens)
        canonical = canonicalize_url(event.url)
        index = url_index.get(canonical) if canonical else None

        if index is None:
            candidates: set[int] = set()
            for token in _signature(tokens):
                candidates.update(token_index.get(token, ()))
            # 最近 60 个 cluster 兜底：标题很短或分词不稳定时仍能命中近邻。
            candidates.update(range(max(0, len(drafts) - 60), len(drafts)))
            for position in sorted(candidates):
                if _matches(drafts[position], tokens, simhash, title_tokens, event.discovered_at):
                    index = position
                    break

        if index is None:
            draft = _DraftCluster(
                key=_cluster_key(event, tokens),
                title=normalized or event.title,
                summary=event.summary,
                tokens=tokens,
                token_sets=[(tokens, simhash)],
                title_sets=[(title_tokens, event.discovered_at)],
                simhash=simhash,
                events=[event],
            )
            if canonical:
                url_index[canonical] = len(drafts)
            position = len(drafts)
            for token in _signature(tokens):
                token_index.setdefault(token, set()).add(position)
            drafts.append(draft)
        else:
            draft = drafts[index]
            draft.events.append(event)
            if len(draft.token_sets) < 3:
                draft.token_sets.append((tokens, simhash))
            if len(draft.title_sets) < 3:
                draft.title_sets.append((title_tokens, event.discovered_at))
            if canonical and canonical not in url_index:
                url_index[canonical] = index

    return drafts


async def existing_cluster_keys(
    session: AsyncSession, *, workspace_id: UUID, event_ids: list[UUID]
) -> dict[UUID, str]:
    """事件当前挂在哪个 cluster 上。

    重建时 key 取自「窗口内最早那条事件」的 URL。窗口一滑动，最早那条掉出去，
    key 就变了 —— 同一个事件于是每 10 分钟长出一条新 cluster。实库里
    「中国和老挝警方…」被拆成 4 条、创建时间相隔 75 分钟，就是这么来的。
    所以重建之前先读一次既有归属，让新草稿沿用旧 key。
    """
    if not event_ids:
        return {}
    rows = (
        await session.execute(
            select(ExternalEvent.id, EventCluster.cluster_key)
            .join(EventCluster, EventCluster.id == ExternalEvent.cluster_id)
            .where(
                ExternalEvent.id.in_(event_ids),
                EventCluster.workspace_id == workspace_id,
                EventCluster.status != "ARCHIVED",
            )
        )
    ).all()
    return {row.id: row.cluster_key for row in rows}


def _adopt_keys(drafts: list[_DraftCluster], key_by_event: dict[UUID, str]) -> None:
    """草稿沿用成员事件已有的 key：多数票决定，平票时取最早出现的那条。

    ``draft.events`` 按 discovered_at 升序，所以「最早出现」= 最老事件的归属，
    也就是上一轮那个 cluster —— 这正是我们想续上的那条。
    """
    for draft in drafts:
        tally: dict[str, int] = {}
        order: list[str] = []
        for event in draft.events:
            key = key_by_event.get(event.id)
            if key is None:
                continue
            if key not in tally:
                tally[key] = 0
                order.append(key)
            tally[key] += 1
        if not tally:
            continue
        draft.key = max(order, key=lambda item: (tally[item], -order.index(item)))


def _adopt_and_build(
    events: list[ExternalEvent], key_by_event: dict[UUID, str]
) -> list[_DraftCluster]:
    """建草稿 → 沿用旧 key。顺序不能反：沿用会改写 key，改写后必须再合并。"""
    drafts = _build_drafts(events)
    _adopt_keys(drafts, key_by_event)
    return drafts


def _merge_same_key(drafts: list[_DraftCluster]) -> list[_DraftCluster]:
    """同一个 key 的草稿必须合并。

    一条 INSERT 里出现两行相同冲突键，ON CONFLICT DO UPDATE 会直接报错；
    而且两个草稿指向同一簇本来就说明它们是同一件事。
    """
    merged: dict[str, _DraftCluster] = {}
    order: list[str] = []
    for draft in drafts:
        keeper = merged.get(draft.key)
        if keeper is None:
            merged[draft.key] = draft
            order.append(draft.key)
            continue
        keeper.events.extend(draft.events)
        for token_set in draft.token_sets:
            if len(keeper.token_sets) < 3:
                keeper.token_sets.append(token_set)
    return [merged[key] for key in order]


def _representative(events: list[ExternalEvent]) -> ExternalEvent:
    # 有普通文章时优先用它做代表；热榜条目常只有一句话题词。
    articles = [event for event in events if (event.feed_kind or "ARTICLE") != "HOT_LIST"]
    pool = articles or events
    return max(pool, key=lambda event: (len(event.title or ""), event.discovered_at))


def _dec(value: float) -> Decimal:
    return Decimal(str(round(max(0.0, min(1.0, value)), 4)))


def _cluster_values(
    workspace_id: UUID,
    draft: _DraftCluster,
    source_by_id: dict[UUID, RssSource],
    now: datetime,
    strategy_terms: set[str],
    profile_terms: set[str],
) -> dict[str, Any]:
    representative = _representative(draft.events)
    platforms: set[str] = set()
    source_names: set[str] = set()
    heat_ranks: dict[str, int] = {}
    source_ids: set[UUID] = set()
    first_seen = min(event.source_published_at or event.discovered_at for event in draft.events)
    last_seen = max(event.source_published_at or event.discovered_at for event in draft.events)

    for event in draft.events:
        platform = (event.source_platform or "RSS").upper()
        platforms.add(platform)
        if event.rss_source_id:
            source_ids.add(event.rss_source_id)
            source = source_by_id.get(event.rss_source_id)
            if source is not None:
                source_names.add(source.name)
        if event.heat_rank is not None:
            current = heat_ranks.get(platform)
            heat_ranks[platform] = (
                event.heat_rank if current is None else min(current, event.heat_rank)
            )

    source_count = max(len(source_ids), len(source_names), 1)
    coverage = min(1.0, source_count / 5.0)
    social = 0.0
    for rank in heat_ranks.values():
        social = max(social, 1.0 - max(0, rank - 1) / 50.0)
    recent_cutoff = now - timedelta(hours=6)
    recent_events = [
        event
        for event in draft.events
        if (event.source_published_at or event.discovered_at) >= recent_cutoff
    ]
    # 「扩散速度」必须来自独立来源的增长，而不是条目条数。
    # 旧公式 0.5*(近6h占比)+0.5*min(1,n/3) 对单条事件恒等于 0.667 ——
    # 等于把发布时间当成了传播速度，页面上的热度于是变成「越新越热」。
    recent_sources = len(
        {event.rss_source_id for event in recent_events if event.rss_source_id}
    ) or len(recent_events)
    distinct_sources = max(1, len(source_ids))
    velocity = min(
        1.0,
        0.6 * min(1.0, recent_sources / 3.0) + 0.4 * min(1.0, distinct_sources / 5.0),
    )
    age_hours = max(0.0, (now - last_seen).total_seconds() / 3600.0)
    freshness = math.exp(-age_hours / 48.0)
    hot = 0.30 * coverage + 0.25 * social + 0.20 * velocity + 0.15 * freshness
    title_token_set = _tokens(representative.title or "")
    summary_token_set = _tokens(representative.summary or "") - title_token_set
    title_tokens = sorted(title_token_set)
    summary_tokens = sorted(summary_token_set)
    from xing.services.lead_cluster_service import _vocab_score

    strategy_score, _ = _vocab_score(
        representative.title,
        representative.summary,
        title_token_set,
        summary_token_set,
        strategy_terms,
    )
    profile_score, _ = _vocab_score(
        representative.title,
        representative.summary,
        title_token_set,
        summary_token_set,
        profile_terms,
    )
    relevance = _dec(0.3 * strategy_score + 0.2 * profile_score)
    rank = _dec(0.40 * hot + 0.60 * float(relevance))

    return {
        "workspace_id": workspace_id,
        "representative_event_id": representative.id,
        "cluster_key": draft.key,
        "title": representative.title or draft.title,
        "summary": representative.summary or draft.summary,
        "title_tokens": title_tokens,
        "summary_tokens": summary_tokens,
        "strategy_match_score": _dec(strategy_score),
        "profile_match_score": _dec(profile_score),
        "relevance_score": relevance,
        "rank_score": rank,
        "first_seen_at": first_seen,
        "last_seen_at": last_seen,
        "event_count": len(draft.events),
        "source_count": source_count,
        "platform_count": len(platforms),
        "source_names": sorted(source_names),
        "platforms": sorted(platforms),
        "heat_ranks": heat_ranks,
        "coverage_score": _dec(coverage),
        "social_score": _dec(social),
        "velocity_score": _dec(velocity),
        "asset_match_score": Decimal("0"),
        "hot_score": _dec(hot),
        "status": "ACTIVE",
        "updated_at": now,
    }


async def rebuild_workspace(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    window_hours: int = _WINDOW_HOURS,
    max_events: int = _MAX_EVENTS,
) -> dict[str, int]:
    """按窗口重建一个工作区的聚类。

    ``max_events`` 只在补历史时显式放大（一次性的 7 天重建），日常调度用默认值。
    """
    now = _now()
    window_start = now - timedelta(hours=window_hours)
    events = (
        (
            await session.execute(
                select(ExternalEvent)
                .where(
                    ExternalEvent.workspace_id == workspace_id,
                    ExternalEvent.source_type.in_(LEAD_SOURCE_TYPES),
                    ExternalEvent.discovered_at >= window_start,
                )
                # 先取最新的一批，再翻回升序建簇。反过来（升序 + limit）会在
                # 窗口超过上限时把最新的事件整批截掉，而那些事件不会消失，
                # 只是永远不再参与聚合。
                .order_by(ExternalEvent.discovered_at.desc())
                .limit(max_events)
            )
        )
        .scalars()
        .all()
    )
    events = list(reversed(events))
    if not events:
        return {"events": 0, "clusters": 0}

    source_ids = {event.rss_source_id for event in events if event.rss_source_id}
    sources = (
        (await session.execute(select(RssSource).where(RssSource.id.in_(source_ids))))
        .scalars()
        .all()
        if source_ids
        else []
    )
    source_by_id = {source.id: source for source in sources}

    from xing.services.lead_cluster_service import _relevance_vocab

    strategy_terms, profile_terms, _profile_domain = await _relevance_vocab(session, workspace_id)

    # 必须在 commit 之前读：簇归属是「上一轮的事实」，重建过程中会被改掉。
    key_by_event = await existing_cluster_keys(
        session, workspace_id=workspace_id, event_ids=[event.id for event in events]
    )

    # 聚类与打分是纯 CPU 活，必须先结束事务：库上 idle_in_transaction 超时 60 秒。
    await session.commit()

    drafts = _merge_same_key(_adopt_and_build(events, key_by_event))

    # 不再「先删窗口内的旧簇」：那一步会连带删掉马上要被复用的行，
    # 每次重建都换一批 id，前端打开中的详情会 404。改为写完再删空簇。
    values = [
        _cluster_values(workspace_id, draft, source_by_id, now, strategy_terms, profile_terms)
        for draft in drafts
    ]
    # 单条 INSERT 的参数上限是 32767，按 400 行一批写。
    rows = []
    for offset in range(0, len(values), 400):
        insert_stmt = pg_insert(EventCluster).values(values[offset : offset + 400])
        excluded = insert_stmt.excluded
        statement = insert_stmt.on_conflict_do_update(
            index_elements=[EventCluster.workspace_id, EventCluster.cluster_key],
            set_={
                "representative_event_id": excluded.representative_event_id,
                "title": excluded.title,
                "summary": excluded.summary,
                "title_tokens": excluded.title_tokens,
                "summary_tokens": excluded.summary_tokens,
                "strategy_match_score": excluded.strategy_match_score,
                "profile_match_score": excluded.profile_match_score,
                "relevance_score": excluded.relevance_score,
                "rank_score": excluded.rank_score,
                "first_seen_at": excluded.first_seen_at,
                "last_seen_at": excluded.last_seen_at,
                "event_count": excluded.event_count,
                "source_count": excluded.source_count,
                "platform_count": excluded.platform_count,
                "source_names": excluded.source_names,
                "platforms": excluded.platforms,
                "heat_ranks": excluded.heat_ranks,
                "coverage_score": excluded.coverage_score,
                "social_score": excluded.social_score,
                "velocity_score": excluded.velocity_score,
                "hot_score": excluded.hot_score,
                "status": "ACTIVE",
                "updated_at": now,
            },
        ).returning(EventCluster.id, EventCluster.cluster_key)
        rows.extend((await session.execute(statement)).all())
    id_by_key = {row.cluster_key: row.id for row in rows}

    assignments = [
        {"event_id": event.id, "cluster_id": id_by_key[draft.key]}
        for draft in drafts
        if draft.key in id_by_key
        for event in draft.events
    ]
    if assignments:
        from sqlalchemy import bindparam

        event_table = ExternalEvent.__table__
        await session.execute(
            event_table.update()
            .where(event_table.c.id == bindparam("event_id"))
            .values(cluster_id=bindparam("cluster_id")),
            assignments,
        )

    # 空簇 = 上一轮被拆出去、成员已经被重新归到新簇的残骸。留着它们就是
    # 发现页上「同一事件 4 条线索、每条只有 1 家来源」的来源。
    await session.execute(
        delete(EventCluster).where(
            EventCluster.workspace_id == workspace_id,
            ~select(ExternalEvent.id)
            .where(ExternalEvent.cluster_id == EventCluster.id)
            .exists(),
        )
    )

    # 成员数按实际归属重算：窗口滑动会让「发布时算出的条数」和真实成员脱节。
    await session.execute(
        text(
            """
            update event_clusters c
               set event_count = m.n
              from (
                    select cluster_id, count(*) as n
                      from external_events
                     where cluster_id is not null
                     group by cluster_id
                   ) m
             where m.cluster_id = c.id
               and c.workspace_id = :ws
               and c.event_count <> m.n
            """
        ),
        {"ws": workspace_id},
    )

    # 48 小时没有新报道的 cluster 降温，但仍保留在库中可追溯。
    await session.execute(
        update(EventCluster)
        .where(
            EventCluster.workspace_id == workspace_id,
            EventCluster.status == "ACTIVE",
            EventCluster.last_seen_at < now - timedelta(hours=48),
        )
        .values(status="COOLING", updated_at=now)
    )
    await session.commit()
    return {"events": len(events), "clusters": len(drafts)}


async def rebuild_all(
    session: AsyncSession, *, window_hours: int = _WINDOW_HOURS
) -> dict[str, int]:
    """重建所有在窗口内有事件的 workspace。"""
    now = _now()
    workspace_ids = (
        (
            await session.execute(
                select(ExternalEvent.workspace_id)
                .where(
                    ExternalEvent.source_type.in_(LEAD_SOURCE_TYPES),
                    ExternalEvent.discovered_at >= now - timedelta(hours=window_hours),
                )
                .distinct()
            )
        )
        .scalars()
        .all()
    )
    total_events = 0
    total_clusters = 0
    for workspace_id in workspace_ids:
        stats = await rebuild_workspace(
            session, workspace_id=workspace_id, window_hours=window_hours
        )
        total_events += stats["events"]
        total_clusters += stats["clusters"]
    return {"workspaces": len(workspace_ids), "events": total_events, "clusters": total_clusters}


__all__ = [
    "canonicalize_url",
    "rebuild_all",
    "rebuild_workspace",
]
