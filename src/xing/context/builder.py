"""把一个工作区的材料压进一个 token 预算里。

写作链路的输入端不是「查什么给什么」，而是「有几样东西必须在场，剩下的按预算
取舍」。所以这里做的是**裁剪**，不是查询：

    profile    我是谁。永远在场 —— 少了它，模型会写出一篇没有作者的通用文章。
    style      我怎么说。习惯 + 硬约束 + 范文，来自 ``creator_voices``。
    pillars    我讲哪几条线。决定选题归属，按权重降序。
    knowledge  我自己的材料。按检索分数降序，这是唯一「可能一条都塞不进」的部分。
    evidence   外部事实。给了 ``topic_id`` 就是**这道选题**的证据（按关系强度降序），
               没给才退回「按发现时间降序取最近几条」。

## 为什么预算按「顺序」分而不是按「比例」分

比例分配在小预算下会产生荒谬的结果：预算 1000 时，五等分会给「我是谁」留 200
token —— 那是半句话。顺序分配（profile 先拿满，剩下的按优先级给后面）保证
**砍掉的总是最不重要的那段**，而不是每段都被砍一半。

## 为什么同分要有次级排序键

``dropped`` 的数量会被测试断言（「预算不足时丢弃顺序稳定」）。如果排序在同分
时依赖数据库返回顺序，同一条用例今天通过明天红，而且红的时候看起来像预算算错。
所有排序都补了 id 作为次级键，让它成为输入的纯函数。
"""

from __future__ import annotations

import re
from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID

import structlog
from sqlalchemy import case, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.creative import diversity
from xing.creative.handoff import load_strategy_text
from xing.editorial.tokens import estimate_tokens, truncate
from xing.knowledge import usage
from xing.models.content import Content, ContentVersion
from xing.models.event import ExternalEvent, SourceType
from xing.models.knowledge import KnowledgeItem
from xing.models.profile import IpContentPillar, IpProfile
from xing.models.topic import TopicEvent
from xing.retrieval import service as retrieval
from xing.schemas.knowledge import SearchHit
from xing.services import voice_service
from xing.style import shape as shape_tools

if TYPE_CHECKING:
    from xing.style.context import VoiceShape

log = structlog.get_logger(__name__)

#: 各段的默认上限。数字来源：profile 是一屏身份描述（约 400 字），知识是
#: 2~4 块的切片，证据是 5~8 条标题+摘要。加起来约 4900 token，在主流模型的
#: 有效上下文里占比很小，但足够让模型「知道在为谁写、手里有什么」。
PROFILE_TOKENS = 800
#: 风格包：整篇原文范文 + 可执行硬约束。仿写必须看到完整文章，900 token 级别
#: 的切片装不下任何一篇；单独给 6000，3 篇千字文可整篇装入，永不截断。
STYLE_TOKENS = 6000
#: 战略段（定位 / 读者 / 语气 / 标题规则）。它是「怎么写」的硬约束，
#: 排在风格之前：风格来自范文统计，战略来自用户的明确选择，后者优先。
#: 完整战略归一化后约 900~1200 token（含内容线、标题禁令、风险边界）；
#: 给 1400 才不会截在「标题」那一行把后面的内容线与底线全砍掉。
STRATEGY_TOKENS = 1400
#: 最近文章负样例：只用来告诉模型「不要复用这些进入方式」，不是结构库。
DIVERSITY_TOKENS = 900
PILLAR_TOKENS = 300
KNOWLEDGE_TOKENS = 2000
EVIDENCE_TOKENS = 1500

DEFAULT_BUDGET = (
    PROFILE_TOKENS
    + STRATEGY_TOKENS
    + STYLE_TOKENS
    + DIVERSITY_TOKENS
    + PILLAR_TOKENS
    + KNOWLEDGE_TOKENS
    + EVIDENCE_TOKENS
)

#: 证据默认取多少条。取多了会挤掉知识 —— 外部事实永远比自己的材料更容易
#: 找到，不设上限的话知识那一段会系统性为空。
EVIDENCE_LIMIT = 8

#: 检索默认取多少条候选。多于预算时由后面截断，这里只负责「有得挑」。
KNOWLEDGE_LIMIT = 12

#: ``topic_events.role`` 的装填顺序。数字小的先占预算。
#:
#: 为什么不按 ``weight`` 一把排：``weight`` 是深入阶段给的相对重要度，而
#: **反方证据（``CONTRADICTING``）通常只有 0~1 条、权重还可能被压得很低** ——
#: 按权重排，它就会稳定地被支撑证据挤掉，正文于是写成一面临证，而这是
#: 「记录反方观点」这件事在数据层的全部意义。它排在主证据之后、支撑证据之前：
#: 不能挤掉主证据，但也不该排在 8 条之外。
_EVIDENCE_ROLE_RANK = {"PRIMARY": 0, "CONTRADICTING": 1, "SUPPORTING": 2, "BACKGROUND": 3}


@dataclass(frozen=True, slots=True)
class PillarLine:
    name: str
    description: str | None
    weight: float
    text: str


@dataclass(frozen=True, slots=True)
class EvidenceLine:
    title: str
    summary: str | None
    url: str | None
    source_kind: str
    published_at: datetime | None
    text: str
    #: 这条证据对应的 ``external_events.id``。为 ``None`` 表示「按时间取的背景，
    #: 不对应具体事件」。有了它，调用方才能把「已经作为编号证据进 prompt 的事件」
    #: 从背景段里排除 —— 否则同一条事件会以两种身份出现两遍，而正文里只有
    #: 编号那一份是能回溯的。
    event_id: UUID | None = None
    #: ``topic_events.role``。背景段没有关系语义，为 ``None``。
    role: str | None = None


@dataclass(frozen=True, slots=True)
class WritingContext:
    """一次写作要的全部输入。``dropped`` 是「被预算砍掉多少」，必须能看见。"""

    profile_text: str
    pillars: tuple[PillarLine, ...]
    knowledge: tuple[SearchHit, ...]
    evidence: tuple[EvidenceLine, ...]
    budget: int
    used_tokens: int
    dropped: dict[str, int]
    #: 「你是谁」——叙述者人设段（第一人称 persona + 视角/称呼）。来自画像反推的
    #: ``ip_profiles.voice``。正文 prompt 只认这一段作为人设，不把招商式档案
    #: （headline / positioning 等）塞回去。
    persona_text: str = ""
    #: 风格段（习惯 / 硬约束 / 范文）。空串表示「还没学到档案」，
    #: 不是「这个作者没有风格」——后者在系统里根本不可观测。
    style: str = ""
    #: 当前生效战略渲染成的写作纪律。空串表示没有战略，不是「不需要战略」。
    strategy_text: str = ""
    #: 最近文章的负样例。只用于「不要复用这些进入方式和收尾」。
    diversity_text: str = ""
    recent_works: tuple[diversity.RecentWork, ...] = ()
    #: 声音档案的形态指标（段落长度 / 小标题密度）。给 ``prompts.formats`` 决定
    #: 体裁模板里的形态条款是否让位给作者实测习惯；没有档案时为 ``None``。
    voice_shape: VoiceShape | None = None

    @property
    def is_empty(self) -> bool:
        """有没有任何材料。空上下文不该被当成「写作成功」。"""
        return not (
            self.profile_text
            or self.persona_text
            or self.pillars
            or self.knowledge
            or self.evidence
            or self.style
            or self.strategy_text
        )


async def build(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    query: str = "",
    purpose: str = "draft",
    budget_tokens: int = DEFAULT_BUDGET,
    kinds: list[str] | None = None,
    content_type: str = "GENERAL",
    topic_id: UUID | None = None,
    exclude_event_ids: Collection[UUID] = (),
) -> WritingContext:
    """按预算组装上下文。

    ``query`` 用于知识检索；为空时知识段为空（不猜「最近的材料」，那会把
    一份三天前上传的文档塞进一篇完全无关的稿子）。``purpose`` 目前只用于日志：
    不同用途的配额差异还没有依据，先收参数，等有真实的超预算案例再分化 ——
    凭空发明一套按用途的配额表，只会让它变成一个没人敢改的魔数集合。

    ``topic_id`` 决定**证据段装谁的证据**，这是这个函数里唯一按「在为哪个选题写」
    分支的地方：

    - 给了：装 ``topic_events`` 里这道选题的关系，按角色强弱排序（见
      ``_EVIDENCE_ROLE_RANK``）。深入阶段为它采证据花的钱，从这里才真的进 prompt。
    - 没给：退回「按发现时间取最近 8 条外部事件」。这条路径与当前在写什么无关，
      它只能当背景 —— ``prompts/render.background`` 因此明说不许标编号。

    ``exclude_event_ids`` 是调用方已经作为**编号证据**装进 prompt 的事件。
    背景段排除它们，否则同一条事件会以「可引用的 [3]」和「背景材料」两种身份
    出现两遍，而模型分不清哪份能回溯。
    """
    budget = max(0, budget_tokens)
    remaining = budget
    dropped: dict[str, int] = {}

    profile_text, persona_text, used = await _profile_section(session, workspace_id, remaining)
    remaining -= used
    dropped["profile"] = 0  # profile 只截断不丢弃，见 _profile_section

    voice_shape = None
    try:
        voice_shape = await voice_service.voice_shape(
            session, workspace_id=workspace_id, content_type=content_type
        )
    except Exception as exc:  # noqa: BLE001 —— 形态取不到就按体裁模板原样写
        log.warning(
            "context.voice_shape_unavailable",
            workspace_id=str(workspace_id),
            error=str(exc)[:200],
        )

    strategy_text = await _strategy_section(workspace_id, cap=min(STRATEGY_TOKENS, remaining))
    remaining -= estimate_tokens(strategy_text) if strategy_text else 0
    dropped["strategy"] = 0

    style_text, used = await _style_section(
        session,
        workspace_id=workspace_id,
        content_type=content_type,
        cap=min(STYLE_TOKENS, remaining),
    )
    remaining -= used
    dropped["style"] = 0

    diversity_text = ""
    recent_works: tuple[diversity.RecentWork, ...] = ()
    if purpose == "draft":
        diversity_text, recent_works, used = await _diversity_section(
            session,
            workspace_id,
            cap=min(DIVERSITY_TOKENS, remaining),
            topic_id=topic_id,
        )
        remaining -= used
    dropped["diversity"] = 0

    pillars, used, pillar_dropped = await _pillar_section(
        session, workspace_id, min(PILLAR_TOKENS, remaining)
    )
    remaining -= used
    dropped["pillars"] = pillar_dropped

    knowledge: tuple[SearchHit, ...] = ()
    if query.strip():
        knowledge, used, knowledge_dropped = await _knowledge_section(
            session,
            workspace_id=workspace_id,
            query=query,
            cap=min(KNOWLEDGE_TOKENS, remaining),
            kinds=kinds,
        )
        remaining -= used
        dropped["knowledge"] = knowledge_dropped

    evidence_cap = min(EVIDENCE_TOKENS, remaining)
    evidence: list[EvidenceLine] = []
    evidence_dropped = 0
    if topic_id is not None:
        scoped = await _topic_evidence_section(
            session,
            workspace_id=workspace_id,
            topic_id=topic_id,
            cap=evidence_cap,
            exclude_event_ids=frozenset(exclude_event_ids),
        )
        if scoped is not None:
            evidence, evidence_used, evidence_dropped = scoped
            remaining -= evidence_used
        else:
            # 这道选题一条关系都没有（规则版 recommend 建的、或还没深入）：
            # 退回通用背景，而不是让证据段空着。空着会让「今天发生了什么」这类
            # 需要一点时代背景的写法凭空补设定 —— 而这正是改造前那条路径的作用。
            # 记一笔是因为它意味着这篇稿子的背景**和选题无关**，事后要能看见。
            log.info(
                "context.topic_evidence_absent",
                workspace_id=str(workspace_id),
                topic_id=str(topic_id),
            )
            evidence, evidence_used, evidence_dropped = await _evidence_section(
                session, workspace_id, evidence_cap
            )
            remaining -= evidence_used
    else:
        evidence, evidence_used, evidence_dropped = await _evidence_section(
            session, workspace_id, evidence_cap
        )
        remaining -= evidence_used
    dropped["evidence"] = evidence_dropped

    context = WritingContext(
        profile_text=profile_text,
        persona_text=persona_text,
        pillars=tuple(pillars),
        knowledge=knowledge,
        evidence=tuple(evidence),
        budget=budget,
        used_tokens=budget - remaining,
        dropped=dropped,
        style=style_text,
        strategy_text=strategy_text,
        diversity_text=diversity_text,
        recent_works=recent_works,
        voice_shape=voice_shape,
    )
    log.info(
        "context.built",
        workspace_id=str(workspace_id),
        purpose=purpose,
        budget=budget,
        used=context.used_tokens,
        pillars=len(context.pillars),
        knowledge=len(context.knowledge),
        evidence=len(context.evidence),
        style=bool(style_text),
        dropped=dropped,
    )
    return context


async def _profile_section(
    session: AsyncSession, workspace_id: UUID, cap: int
) -> tuple[str, str, int]:
    """身份描述 + 叙述者人设段。超预算时按行截断档案，不整段丢弃。

    理由：一份写了一半的身份描述仍能告诉模型「这个人在做定价咨询」，
    而完全拿掉它会让后面所有材料失去归属。

    人设段（「你是谁」）优先于档案行占预算：正文 prompt 现在不注入档案，
    只靠这段告诉模型以谁的身份、用什么人称说话；它被截掉等于人设消失。
    """
    if cap <= 0:
        return "", "", 0
    profile = await session.scalar(select(IpProfile).where(IpProfile.workspace_id == workspace_id))
    if profile is None:
        return "", "", 0

    persona_text = _persona_block(profile)
    persona_cost = estimate_tokens(persona_text) if persona_text else 0
    if persona_cost > cap:
        persona_text, persona_cost = "", 0

    lines = _profile_lines(profile)
    kept: list[str] = []
    used = persona_cost
    for line in lines:
        cost = estimate_tokens(line)
        if used + cost > cap:
            break
        kept.append(line)
        used += cost
    return "\n".join(kept), persona_text, used


def _persona_block(profile: IpProfile) -> str:
    """从画像的 ``voice`` 里取第一人称人设与叙述视角。

    画像反推（``ip.profile``）会在 ``voice`` 里写 ``persona``（第一人称的「我是谁」）
    与 ``pov``（视角与称呼）。没有这两项的老画像退回一条最小视角规则 ——
    不能空着：正文 prompt 里一旦没有「你是谁」，模型会默认用第三人称通稿体。
    """
    voice = profile.voice if isinstance(profile.voice, dict) else {}
    persona = str(voice.get("persona") or "").strip()
    pov = str(voice.get("pov") or "").strip()
    name = (profile.display_name or "").strip() or "这个账号的作者"
    if not persona and not pov:
        return (
            "【你是谁】\n"
            f"你就是「{name}」本人，不是报道这件事的记者：用第一人称「我」对读者说话，"
            "把读者叫作「你」或「咱们」。\n"
            "不要用「本文」「笔者」「读者」这类书面第三人称，也不要借别人之口"
            "转述自己的观点。"
        )
    lines = ["【你是谁】", f"你是「{name}」。"]
    if persona:
        lines.append(persona)
    if pov:
        lines.append("视角：" + pov if not pov.startswith("视角") else pov)
    else:
        lines.append("视角：用第一人称「我」对读者说话，称呼读者「你」；不要第三人称转述自己。")
    return "\n".join(lines)


def _profile_lines(profile: IpProfile) -> list[str]:
    """只写有内容的行。空字段输出「定位：」比不输出更糟 —— 它会让模型以为
    这个字段存在但为空，从而在正文里回避它。"""
    pairs = [
        ("称呼", profile.display_name),
        ("一句话身份", profile.headline),
        ("领域", profile.domain),
        ("定位", profile.positioning),
        ("差异化", profile.differentiation),
        ("目标读者", profile.target_audience),
        ("读者痛点", profile.audience_pain),
        ("商业目标", profile.business_goal),
        ("简介", profile.bio),
    ]
    lines = [f"{label}：{value.strip()}" for label, value in pairs if value and value.strip()]
    return lines


async def _strategy_section(workspace_id: UUID, *, cap: int) -> str:
    """取当前生效战略。读不到就返回空串：战略缺失不该拦住一篇文章。"""
    if cap <= 0:
        return ""
    try:
        text = await load_strategy_text(workspace_id)
    except Exception as exc:  # noqa: BLE001 —— 与风格段同样的取舍
        log.warning(
            "context.strategy_unavailable", workspace_id=str(workspace_id), error=str(exc)[:200]
        )
        return ""
    trimmed, was_truncated = truncate(text, cap)
    if not was_truncated:
        return text
    return trimmed + "\n（战略过长，已截断）"


async def _diversity_section(
    session: AsyncSession,
    workspace_id: UUID,
    *,
    cap: int,
    topic_id: UUID | None = None,
) -> tuple[str, tuple[diversity.RecentWork, ...], int]:
    """最近文章的标题去重块。读不到就当没有，不阻断写作。

    同题旧稿排除在外：重跑同一道选题时若把上一版当「最近文章」，模型会一边
    抄它的数字与收尾、一边被要求「不许复用」，结果是同义绕写；犯的毛病还会
    被带到下一版。这里只认**别的选题**的稿子。
    """
    if cap <= 0:
        return "", (), 0
    try:
        stmt = (
            select(Content.title, ContentVersion.body)
            .join(ContentVersion, ContentVersion.content_id == Content.id)
            .where(
                Content.workspace_id == workspace_id,
                Content.deleted_at.is_(None),
                Content.asset_type.in_(("ARTICLE", "POST", "NOTE")),
                ContentVersion.version_number == Content.current_version_number,
            )
        )
        if topic_id is not None:
            stmt = stmt.where(or_(Content.topic_id.is_(None), Content.topic_id != topic_id))
        rows = await session.execute(stmt.order_by(Content.created_at.desc()).limit(5))
        works: list[diversity.RecentWork] = []
        for title, body in rows.all():
            text = str(body or "").strip()
            if len(text) < 200:
                continue
            paragraphs = [part.strip() for part in re.split(r"\n+", text) if part.strip()]
            if not paragraphs:
                continue
            substantive = [
                part
                for part in paragraphs
                if len("".join(part.split())) >= 20
                and not part.lstrip().startswith(("#", "**", "〈"))
            ]
            opening = substantive[0] if substantive else paragraphs[0]
            closing = substantive[-1] if substantive else paragraphs[-1]
            middle = (
                substantive[len(substantive) // 2]
                if substantive
                else paragraphs[len(paragraphs) // 2]
            )
            works.append(
                diversity.RecentWork(
                    title=str(title or "未命名"),
                    opening=opening[:160],
                    middle=middle[:160],
                    closing=closing[:160],
                    shape=shape_tools.signature(text),
                )
            )
        text_block = diversity.render_recent_works_block(works)
    except Exception as exc:  # noqa: BLE001 —— 负样例取不到不该拦住写作
        log.warning(
            "context.diversity_unavailable", workspace_id=str(workspace_id), error=str(exc)[:200]
        )
        return "", (), 0
    if not text_block:
        return "", (), 0
    cost = estimate_tokens(text_block)
    if cost > cap:
        return "", (), 0
    return text_block, tuple(works), cost


async def _style_section(
    session: AsyncSession, *, workspace_id: UUID, content_type: str, cap: int
) -> tuple[str, int]:
    """风格段。没有档案时返回空串，不抛异常。

    为什么容忍「没有」：新工作区第一次写作时档案必然不存在，而一段不存在的
    风格不该拦住一篇文章。真正的问题会在 ``/voice/preview`` 里被看见，不是在
    写作失败里被看见。
    """
    if cap <= 0:
        return "", 0
    try:
        text = await voice_service.style_pack(
            session,
            workspace_id=workspace_id,
            content_type=content_type,
            budget=cap,
        )
    except Exception as exc:  # noqa: BLE001 —— 风格取不到不该让正文生不出来
        log.warning(
            "context.style_unavailable", workspace_id=str(workspace_id), error=str(exc)[:200]
        )
        return "", 0
    if not text:
        return "", 0
    return text, estimate_tokens(text)


async def _pillar_section(
    session: AsyncSession, workspace_id: UUID, cap: int
) -> tuple[list[PillarLine], int, int]:
    """按权重降序装，装不下就丢剩下的。"""
    if cap <= 0:
        return [], 0, 0
    profile_id = await session.scalar(
        select(IpProfile.id).where(IpProfile.workspace_id == workspace_id)
    )
    if profile_id is None:
        return [], 0, 0

    rows = (
        await session.execute(
            select(IpContentPillar)
            .where(
                IpContentPillar.profile_id == profile_id,
                IpContentPillar.status == "ACTIVE",
            )
            # weight 相同按 id：同分顺序必须由输入决定，不能由 PG 的返回顺序决定。
            .order_by(IpContentPillar.weight.desc(), IpContentPillar.id)
        )
    ).scalars()

    kept: list[PillarLine] = []
    used = 0
    dropped = 0
    for row in rows:
        line = PillarLine(
            name=row.name,
            description=row.description,
            weight=float(row.weight),
            text=f"- {row.name}" + (f"：{row.description.strip()}" if row.description else ""),
        )
        cost = estimate_tokens(line.text)
        if used + cost > cap:
            dropped += 1
            continue
        kept.append(line)
        used += cost
    return kept, used, dropped


async def _knowledge_section(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    query: str,
    cap: int,
    kinds: list[str] | None,
) -> tuple[tuple[SearchHit, ...], int, int]:
    """按检索分数降序装。分数最高的一条装不下时，**整段为空**而不是跳过它装第二条。

    跳过会造成「预算越小、选中的材料越不相关」，比空着更糟 —— 而空着是调用方
    能检测到的（``len(knowledge) == 0``），不相关是检测不到的。
    """
    if cap <= 0:
        return (), 0, 0
    # 工作区还没有任何知识条目时先短路：``retrieval.search`` 会先发一次 query
    # embedding，而空库永远命中 0 条 —— 纯开销，还占住写稿首字节延迟。
    has_items = await session.scalar(
        select(KnowledgeItem.id).where(KnowledgeItem.workspace_id == workspace_id).limit(1)
    )
    if has_items is None:
        return (), 0, 0
    hits = await retrieval.search(
        session,
        workspace_id=workspace_id,
        query=query,
        k=KNOWLEDGE_LIMIT,
        kinds=kinds,
    )
    if not hits:
        return (), 0, 0

    kept: list[SearchHit] = []
    used = 0
    for index, hit in enumerate(hits):
        cost = estimate_tokens(hit.content)
        if used + cost > cap:
            # 第一条就装不下：直接返回空，不试后面的。
            return ((), 0, len(hits)) if index == 0 else (tuple(kept), used, len(hits) - index)
        kept.append(hit)
        used += cost
    if kept:
        # INJECTED 与 RETRIEVED 的分界就在这里：进了 ``kept`` 才是真进了 prompt。
        # 被 token 预算截掉的那些只算被搜到，不算被用上 —— 否则「预算越小、
        # 调用率越高」，指标会和改善方向反着走。
        await usage.record_detached(
            workspace_id=workspace_id,
            item_ids=[hit.item_id for hit in kept],
            stage="INJECTED",
        )
    return tuple(kept), used, 0


def _evidence_meta(source_platform: str | None, published_at: datetime | None) -> str:
    """证据行前缀：给得出平台与发布日期就写出来，让模型引用数字时带上口径。

    平台名原样保留（可能是 ``weibo`` 也可能是中文名）；日期只取到天。
    两者都没有时返回空串，证据行格式退回原来的「- 标题：摘要」。
    """
    parts: list[str] = []
    platform = (source_platform or "").strip()
    if platform:
        parts.append(platform)
    if published_at is not None:
        parts.append(published_at.strftime("%Y-%m-%d"))
    return f"〔{' · '.join(parts)}〕" if parts else ""


async def _topic_evidence_section(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    topic_id: UUID,
    cap: int,
    exclude_event_ids: Collection[UUID],
) -> tuple[list[EvidenceLine], int, int] | None:
    """这道选题自己的证据，按关系强度排序。

    与 ``_evidence_section`` 的区别不是「更准」，是**属于谁**：那个按
    ``discovered_at`` 取最近 8 条外部事件，与当前在写哪个选题无关。深入阶段
    为这道选题采证据、把每条挂进 ``topic_events``、还核验过 ``quote`` 是摘要的
    子串 —— 然后成稿时喂给模型的却是另一批事件。这个函数接的就是那条断链。

    只读 ``topic_events``，不猜「语义相关的最近事件」：选题没有关系就先承认
    没有（返回 ``None``，由调用方决定要不要退回通用背景）。

    返回 ``None`` 表示「这道选题没有任何关系行」。空列表表示「有关系，但都
    已经作为编号证据进过 prompt 了」—— 两者对调用方意义相反，不能合并成一个
    空列表。
    """
    if cap <= 0:
        return [], 0, 0

    rank = case(
        *((TopicEvent.role == role, order) for role, order in _EVIDENCE_ROLE_RANK.items()),
        else_=len(_EVIDENCE_ROLE_RANK),
    )
    # 排除项要算进 limit：不然「前 8 条全已在编号证据里」会把后面的挤没，
    # 表现是背景段空着，而其实还有没进 prompt 的证据。
    scan = min(EVIDENCE_LIMIT + len(exclude_event_ids), 40)
    rows = (
        await session.execute(
            select(
                TopicEvent.event_id,
                TopicEvent.role,
                ExternalEvent.title,
                ExternalEvent.summary,
                ExternalEvent.url,
                ExternalEvent.source_published_at,
                ExternalEvent.source_kind,
                ExternalEvent.source_platform,
            )
            .join(ExternalEvent, ExternalEvent.id == TopicEvent.event_id)
            .where(
                TopicEvent.topic_id == topic_id,
                ExternalEvent.workspace_id == workspace_id,
                # 与 ``_evidence_section`` 同一条规则：自有资产引文是「背景材料」，
                # 不是外部事实。混进来会让 writer 把用户自己的旧句子当外部证据。
                ExternalEvent.source_type != SourceType.ASSET,
            )
            .order_by(rank, TopicEvent.weight.desc(), TopicEvent.created_at, TopicEvent.event_id)
            .limit(scan)
        )
    ).all()
    if not rows:
        return None

    excluded = set(exclude_event_ids)
    kept: list[EvidenceLine] = []
    used = 0
    dropped = 0
    for event_id, role, title, summary, url, published_at, source_kind, source_platform in rows:
        if event_id in excluded:
            continue
        body = (summary or "").strip()
        # 反方证据必须自己说出来。它和支撑证据混在一个不带标签的列表里，
        # 模型会把两条矛盾的材料都写成「资料显示」。
        label = "（反方证据）" if role == "CONTRADICTING" else ""
        text = f"- {label}{_evidence_meta(source_platform, published_at)}{title}" + (
            f"：{body}" if body else ""
        )
        if url:
            text += f"（{url}）"
        cost = estimate_tokens(text)
        if used + cost > cap:
            dropped += 1
            continue
        kept.append(
            EvidenceLine(
                title=str(title),
                summary=summary,
                url=url,
                source_kind=str(source_kind),
                published_at=published_at,
                text=text,
                event_id=event_id,
                role=str(role),
            )
        )
        used += cost
    return kept, used, dropped


async def _evidence_section(
    session: AsyncSession, workspace_id: UUID, cap: int
) -> tuple[list[EvidenceLine], int, int]:
    """外部事实，按发现时间降序。没有分数可用 —— 这里没做过相关性排序。

    只在「不知道在为哪个选题写」时使用（``build`` 没收到 ``topic_id``）。
    """
    if cap <= 0:
        return [], 0, 0
    rows = (
        await session.execute(
            select(ExternalEvent)
            .where(
                ExternalEvent.workspace_id == workspace_id,
                # 自有资产引文是「背景材料」，不是外部事实。混进来会让
                # writer 把用户自己的旧句子当外部证据引用一遍。
                ExternalEvent.source_type != SourceType.ASSET,
            )
            .order_by(ExternalEvent.discovered_at.desc(), ExternalEvent.id)
            .limit(EVIDENCE_LIMIT)
        )
    ).scalars()

    kept: list[EvidenceLine] = []
    used = 0
    dropped = 0
    for row in rows:
        text = (
            f"- {_evidence_meta(row.source_platform, row.source_published_at)}{row.title}"
            + (f"：{row.summary.strip()}" if row.summary else "")
        )
        if row.url:
            text += f"（{row.url}）"
        line = EvidenceLine(
            title=row.title,
            summary=row.summary,
            url=row.url,
            source_kind=row.source_kind,
            published_at=row.source_published_at,
            text=text,
        )
        cost = estimate_tokens(text)
        if used + cost > cap:
            dropped += 1
            continue
        kept.append(line)
        used += cost
    return kept, used, dropped


__all__ = [
    "DEFAULT_BUDGET",
    "EVIDENCE_TOKENS",
    "KNOWLEDGE_TOKENS",
    "PILLAR_TOKENS",
    "PROFILE_TOKENS",
    "STRATEGY_TOKENS",
    "STYLE_TOKENS",
    "EvidenceLine",
    "PillarLine",
    "WritingContext",
    "build",
]
