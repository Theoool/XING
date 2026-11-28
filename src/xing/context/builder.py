"""把一个工作区的材料压进一个 token 预算里。

写作链路的输入端不是「查什么给什么」，而是「有几样东西必须在场，剩下的按预算
取舍」。所以这里做的是**裁剪**，不是查询：

    profile    我是谁。永远在场 —— 少了它，模型会写出一篇没有作者的通用文章。
    pillars    我讲哪几条线。决定选题归属，按权重降序。
    knowledge  我自己的材料。按检索分数降序，这是唯一「可能一条都塞不进」的部分。
    evidence   外部事实。按发现时间降序。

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

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.knowledge.chunker import estimate_tokens
from xing.models.event import ExternalEvent
from xing.models.profile import IpContentPillar, IpProfile
from xing.retrieval import service as retrieval
from xing.schemas.knowledge import SearchHit

log = structlog.get_logger(__name__)

#: 各段的默认上限。数字来源：profile 是一屏身份描述（约 400 字），知识是
#: 2~4 块的切片，证据是 5~8 条标题+摘要。加起来约 4600 token，在主流模型的
#: 有效上下文里占比很小，但足够让模型「知道在为谁写、手里有什么」。
PROFILE_TOKENS = 800
PILLAR_TOKENS = 300
KNOWLEDGE_TOKENS = 2000
EVIDENCE_TOKENS = 1500

DEFAULT_BUDGET = PROFILE_TOKENS + PILLAR_TOKENS + KNOWLEDGE_TOKENS + EVIDENCE_TOKENS

#: 证据默认取多少条。取多了会挤掉知识 —— 外部事实永远比自己的材料更容易
#: 找到，不设上限的话知识那一段会系统性为空。
EVIDENCE_LIMIT = 8

#: 检索默认取多少条候选。多于预算时由后面截断，这里只负责「有得挑」。
KNOWLEDGE_LIMIT = 12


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

    @property
    def is_empty(self) -> bool:
        """有没有任何材料。空上下文不该被当成「写作成功」。"""
        return not (self.profile_text or self.pillars or self.knowledge or self.evidence)


async def build(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    query: str = "",
    purpose: str = "draft",
    budget_tokens: int = DEFAULT_BUDGET,
    kinds: list[str] | None = None,
) -> WritingContext:
    """按预算组装上下文。

    ``query`` 用于知识检索；为空时知识段为空（不猜「最近的材料」，那会把
    一份三天前上传的文档塞进一篇完全无关的稿子）。``purpose`` 目前只用于日志：
    不同用途的配额差异还没有依据，先收参数，等有真实的超预算案例再分化 ——
    凭空发明一套按用途的配额表，只会让它变成一个没人敢改的魔数集合。
    """
    budget = max(0, budget_tokens)
    remaining = budget
    dropped: dict[str, int] = {}

    profile_text, used = await _profile_section(session, workspace_id, remaining)
    remaining -= used
    dropped["profile"] = 0  # profile 只截断不丢弃，见 _profile_section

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

    evidence, used, evidence_dropped = await _evidence_section(
        session, workspace_id, min(EVIDENCE_TOKENS, remaining)
    )
    remaining -= used
    dropped["evidence"] = evidence_dropped

    context = WritingContext(
        profile_text=profile_text,
        pillars=tuple(pillars),
        knowledge=knowledge,
        evidence=tuple(evidence),
        budget=budget,
        used_tokens=budget - remaining,
        dropped=dropped,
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
        dropped=dropped,
    )
    return context


async def _profile_section(session: AsyncSession, workspace_id: UUID, cap: int) -> tuple[str, int]:
    """身份描述。超预算时按行截断，不整段丢弃。

    理由：一份写了一半的身份描述仍能告诉模型「这个人在做定价咨询」，
    而完全拿掉它会让后面所有材料失去归属。
    """
    if cap <= 0:
        return "", 0
    profile = await session.scalar(select(IpProfile).where(IpProfile.workspace_id == workspace_id))
    if profile is None:
        return "", 0

    lines = _profile_lines(profile)
    kept: list[str] = []
    used = 0
    for line in lines:
        cost = estimate_tokens(line)
        if used + cost > cap:
            break
        kept.append(line)
        used += cost
    return "\n".join(kept), used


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
    voice = _voice_line(profile.voice)
    if voice:
        lines.append(voice)
    return lines


def _voice_line(voice: dict[str, Any] | None) -> str | None:
    """把 voice 压成一行。空字典视为「没配置」，不输出。"""
    if not voice:
        return None
    parts = [
        f"{key}={'、'.join(map(str, value))}" if isinstance(value, list) else f"{key}={value}"
        for key, value in voice.items()
        if value
    ]
    return "语气：" + "；".join(parts) if parts else None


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
    return tuple(kept), used, 0


async def _evidence_section(
    session: AsyncSession, workspace_id: UUID, cap: int
) -> tuple[list[EvidenceLine], int, int]:
    """外部事实，按发现时间降序。没有分数可用 —— 这里没做过相关性排序。"""
    if cap <= 0:
        return [], 0, 0
    rows = (
        await session.execute(
            select(ExternalEvent)
            .where(ExternalEvent.workspace_id == workspace_id)
            .order_by(ExternalEvent.discovered_at.desc(), ExternalEvent.id)
            .limit(EVIDENCE_LIMIT)
        )
    ).scalars()

    kept: list[EvidenceLine] = []
    used = 0
    dropped = 0
    for row in rows:
        text = f"- {row.title}" + (f"：{row.summary.strip()}" if row.summary else "")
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
    "EvidenceLine",
    "PillarLine",
    "WritingContext",
    "build",
]
