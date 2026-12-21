"""事件粒度的线索：候选归并、判据判定、两条排序。

## 为什么是事件粒度而不是簇

回退后不再有 ``event_clusters``，而「同一件事被 5 家媒体报道」这个信号不能丢 ——
它是热点线唯一能区分「单源热搜」和「真的在发生」的东西。所以这里在读取时用
标题二元组做大致的同故事归并（**只归并不落表**），把相同故事的事件合进一个
``StoryGroup``，``source_count`` 由此得到。

代价是每次读取都要算一遍归并（热点线 48 小时、匹配线默认 7 天，代价可接受），
好处是没有第二份事实来源：库里的 ``external_events`` 是唯一真值。

## 两条线为什么必须分开算

旧链路把「真不真、该不该写、先写哪个」压进一个 ``rank = 0.4*hot + 0.6*rel``，
而 ``rel`` 实测 96.7% 为 0，于是 0.6 的权重形同虚设，两个 tab 是同一根热度线。

这里两条线各有各的定义：

* **热点线（hot）**：先过 IP / 战略 / 资产的相关性门槛，再按 覆盖度 × 时效 ×
  社会热度放大器 排。没有画像与战略时才退回纯热度，避免冷启动页面空掉。
* **匹配线（match）**：我该先写哪条。先按 IP / 战略 / 资产做相关性预筛，
  再由判据定档；只有 ``topic`` 才进来，``material`` 留在素材箱。

## 社会热度为什么是放大器而不是加数

旧口径里 ``social`` 独占 0.25，而单源簇的 coverage 只贡献 0.30×0.2=0.06，
于是「上榜」这一个二值信号比 5 家媒体转载还值钱 —— 实测热点前 30 里 25 条是
单源热搜。这里改成乘性放大器：``heat = base * (1 + 0.35 * social)``，
只有已经被覆盖度撑起来的线索才配被放大。

## 证据为什么校验得这么死

判定里每条都必须带一句 ``evidence``，且它必须是原文子串。校验不过的判定
**直接丢弃**，不降级、不补写 —— 一条无法核对的判断比没有判断更坏。
"""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, cast
from uuid import UUID

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.config import settings
from xing.core.errors import ApiError
from xing.creative import diversity
from xing.hotlist.event_momentum import load_event_momentum
from xing.llm import task_runtime as runtime
from xing.models.event import LEAD_SOURCE_TYPES, ExternalEvent
from xing.models.lead import LeadVerdict, WorkspaceBrief
from xing.models.rss import RssSource
from xing.models.runtime import LlmPurpose
from xing.models.topic import Topic
from xing.services import brief_service, lead_relevance
from xing.services.hotlist_candidates import (
    HotlistCandidateEvent,
    HotlistCandidateSource,
    build_hotlist_candidates,
    materialize_hotlist_events,
)
from xing.services.lead_fields import json_float, json_strings
from xing.services.lead_listing import list_leads_out as list_leads_out
from xing.services.story_momentum import coverage_momentum

log = structlog.get_logger(__name__)

TIER_TOPIC = "topic"
TIER_MATERIAL = "material"
TIER_NONE = "none"

LeadEvent = ExternalEvent | HotlistCandidateEvent
LeadEventSource = RssSource | HotlistCandidateSource

#: 归一化标题时抹掉的字符：标点、空白、以及媒体爱加的前缀括号。
_NOISE = re.compile(r"[\s\u3000，。！？、；：·…—\-–—|丨/\\（）()【】\[\]「」“”\"'‘’]+")
#: 「【突发】」「[图]」这类前缀对同故事判定没有贡献。
_PREFIX = re.compile(r"^(【[^】]{0,8}】|\[[^\]]{0,8}\]|独家|快讯|突发|最新)+")

#: 报纸版面头：「01版 - 习近平将赴…」。它们是版次不是标题，判不了也读不了。
_PAGE_HEADER = re.compile(r"^\s*\d{1,2}\s*版[^-—－]{0,6}[-—－]")

#: 同故事阈值。0.62 是实测折中：再低会把「同一栏目两篇」并掉，再高会漏掉改过标题的转载。
_MERGE_THRESHOLD = 0.62
#: 包含关系另算：转载常在本站标题前加一段（「广电支持平台做付费AI短剧」vs「付费AI短剧」），
#: 这种标题的二元组交集会被前缀稀释，Jaccard 永远过不了阈值。
_CONTAIN_RATIO = 0.45
_CONTAIN_MIN_LEN = 6
#: 倒排桶过大说明这个二元组是「中国 / 我们」这类泛词；跳过它避免 7 天窗口
#: 下把上万组放进同一次候选比较。真正同故事仍会由稀有二元组或完全相同标题命中。
_BLOCK_POSTING_CAP = 100


def resolve_window_hours(kind: str, hours: int | None = None) -> int:
    """线索时间窗口：匹配线用周窗口，热点线保持 48 小时。"""
    if hours is not None:
        return hours
    return (
        settings.lead_match_window_hours
        if kind == "match"
        else settings.lead_hot_window_hours
    )


def candidate_event_limit(kind: str) -> int:
    """外部事件读取上限；匹配线按周窗口需要更大的候选预算。"""
    return (
        settings.lead_match_candidate_limit
        if kind == "match"
        else settings.lead_hot_candidate_limit
    )


def normalize_title(title: str) -> str:
    text = _PREFIX.sub("", (title or "").strip())
    return _NOISE.sub("", text).lower()


def _bigrams(text: str) -> set[str]:
    return {text[i : i + 2] for i in range(len(text) - 1)} if len(text) > 1 else {text}


@dataclass(slots=True)
class StoryGroup:
    """一个故事 + 报道它的全部事件。"""

    representative: LeadEvent
    members: list[LeadEvent] = field(default_factory=list)
    sources: dict[UUID, str] = field(default_factory=dict)
    #: 与 ``members`` 平行：每个报道者的源权重。slots 类不能动态挂属性，
    #: 所以必须是字段而不是临时 attribute。
    weights: list[float] = field(default_factory=list)
    social: float = 0.0
    #: 势头（0~1，0.5 持平）：热榜来源用榜单名次/热度变化，其余用同故事多源报道
    #: 加速度（见 ``story_momentum.coverage_momentum``）。都没有时为 None，按中性处理。
    momentum: float | None = None
    heat: float = 0.0

    @property
    def source_count(self) -> int:
        return len(self.sources)

    @property
    def source_names(self) -> list[str]:
        return sorted(set(self.sources.values()))


def _hours_since(moment: datetime | None, now: datetime) -> float:
    if moment is None:
        return 0.0
    return max(0.0, (now - moment).total_seconds() / 3600.0)


def _social_from_event(event: LeadEvent) -> float:
    """热榜名次 → 0~1。第 1 名 1.0，第 50 名 0。"""
    if event.feed_kind != "HOT_LIST":
        return 0.0
    rank = event.heat_rank or 0
    if rank <= 0:
        return 0.6
    return max(0.0, 1.0 - (rank - 1) / 50.0)


def _source_weight(source: LeadEventSource | None, event: LeadEvent) -> float:
    """文章源的粗略权重。

    没有 ``authority`` 列（它是被回退掉的 0072 迁移引入的），所以这里只能按
    分类与平台估：播客/公众号这类「有人写的」比聚合站更值得当真来源。
    """
    if source is None:
        return 0.4
    if source.feed_kind == "HOT_LIST":
        return 0.5
    category = (source.category or "").strip()
    if category in {"播客", "公众号"}:
        return 0.8
    if source.source_platform in {"WECHAT"}:
        return 0.8
    return 0.6


def _heat(group: StoryGroup, now: datetime) -> float:
    coverage = min(1.0, sum(group.weights) / 3.0)
    freshness = 1.0 / (1.0 + _hours_since(group.representative.source_published_at
                                         or group.representative.discovered_at, now) / 24.0)
    base = 0.55 * coverage + 0.45 * freshness
    # 势头是温和的乘性修正：0.5（持平/无数据）→ ×1.0，满格 → ×1.2。
    # 只在已经被覆盖度撑起来的热度上放大，不会把单条新上榜抬成热点。
    motion = 0.5 if group.momentum is None else group.momentum
    return round(
        min(1.0, base * (1.0 + 0.35 * group.social) * (0.8 + 0.4 * motion)),
        4,
    )


async def build_groups_for(
    session: AsyncSession, rows: list[tuple[LeadEvent, LeadEventSource | None]]
) -> list[StoryGroup]:
    """加载事件的热榜势头后再归并。

    势头只存在于 ``hotlist_snapshots`` 里，不在事件行上；先批量取一次
    （只查能从 ``newsnow:`` 溯源的事件），再交给纯函数 ``build_groups``。
    """
    motion = await load_event_momentum(session, [event for event, _ in rows])
    return build_groups(
        rows, momentum={event_id: item.score for event_id, item in motion.items()}
    )


def build_groups(
    rows: list[tuple[LeadEvent, LeadEventSource | None]],
    *,
    now: datetime | None = None,
    momentum: dict[UUID, float] | None = None,
) -> list[StoryGroup]:
    """把事件按标题相似度归并成故事。

    用倒排索引只在共享二元组的组之间比较，避免 O(n²) 全量两两比自己。
    ``momentum`` 按事件 id 传入热榜势头分；同故事取成员里最高的一个。
    """
    now = now or datetime.now(UTC)
    groups: list[StoryGroup] = []
    index: dict[str, list[int]] = {}
    exact_index: dict[str, int] = {}
    grams_cache: list[set[str]] = []
    texts: list[str] = []

    for event, source in rows:
        normalized = normalize_title(event.title)
        grams = _bigrams(normalized)

        # 只在共享二元组的组之间比较：包含关系必然共享被包含方的全部二元组，
        # 所以这一步同时覆盖「同一标题的转载」与「加前缀的转载」，不必全表再扫一遍。
        candidate_ids: set[int] = set()
        exact = exact_index.get(normalized)
        if exact is not None:
            candidate_ids.add(exact)
        for gram in grams:
            posting = index.get(gram)
            if posting is not None and len(posting) <= _BLOCK_POSTING_CAP:
                candidate_ids.update(posting)

        best_id = -1
        best_score = 0.0
        for gid in candidate_ids:
            other = grams_cache[gid]
            if not other:
                continue
            intersection = len(grams & other)
            if intersection < 2:
                continue
            union = len(grams | other)
            score = intersection / union if union else 0.0
            if score < _MERGE_THRESHOLD:
                # 转载常在本站标题前加一段，二元组交集被前缀稀释，Jaccard 过不了阈值。
                short, long = sorted((normalized, texts[gid]), key=len)
                if (
                    len(short) >= _CONTAIN_MIN_LEN
                    and short in long
                    and len(short) / len(long) >= _CONTAIN_RATIO
                ):
                    score = _MERGE_THRESHOLD
            if score > best_score:
                best_score, best_id = score, gid

        if best_id >= 0 and best_score >= _MERGE_THRESHOLD:
            group = groups[best_id]
            group.members.append(event)
            group.weights.append(_source_weight(source, event))
            group.sources[event.rss_source_id or event.id] = source.name if source else "未知来源"
            group.social = max(group.social, _social_from_event(event))
            incoming = momentum.get(event.id) if momentum else None
            if incoming is not None:
                group.momentum = (
                    incoming if group.momentum is None else max(group.momentum, incoming)
                )
            continue

        groups.append(
            StoryGroup(
                representative=event,
                members=[event],
                sources={event.rss_source_id or event.id: source.name if source else "未知来源"},
                weights=[_source_weight(source, event)],
                social=_social_from_event(event),
                momentum=momentum.get(event.id) if momentum else None,
            )
        )
        grams_cache.append(grams)
        texts.append(normalized)
        exact_index[normalized] = len(groups) - 1
        for gram in grams:
            index.setdefault(gram, []).append(len(groups) - 1)


    for group in groups:
        if group.momentum is None:
            # 热榜来源有快照势头；其余退回同故事覆盖度势头，两者都没有保留 None。
            group.momentum = coverage_momentum(group.members, now=now)
        group.heat = _heat(group, now)
    return groups


async def story_momentum_map(
    session: AsyncSession, workspace_id: UUID, *, hours: int = 48
) -> dict[UUID, float]:
    """事件 id → 故事势头（0~1）；热榜来源优先，其余用覆盖度态势。"""
    rows = await load_candidates(session, workspace_id, hours=hours)
    groups = await build_groups_for(session, rows)
    return {
        member.id: group.momentum
        for group in groups
        if group.momentum is not None
        for member in group.members
    }


async def load_candidates(
    session: AsyncSession,
    workspace_id: UUID,
    *,
    hours: int = 48,
    limit: int = 4000,
    include_hotlist: bool = True,
) -> list[tuple[LeadEvent, LeadEventSource | None]]:
    """取窗口内的事件，并合并公共热榜作为只读候选。

    外部事件仍只取当前 workspace 自己的 external_events；热榜是公共
    hotlist_items，不复制到租户表，只在进入候选池时适配成事件形状。
    已有同一条热榜的 external_events（例如之前调研过）会按 external_id
    去重，避免同一来源在故事组里算两次。
    """
    cutoff = datetime.now(UTC) - timedelta(hours=hours)
    rows = (
        await session.execute(
            select(ExternalEvent, RssSource)
            .join(RssSource, RssSource.id == ExternalEvent.rss_source_id, isouter=True)
            .where(
                ExternalEvent.workspace_id == workspace_id,
                ExternalEvent.discovered_at >= cutoff,
                ExternalEvent.source_type.in_(LEAD_SOURCE_TYPES),
                ExternalEvent.url.isnot(None),
            )
            .order_by(ExternalEvent.discovered_at.desc())
            .limit(limit)
        )
    ).all()
    candidates: list[tuple[LeadEvent, LeadEventSource | None]] = [
        (event, source)
        for event, source in rows
        if not _PAGE_HEADER.match(event.title or "")
    ]
    if not include_hotlist:
        return candidates

    seen_external_ids = {event.external_id for event, _source in candidates}
    for hot_event, hot_source in await build_hotlist_candidates(
        session, workspace_id=workspace_id, cutoff=cutoff
    ):
        if hot_event.external_id in seen_external_ids:
            continue
        if _PAGE_HEADER.match(hot_event.title or ""):
            continue
        seen_external_ids.add(hot_event.external_id)
        candidates.append((hot_event, hot_source))
    return candidates


# ---------------------------------------------------------------- 判定


def _compose_judge_prompt(brief: WorkspaceBrief, title: str, summary: str, body: str) -> str:
    pillars = "\n".join(
        f"- {p.get('id')} {p.get('name')}（份额 {p.get('share')}）\n"
        f"  要：{'；'.join(json_strings(p.get('must_have'))) or '未定义'}\n"
        f"  不要：{'；'.join(json_strings(p.get('must_not'))) or '无'}"
        for p in brief.pillars
    )
    guards = "\n".join(f"- {diversity.normalize_guard(g)}" for g in brief.guards) or "- 无"
    rules = brief.title_rules or {}
    return f"""## 这是谁的账号
{brief.identity}

## 栏目与条件
{pillars}

## 红线（命中任意一条直接判 none）
{guards}

## 标题规则
不超过 {rules.get('max_chars', 12)} 字；允许 {rules.get('forms') or []}；
禁止 {rules.get('forbid') or []}

## 待判的这条内容
标题：{title}
摘要：{summary or '（无）'}
正文节选：{body or '（无正文，只能依据标题与摘要判断，这种情况置信度不要给高）'}

## 判断方法
先找两个入口，命中任一即为「有戏」：
1. 画面：有一个具体到能指认的场景或动作（地点 + 谁 + 做了什么）。
2. 说法：有一句能直接当标题的话，哪怕整篇是篇资讯。

然后定档：
- topic：能直接立项写成这个账号的稿子（入口命中 + 落在某个栏目 + 不触红线）。
- material：主题相关但不能直接写成一篇（触红线、或是资讯/数据/反例，只能引用）。
- none：与这个账号无关。

## 硬要求
- 最多给 3 条线索。同一事件如果有多个互不重复的写法，分别列出来；没有就只给 1 条。
- 每条 evidence 必须从上面的「标题」「摘要」「正文节选」里**逐字复制**一段原文，
  不得翻译、不得改写、不得自己造句。某条找不到证据就丢掉那条，不要丢掉整个事件。
- headline 用他的语气，不超过 {rules.get('max_chars', 12)} 字，不用问号感叹号。
- angle 一句话说清从哪写进去，不超过 30 字。

只输出 JSON：
{{"clues": [
  {{"tier": "topic|material|none", "kind": "scene|phrase", "pillar_id": "p1",
    "headline": "...", "angle": "...", "evidence": "...",
    "evidence_field": "title|summary|full_text",
    "confidence": 0.0, "reason": "不超过 20 字"}}
]}}
如果一条都不值得写，输出 {{"clues": []}}。"""


def _parse_json(text: str) -> dict[str, Any] | None:
    cleaned = re.sub(r"^```(?:json)?|```$", "", (text or "").strip(), flags=re.M).strip()
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        parsed = json.loads(cleaned[start : end + 1])
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _pick_evidence(
    evidence: str,
    *,
    title: str,
    summary: str,
    preferred: str,
    full_text: str = "",
) -> tuple[str, str] | None:
    """把模型给的证据落回 title / summary / full_text。返回 (evidence, field)。"""
    quote = (evidence or "").strip().strip("「」“”\"'")
    if len(quote) < 4:
        return None
    fields = (("title", title), ("summary", summary), ("full_text", full_text))
    for name, text in fields:
        if quote and quote in (text or ""):
            return _shorten(quote), name
    # 模型偶尔会把引文里的空格/标点改掉，做一次宽松比对再决定是否接受。
    compact_quote = _NOISE.sub("", quote)
    if len(compact_quote) >= 4:
        for name, text in fields:
            if compact_quote in _NOISE.sub("", text or ""):
                return _shorten(quote), name
    return None


def _shorten(quote: str, limit: int = 80) -> str:
    """卡片上放不下整段。截断只取前缀，所以「是原文子串」依然成立。"""
    if len(quote) <= limit:
        return quote
    window = quote[:limit]
    for mark in ("。", "！", "？", "；", "，", "、"):
        cut = window.rfind(mark)
        if cut >= limit // 2:
            return window[: cut + 1]
    return window


def _clean_headline(headline: str | None, brief: WorkspaceBrief) -> str | None:
    rules = brief.title_rules or {}
    limit = int(json_float(rules.get("max_chars"), 12))
    text = (headline or "").strip().strip("「」“”")
    if not text:
        return None
    if any(token and token in text for token in json_strings(rules.get("forbid"))):
        return None
    return text if len(text) <= limit * 2 else None


def _none_verdict(
    brief: WorkspaceBrief,
    event: ExternalEvent,
    reason: str | None = None,
    *,
    model: str | None = None,
) -> LeadVerdict:
    """把「无关」也落成一行，避免同一条事件每次点开都重复付费判定。"""
    return LeadVerdict(
        workspace_id=event.workspace_id,
        event_id=event.id,
        brief_version=brief.version,
        tier=TIER_NONE,
        kind=None,
        status="NEW",
        clue_index=0,
        pillar_id=None,
        pillar_name=None,
        headline=None,
        angle=None,
        evidence=None,
        evidence_field=None,
        confidence=0.0,
        reason=(reason or "").strip() or None,
        model=model or settings.llm_model,
    )


def _verdict_from_payload(
    brief: WorkspaceBrief,
    event: ExternalEvent,
    parsed: dict[str, Any],
    *,
    title: str,
    summary: str,
    body: str,
    model: str | None = None,
) -> LeadVerdict | None:
    tier = str(parsed.get("tier") or "").strip().lower()
    if tier not in {TIER_TOPIC, TIER_MATERIAL, TIER_NONE}:
        return None
    if tier == TIER_NONE:
        return _none_verdict(brief, event, str(parsed.get("reason") or ""), model=model)

    evidence = _pick_evidence(
        str(parsed.get("evidence") or ""),
        title=title,
        summary=summary,
        preferred=str(parsed.get("evidence_field") or ""),
        full_text=body,
    )
    # 判成 topic/material 却给不出可核对证据的，一律丢弃：没有证据的判断无法被信任。
    if evidence is None:
        log.info("lead.evidence_unverifiable", event_id=str(event.id), tier=tier)
        return None

    pillar_id = str(parsed.get("pillar_id") or "").strip() or None
    pillar = next((p for p in brief.pillars if p.get("id") == pillar_id), None)
    if pillar is None:
        return None

    try:
        confidence = max(0.0, min(1.0, float(parsed.get("confidence") or 0)))
    except (TypeError, ValueError):
        confidence = 0.0

    kind: str | None = str(parsed.get("kind") or "").strip().lower()
    if kind not in ("scene", "phrase"):
        kind = None

    return LeadVerdict(
        workspace_id=event.workspace_id,
        event_id=event.id,
        brief_version=brief.version,
        tier=tier,
        kind=kind,
        status="NEW",
        clue_index=0,
        pillar_id=pillar_id,
        pillar_name=str(pillar.get("name")),
        headline=_clean_headline(parsed.get("headline"), brief),
        angle=(str(parsed.get("angle") or "").strip() or None),
        evidence=evidence[0],
        evidence_field=evidence[1],
        confidence=confidence,
        reason=(str(parsed.get("reason") or "").strip() or None),
        model=model or settings.llm_model,
    )


async def _judge_one(
    brief: WorkspaceBrief,
    event: ExternalEvent,
    semaphore: asyncio.Semaphore,
    run_id: UUID,
) -> list[LeadVerdict]:
    title = (event.title or "").strip()
    summary = (event.summary or "").strip()
    body = (event.full_text or "").strip()[:1800]
    prompt = _compose_judge_prompt(brief, title, summary, body)

    async with semaphore:
        try:
            step_no = await runtime.begin_step(run_id)
            response = await runtime.call_model(
                run_id,
                purpose=LlmPurpose.ANALYZE,
                step_no=step_no,
                system=(
                    "你是这本刊物的责任编辑，只判断「这条能不能写成这个号的一篇稿」。"
                    "只输出 JSON。"
                ),
                prompt=prompt,
                max_output_tokens=900,
                temperature=0.2,
                json_object=True,
            )
        except runtime.RunError:
            # 预算/步数耗尽必须让整批停手，不能伪装成“这条没线索”。
            raise
        except Exception as exc:  # noqa: BLE001 —— 单条供应商失败不该拖垮整批
            log.warning("lead.judge_failed", event_id=str(event.id), error=str(exc)[:160])
            return []

    parsed = _parse_json(response.text)
    if parsed is None:
        return []

    raw_clues = parsed.get("clues")
    payloads: list[dict[str, Any]]
    if isinstance(raw_clues, list):
        payloads = [item for item in raw_clues if isinstance(item, dict)][:3]
    else:
        payloads = [parsed]

    if not payloads:
        # 模型明确说「没有」，落一行 none 作为缓存；否则下次点开还要再付费。
        tier = str(parsed.get("tier") or "").strip().lower()
        if tier == TIER_NONE:
            return [
                _none_verdict(
                    brief,
                    event,
                    str(parsed.get("reason") or ""),
                    model=response.model,
                )
            ]
        return []

    verdicts: list[LeadVerdict] = []
    seen: set[tuple[str, str]] = set()
    for payload in payloads:
        verdict = _verdict_from_payload(
            brief,
            event,
            payload,
            title=title,
            summary=summary,
            body=body,
            model=response.model,
        )
        if verdict is None or verdict.tier == TIER_NONE:
            continue
        key = (
            verdict.pillar_id or "",
            _NOISE.sub("", (verdict.headline or verdict.angle or verdict.evidence or "")).lower(),
        )
        if key in seen:
            continue
        seen.add(key)
        verdicts.append(verdict)

    if not verdicts:
        tier = str(parsed.get("tier") or "").strip().lower()
        if tier == TIER_NONE and not isinstance(raw_clues, list):
            return [
                _none_verdict(
                    brief,
                    event,
                    str(parsed.get("reason") or ""),
                    model=response.model,
                )
            ]
        return []

    for index, verdict in enumerate(verdicts[:3]):
        verdict.clue_index = index
    return verdicts[:3]


async def _judge_with_runtime(
    *,
    workspace_id: UUID,
    brief: WorkspaceBrief,
    events: list[ExternalEvent],
    timeout_seconds: float | None = None,
) -> tuple[UUID, list[list[LeadVerdict]]]:
    """显式判定批次统一走 Agent Runtime；由调用方在 verdict 落库后收尾 run。"""
    if not events:
        raise ValueError("events 不能为空")
    max_cost = Decimal(str(settings.lead_judge_max_cost)) * Decimal(len(events))
    max_cost = max(max_cost, Decimal(str(settings.lead_judge_max_cost)))
    run_id = await runtime.start_run(
        runtime.RunSpec(
            workspace_id=workspace_id,
            agent_name="lead_judge",
            goal=f"线索判定批次：{len(events)} 条",
            max_steps=len(events) + 2,
            max_tokens=max(20_000, len(events) * 4_000),
            max_cost=max_cost,
        )
    )
    semaphore = asyncio.Semaphore(max(1, settings.llm_max_concurrency))
    tasks = [
        asyncio.create_task(_judge_one(brief, event, semaphore, run_id))
        for event in events
    ]
    try:
        if timeout_seconds is None:
            judged = list(await asyncio.gather(*tasks))
        else:
            done_tasks, still_running = await asyncio.wait(
                tasks, timeout=max(0.1, timeout_seconds)
            )
            for task in still_running:
                task.cancel()
            await asyncio.gather(*still_running, return_exceptions=True)
            if still_running:
                log.warning(
                    "lead.judge_deadline",
                    workspace_id=str(workspace_id),
                    requested=len(events),
                    completed=len(done_tasks),
                    timeout_seconds=timeout_seconds,
                )
            judged = []
            for task in done_tasks:
                if task.cancelled():
                    continue
                exc = task.exception()
                if isinstance(exc, runtime.RunError):
                    raise exc
                if exc is not None:
                    log.warning(
                        "lead.judge_task_failed",
                        workspace_id=str(workspace_id),
                        error=str(exc)[:160],
                    )
                    continue
                judged.append(task.result())
    except BaseException as exc:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await runtime.close_run_safely(run_id, exc)
        raise
    return run_id, judged


async def judge_events(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    brief: WorkspaceBrief,
    events: list[ExternalEvent],
    limit: int,
) -> dict[UUID, LeadVerdict]:
    """判定前 ``limit`` 条事件；已判过的直接复用，不重复付费。"""
    event_ids = [event.id for event in events]
    if not event_ids:
        return {}
    existing = {
        row.event_id: row
        for row in (
            await session.execute(
                select(LeadVerdict).where(
                    LeadVerdict.workspace_id == workspace_id,
                    LeadVerdict.brief_version == brief.version,
                    LeadVerdict.clue_index == 0,
                    LeadVerdict.event_id.in_(event_ids),
                )
            )
        ).scalars()
    }

    pending_events = [event for event in events if event.id not in existing][:limit]
    if not pending_events:
        return existing

    run_id, judged = await _judge_with_runtime(
        workspace_id=workspace_id,
        brief=brief,
        events=pending_events,
        timeout_seconds=settings.lead_judge_timeout_seconds,
    )

    fresh = [verdict for group in judged for verdict in group]
    try:
        if fresh:
            session.add_all(fresh)
            await session.commit()
            for verdict in fresh:
                if verdict.clue_index == 0:
                    existing[verdict.event_id] = verdict
    except BaseException as exc:
        await runtime.close_run_safely(run_id, exc)
        raise
    await runtime.finish_run(
        run_id,
        output={
            "requested": len(pending_events),
            "accepted_events": len({verdict.event_id for verdict in fresh}),
        },
    )

    log.info(
        "lead.judged",
        workspace_id=str(workspace_id),
        requested=len(pending_events),
        accepted=len(fresh),
        accepted_events=len({verdict.event_id for verdict in fresh}),
        dropped=len(pending_events) - len({verdict.event_id for verdict in fresh}),
    )
    return existing


# ---------------------------------------------------------------- 读取


@dataclass(slots=True)
class LeadItem:
    event_id: UUID
    title: str
    url: str | None
    summary: str | None
    source_names: list[str]
    source_count: int
    published_at: datetime | None
    heat: float
    social: float
    #: 热榜势头（0~1）；非热榜来源或缺少参照快照时为 None。
    momentum: float | None = None
    #: 与账号 / IP / 资产 / 战略的综合契合度（lead_relevance 的口径）。
    #: 推荐页需要它和热度放在同一把尺子上比较，而不是只拿分项权重再算一遍。
    personal_fit: float = 0.0
    #: 同题聚类 id（若事件已归入某个簇），用于跨来源去重。
    cluster_id: UUID | None = None
    profile_match_score: float = 0.0
    strategy_match_score: float = 0.0
    asset_match_score: float = 0.0
    style_match_score: float = 0.0
    match_reasons: list[str] = field(default_factory=list)
    context_missing: bool = False
    verdict: LeadVerdict | None = None
    researching_topic_id: UUID | None = None


def _as_item(
    group: StoryGroup,
    verdict: LeadVerdict | None,
    topic_id: UUID | None,
    score: lead_relevance.LeadScore | None = None,
) -> LeadItem:
    event = group.representative
    return LeadItem(
        event_id=event.id,
        title=event.title,
        url=event.url,
        summary=event.summary,
        source_names=group.source_names[:4],
        source_count=group.source_count,
        published_at=event.source_published_at or event.discovered_at,
        heat=group.heat,
        social=group.social,
        momentum=group.momentum,
        personal_fit=score.personal_fit if score else 0.0,
        cluster_id=event.cluster_id,
        profile_match_score=score.profile_match if score else 0.0,
        strategy_match_score=score.strategy_match if score else 0.0,
        asset_match_score=score.asset_match if score else 0.0,
        style_match_score=score.style_match if score else 0.0,
        match_reasons=score.reasons if score else [],
        context_missing=score.context_missing if score else True,
        verdict=verdict,
        researching_topic_id=topic_id,
    )


def _weighted_terms(brief: WorkspaceBrief) -> list[tuple[str, float]]:
    """判据里的内容词 + 栏目份额。

    这是匹配线预筛的唯一输入。用栏目名或抽象概念检索是旧链路的错
    （「网络与人」不会出现在任何标题里），所以这里只认编译出来的具体题材词。
    """
    terms: dict[str, float] = {}
    for pillar in brief.pillars:
        share = json_float(pillar.get("share"), 0.0) or 0.05
        for term in json_strings(pillar.get("content_terms")):
            text = str(term).strip()
            if len(text) >= 2:
                terms[text] = max(terms.get(text, 0.0), share)
    return sorted(terms.items(), key=lambda pair: pair[1], reverse=True)


def _affinity(text: str, weighted: list[tuple[str, float]]) -> float:
    return sum(weight for term, weight in weighted if term in text)


def match_pool(
    groups: list[StoryGroup], brief: WorkspaceBrief, *, cap: int = 120, fill: int = 20
) -> list[StoryGroup]:
    """匹配线的候选池：先按题材词命中挑，再按热度补齐。

    顺序不能反。按热度挑人就是旧链路：最热的一批全是时政，判完 30 条 30 条 none。
    这里挑出来的人只是「值得花一次模型调用去读」，定档仍由判据决定。
    """
    weighted = _weighted_terms(brief)
    if not weighted:
        return sorted(groups, key=lambda g: g.heat, reverse=True)[:cap]

    ranked: list[tuple[float, float, StoryGroup]] = []
    for group in groups:
        blob = f"{group.representative.title} {group.representative.summary or ''}"
        score = _affinity(blob, weighted)
        if score > 0:
            ranked.append((score, group.heat, group))
    ranked.sort(key=lambda row: (row[0], row[1]), reverse=True)

    picked = [row[2] for row in ranked[:cap]]
    picked_ids = {group.representative.id for group in picked}
    # 命中不足时用热度补齐，宁可多判几条也不让页面空着。
    if len(picked) < fill:
        for group in sorted(groups, key=lambda g: g.heat, reverse=True):
            if len(picked) >= fill:
                break
            if group.representative.id not in picked_ids:
                picked_ids.add(group.representative.id)
                picked.append(group)
    return picked


def match_pool_by_relevance(
    groups: list[StoryGroup],
    ctx: lead_relevance.LeadContext,
    *,
    cap: int = 120,
) -> list[tuple[StoryGroup, lead_relevance.LeadScore]]:
    """匹配线预筛：只留下与 IP/战略/资产有明确交集的组。

    这里不再「命中不足就用最热补齐」——那正是社媒热点混进匹配线的原因。
    宁可返回不足，也不把无关内容塞进来。
    """
    now = datetime.now(UTC)
    scored: list[tuple[StoryGroup, lead_relevance.LeadScore]] = []
    for group in groups:
        event = group.representative
        score = lead_relevance.score_lead(
            ctx=ctx,
            title=event.title,
            summary=event.summary,
            source_type=event.source_type,
            source_kind=event.source_kind,
            occurred_at=event.source_published_at or event.discovered_at,
            url=event.url,
            now=now,
            semantic=lead_relevance.semantic_match(ctx, event),
        )
        if ctx.has_profile or ctx.has_strategy:
            if not score.suitable:
                continue
        elif score.asset_match <= 0 and (score.semantic or 0.0) < 0.55:
            continue
        scored.append((group, score))
    scored.sort(key=lambda pair: (pair[1].personal_fit, pair[0].heat), reverse=True)
    return scored[:cap]


async def materialize_story_representatives(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    groups: list[StoryGroup],
) -> list[ExternalEvent]:
    """把故事组里的虚拟热榜代表替换为已落库的 ExternalEvent。

    线索判定要写 lead_verdicts.event_id -> external_events.id 外键，
    调研工作流也需要真实事件。只有进入需要判定的候选组才落库，避免把
    全量公共热榜复制进每个 workspace。
    """
    replacements = await materialize_hotlist_events(
        session,
        workspace_id=workspace_id,
        events=[group.representative for group in groups],
    )
    if replacements:
        for group in groups:
            replacement = replacements.get(group.representative.id)
            if replacement is not None:
                group.representative = replacement
    return [cast("ExternalEvent", group.representative) for group in groups]


async def list_leads(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    brief: WorkspaceBrief,
    kind: str,
    limit: int,
    hours: int | None = None,
    judge: bool = False,
) -> list[LeadItem]:
    window_hours = resolve_window_hours(kind, hours)
    rows = await load_candidates(
        session,
        workspace_id,
        hours=window_hours,
        limit=candidate_event_limit(kind),
    )
    groups = await build_groups_for(session, rows)
    ctx = await lead_relevance.load_context(
        session, workspace_id=workspace_id, corpus=lead_relevance.corpus_texts(rows)
    )
    await lead_relevance.prepare_semantic(
        session,
        ctx,
        [group.representative for group in groups],
        allow_remote=False,
    )

    candidate_event_ids = [group.representative.id for group in groups]
    topic_ids = (
        {
            row.seed_event_id: row.id
            for row in (
                await session.execute(
                    select(Topic.id, Topic.seed_event_id).where(
                        Topic.workspace_id == workspace_id,
                        Topic.seed_event_id.in_(candidate_event_ids),
                    )
                )
            ).all()
        }
        if candidate_event_ids
        else {}
    )

    if kind == "match":
        pairs = match_pool_by_relevance(groups, ctx, cap=settings.lead_match_pool_cap)
        groups = [group for group, _score in pairs]
        judged_events: list[ExternalEvent] = []
        if judge:
            # 热榜候选在预筛通过后才落库，避免每轮把全量公共热榜写进租户。
            judged_events = await materialize_story_representatives(
                session, workspace_id=workspace_id, groups=groups
            )
        score_by_event = {group.representative.id: score for group, score in pairs}
        if judge:
            verdicts = await judge_events(
                session,
                workspace_id=workspace_id,
                brief=brief,
                events=judged_events,
                limit=min(max(limit * 4, 40), 80),
            )
        else:
            # 发现页首屏不能等模型：只复用已有判定，未判的留给用户点「再判一批」。
            verdicts = {
                row.event_id: row
                for row in (
                    await session.execute(
                        select(LeadVerdict).where(
                            LeadVerdict.workspace_id == workspace_id,
                            LeadVerdict.brief_version == brief.version,
                            LeadVerdict.clue_index == 0,
                            LeadVerdict.event_id.in_(
                                [group.representative.id for group in groups]
                            ),
                        )
                    )
                ).scalars()
            }
        items = []
        for group in groups:
            verdict = verdicts.get(group.representative.id)
            if verdict is None or verdict.tier != TIER_TOPIC or verdict.status == "IGNORED":
                continue
            items.append(
                _as_item(
                    group,
                    verdict,
                    topic_ids.get(group.representative.id),
                    score_by_event.get(group.representative.id),
                )
            )
        shares = {
            str(p.get("id")): json_float(p.get("share"), 0.0) for p in brief.pillars
        }
        items.sort(
            key=lambda item: shares.get(str(item.verdict.pillar_id), 0.0)  # type: ignore[union-attr]
            * float(item.verdict.confidence)  # type: ignore[union-attr]
            * (0.4 + 0.6 * item.profile_match_score)
            * (0.4 + 0.6 * item.strategy_match_score)
            * (0.5 + 0.5 * item.heat),
            reverse=True,
        )
        return items[:limit]

    # 热点线：仍按热度排，但先按 IP/战略/资产做相关性门槛。
    # 没有画像/战略时退回纯热度，避免冷启动页面空掉。
    now = datetime.now(UTC)
    scored_hot: list[tuple[StoryGroup, lead_relevance.LeadScore]] = []
    for group in groups:
        event = group.representative
        score = lead_relevance.score_lead(
            ctx=ctx,
            title=event.title,
            summary=event.summary,
            source_type=event.source_type,
            source_kind=event.source_kind,
            occurred_at=event.source_published_at or event.discovered_at,
            url=event.url,
            now=now,
            semantic=lead_relevance.semantic_match(ctx, event),
        )
        if (ctx.has_profile or ctx.has_strategy) and not score.suitable:
            continue
        scored_hot.append((group, score))
    scored_hot.sort(key=lambda pair: (pair[1].hot_score, pair[0].heat), reverse=True)
    top_pairs = scored_hot[:limit]
    top = [group for group, _score in top_pairs]
    hot_scores = {group.representative.id: score for group, score in top_pairs}
    verdicts = {
        row.event_id: row
        for row in (
            await session.execute(
                select(LeadVerdict).where(
                    LeadVerdict.workspace_id == workspace_id,
                    LeadVerdict.brief_version == brief.version,
                    LeadVerdict.clue_index == 0,
                    LeadVerdict.event_id.in_([g.representative.id for g in top]),
                )
            )
        ).scalars()
    }
    items = []
    for group in top:
        verdict = verdicts.get(group.representative.id)
        if verdict is not None and verdict.status == "IGNORED":
            continue
        items.append(
            _as_item(
                group,
                verdict,
                topic_ids.get(group.representative.id),
                hot_scores.get(group.representative.id),
            )
        )
    return items




async def judge_event_on_demand(
    session: AsyncSession, *, workspace_id: UUID, event_id: UUID
) -> list[LeadVerdict]:
    """按需判定单条事件。已有同 brief_version 的判定直接复用。"""
    event = await session.scalar(
        select(ExternalEvent).where(
            ExternalEvent.id == event_id,
            ExternalEvent.workspace_id == workspace_id,
        )
    )
    if event is None:
        raise ApiError(404, "EVENT_NOT_FOUND", "事件不存在")

    brief = await brief_service.get_brief(session, workspace_id=workspace_id)
    existing = list(
        (
            await session.execute(
                select(LeadVerdict)
                .where(
                    LeadVerdict.workspace_id == workspace_id,
                    LeadVerdict.event_id == event_id,
                    LeadVerdict.brief_version == brief.version,
                )
                .order_by(LeadVerdict.clue_index)
            )
        ).scalars()
    )
    if existing:
        return [verdict for verdict in existing if verdict.tier != TIER_NONE]

    run_id, judged = await _judge_with_runtime(
        workspace_id=workspace_id,
        brief=brief,
        events=[event],
    )
    verdicts = judged[0] if judged else []
    try:
        if verdicts:
            session.add_all(verdicts)
            await session.commit()
            for verdict in verdicts:
                await session.refresh(verdict)
    except BaseException as exc:
        await runtime.close_run_safely(run_id, exc)
        raise
    await runtime.finish_run(
        run_id,
        output={"requested": 1, "accepted_events": 1 if verdicts else 0},
    )
    return [verdict for verdict in verdicts if verdict.tier != TIER_NONE]


async def update_verdict_status(
    session: AsyncSession, *, workspace_id: UUID, verdict_id: UUID, status: str
) -> LeadVerdict:
    verdict = await session.scalar(
        select(LeadVerdict).where(
            LeadVerdict.id == verdict_id,
            LeadVerdict.workspace_id == workspace_id,
        )
    )
    if verdict is None:
        raise ApiError(404, "VERDICT_NOT_FOUND", "线索判定不存在")
    verdict.status = status
    await session.commit()
    await session.refresh(verdict)
    return verdict
