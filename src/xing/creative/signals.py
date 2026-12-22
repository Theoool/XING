"""信号挖掘：一堆原子 → 若干条带出处的创作线索。

## 这一步在整条链上的位置

原子提取把每篇文章压成 3–12 条判断；信号挖掘**不再读原文**，只在原子之间找
关系。创意生成（W4）再只在信号之间做组合。所以这里决定了「能看见什么」：
原子抽漏的信号必漏，原子之间的关系看不见，后面出题就只能复述标题。

## 三类以上，但只有一类值得先做

``THEME``（反复出现的主题）、``POSITION``（反复表达的立场）、``TENSION``
（两处说法互相矛盾）、``GAP``（提过但没展开）、``EVOLUTION``（立场随时间变化）、
``AUDIENCE_PAIN``、``QUESTION``。

H1 第一轮（``docs/H1_VALIDATION.md``）的结论：**只用 THEME 出题会退化成标题复述**。
17 条信号里，真正能出成好题的是 2 条 TENSION 和 1 条 GAP —— 它们都来自原文的
自相矛盾与留白。所以提示词里明确要求 THEME 必须落到「哪两篇在同一主题上说了
不同的话」，且 TENSION / GAP 优先。

## 唯一不可协商的门槛：引文必须是一条已存在的原子引文

模型最擅长的两件事是「总结得像那么回事」和「把没说过的话说得像引用」。
所以这里不相信模型的自觉，只相信一条机检：

    quote 去空白后，必须与本次范围内某条原子的 evidence_quote 完全一致

不是「子串」，是**完全一致**：原子引文在提取时已经对正文做过子串机检
（``knowledge/extractor.py``），这里只要锚到某条原子上，信任链就是传递的
（信号 → 原子 → 正文，每一步都能点回去）。允许子串会让信号指向一段没被
抽成原子的文字，界面上就没有落点了。

引文对不上就整条丢弃并计数，**不做「尽力修正」**：修一次就会造出一句模型写的、
原文没有的话，而它此后会被当作引用。

## 为什么置信度不用模型打分

模型的「置信度」是自述，没有校准，也没有可复现性：同样的输入两次跑出两个数，
这个数就只是装饰。这里按**不同资产的出处数量**确定性计算 —— 两个出处比一个
出处更值得看，这是可验证的，也是唯一能被 H1 那种人工流程检验的部分。

## 幂等与失败

同一个会话重挖是整体替换（先删该会话全部信号再插），所以重跑不会叠加。
挖掘失败时把会话退回 ``DRAFT``（只在状态仍是 ``MINING`` 时），否则界面会永远
停在「正在挖」—— 一个没有进度的进度条比报错更让人困惑。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal
from difflib import SequenceMatcher
from typing import Any
from uuid import UUID

import structlog
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select, update

from xing.core.errors import NonRetryableError
from xing.creative.handoff import Handoff, render_topic
from xing.db.worker import WorkerSession
from xing.models.content import Content
from xing.models.creative import (
    MIN_SOURCES,
    SIGNAL_TYPES,
    CreativeSession,
    CreativeSignal,
    SessionStatus,
)
from xing.models.event import ExternalEvent
from xing.models.knowledge import KnowledgeItem
from xing.models.topic import OpinionStance, TopicStance

log = structlog.get_logger(__name__)

TASK_TYPE = "mine_signals"
AGENT_NAME = "signal_miner"

MAX_COST = Decimal("1.0")

#: 一次送进模型的原子条数与字符上限。60 篇 × 8 条原子已经接近 300 条，
#: 再多就该先做聚类而不是硬塞 —— 上下文塞满之后，模型的输出质量下降得比
#: 漏掉几条原子更糟。
MAX_ATOMS_IN_INPUT = 300
MAX_INPUT_CHARS = 24_000

#: 一次会话最多保留多少条信号。PRD 的验收是「≥8 条有效信号」，上限只是防止
#: 模型把同一件事拆成十条说。
MAX_SIGNALS = 20

#: 引文与陈述的长度下限。与原子提取同一口径：6 个汉字是「能独立成意」的下限。
MIN_QUOTE_CHARS = 6
MIN_CLAIM_CHARS = 6
MAX_CLAIM_CHARS = 160

#: 同类型 + 文本相似度 ≥0.9 视为同一条信号，合并出处而不是各存一份。
#: 用字符级相似度而不是向量：信号是短句，SequenceMatcher 在这个长度上足够，
#: 且不需要为了去重再调一次 embedding（一次调用几毛钱，但会让重挖不可复现）。
MERGE_SIMILARITY = 0.9

#: 出处数量 → 置信度。一个出处的线索只是「值得看一眼」，三个以上才算「反复」。
CONFIDENCE_BASE = 0.55
CONFIDENCE_PER_SOURCE = 0.1
CONFIDENCE_CAP = 0.9


class SignalDraft(BaseModel):
    """模型输出的一条候选信号。``quotes`` 是待验证的候选，不是已接受的事实。"""

    #: 用 str 而不是 Literal：模型偶尔会造一个不存在的类型，整批解析失败
    #: 会让一次挖掘白跑。非法值在 ``verify_signals`` 里丢弃并计数。
    signal_type: str = Field(min_length=1, max_length=40)
    claim: str = Field(min_length=1, max_length=MAX_CLAIM_CHARS * 2)
    quotes: list[str] = Field(default_factory=list)


class SignalBatch(BaseModel):
    signals: list[SignalDraft] = Field(default_factory=list)


@dataclass(frozen=True)
class AtomRef:
    """一条原子的最小投影。信号只需要知道「哪篇、哪一版、哪句话」。"""

    asset_id: UUID
    asset_version: int
    quote: str
    statement: str
    kind: str
    title: str | None = None
    url: str | None = None
    source_type: str = "CONTENT"


@dataclass
class VerifiedSignal:
    signal_type: str
    claim: str
    evidences: list[dict[str, Any]] = field(default_factory=list)

    @property
    def sources(self) -> set[str]:
        return {str(item["asset_id"]) for item in self.evidences}

    def confidence(self) -> Decimal:
        value = min(
            CONFIDENCE_CAP,
            CONFIDENCE_BASE + CONFIDENCE_PER_SOURCE * len(self.sources),
        )
        return Decimal(str(round(value, 3)))


def _squash(text: str) -> str:
    return re.sub(r"\s+", "", text)


def _similar(a: str, b: str) -> float:
    return SequenceMatcher(None, _squash(a), _squash(b)).ratio()


def verify_signals(
    atoms: list[AtomRef], drafts: list[SignalDraft]
) -> tuple[list[VerifiedSignal], dict[str, int]]:
    """机检 + 门槛 + 合并 + 截断。

    ``stats`` 里的每个计数都对应一种「模型给了但不能用」，分开记是因为它们
    指向不同的修法：``quote_miss`` 要改提示词或换模型，``too_few_sources``
    要给它更多文章，``merged`` 说明它在重复自己。
    """
    index: dict[str, list[AtomRef]] = {}
    for atom in atoms:
        index.setdefault(_squash(atom.quote), []).append(atom)

    stats = {
        "type_invalid": 0,
        "claim_invalid": 0,
        "quote_miss": 0,
        "too_few_sources": 0,
        "merged": 0,
        "over_cap": 0,
    }
    kept: list[VerifiedSignal] = []

    for draft in drafts:
        signal_type = draft.signal_type.strip().upper()
        if signal_type not in SIGNAL_TYPES:
            stats["type_invalid"] += 1
            continue

        claim = " ".join(draft.claim.split())
        if not (MIN_CLAIM_CHARS <= len(claim) <= MAX_CLAIM_CHARS):
            stats["claim_invalid"] += 1
            continue

        evidences: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()
        missed = False
        for raw_quote in draft.quotes:
            quote = _squash(raw_quote)
            matches = index.get(quote) if len(quote) >= MIN_QUOTE_CHARS else None
            if not matches:
                missed = True
                continue
            for atom in matches:
                key = (str(atom.asset_id), atom.quote)
                if key in seen:
                    continue
                seen.add(key)
                evidences.append(
                    {
                        "asset_id": str(atom.asset_id),
                        "asset_version": atom.asset_version,
                        "quote": atom.quote,
                        "title": atom.title,
                        "url": atom.url,
                        "source_type": atom.source_type,
                    }
                )

        # 只要有一条引文对不上就整条丢弃：留着它意味着一条信号里混着
        # 真引文和模型编的句子，而这比全编更难发现。
        if missed or not evidences:
            stats["quote_miss"] += 1
            continue

        required = MIN_SOURCES[signal_type]
        if len({item["asset_id"] for item in evidences}) < required:
            stats["too_few_sources"] += 1
            continue

        candidate = VerifiedSignal(signal_type=signal_type, claim=claim, evidences=evidences)
        duplicate = next(
            (
                existing
                for existing in kept
                if existing.signal_type == signal_type
                and _similar(existing.claim, candidate.claim) >= MERGE_SIMILARITY
            ),
            None,
        )
        if duplicate is not None:
            have = {(item["asset_id"], item["quote"]) for item in duplicate.evidences}
            for item in candidate.evidences:
                if (item["asset_id"], item["quote"]) not in have:
                    duplicate.evidences.append(item)
            stats["merged"] += 1
            continue

        kept.append(candidate)

    over_cap = max(0, len(kept) - MAX_SIGNALS)
    stats["over_cap"] = over_cap
    return kept[:MAX_SIGNALS], stats


async def _load_session(
    session_id: UUID, workspace_id: UUID
) -> tuple[dict[str, Any], str, list[UUID], UUID | None]:
    async with WorkerSession() as session:
        row = (
            await session.execute(
                select(CreativeSession).where(
                    CreativeSession.id == session_id,
                    CreativeSession.workspace_id == workspace_id,
                )
            )
        ).scalar_one_or_none()

    if row is None:
        raise NonRetryableError("创作会话不存在", code="SESSION_NOT_FOUND")

    asset_ids = [UUID(item) for item in (row.resolved_asset_ids or [])]
    topic_id = row.topic_id
    if not asset_ids and topic_id is None:
        raise NonRetryableError("这次会话既没有资产，也没有关联选题", code="SESSION_NO_SOURCES")

    context = {
        "goal": row.goal,
        "audience": row.audience,
        "format": row.format,
        "constraints": row.constraints or {},
    }
    return context, row.status, asset_ids, topic_id


async def _load_atoms(
    workspace_id: UUID, asset_ids: list[UUID]
) -> tuple[list[AtomRef], dict[UUID, str], list[UUID]]:
    if not asset_ids:
        return [], {}, []
    """取出范围内所有原子，按文章分组。返回 (原子, 标题, 实际覆盖的资产)。

    只取有 ``evidence_quote`` 的原子：0024 之前写入的原子没有引文，锚不住
    原文，让它们参与只会让信号指向一个不存在的落点。
    """
    async with WorkerSession() as session:
        rows = (
            await session.execute(
                select(
                    KnowledgeItem.source_asset_id,
                    KnowledgeItem.source_version_number,
                    KnowledgeItem.kind,
                    KnowledgeItem.body,
                    KnowledgeItem.evidence_quote,
                    Content.title,
                )
                .join(Content, Content.id == KnowledgeItem.source_asset_id)
                .where(
                    KnowledgeItem.workspace_id == workspace_id,
                    KnowledgeItem.source_asset_id.in_(asset_ids),
                    KnowledgeItem.evidence_quote.is_not(None),
                    Content.deleted_at.is_(None),
                )
                .order_by(Content.updated_at.desc(), KnowledgeItem.created_at)
            )
        ).all()

    atoms: list[AtomRef] = []
    titles: dict[UUID, str] = {}
    covered: list[UUID] = []
    for row in rows:
        asset_id = row.source_asset_id
        if asset_id is None:
            continue
        titles[asset_id] = str(row.title or "")
        if asset_id not in covered:
            covered.append(asset_id)
        atoms.append(
            AtomRef(
                asset_id=asset_id,
                asset_version=int(row.source_version_number),
                quote=str(row.evidence_quote),
                statement=str(row.body),
                kind=str(row.kind),
            )
        )

    return atoms, titles, covered


async def _load_topic_evidence(
    workspace_id: UUID, topic_id: UUID
) -> tuple[list[AtomRef], dict[UUID, str], list[UUID]]:
    """把选题调研抽出的外部立场当作证据。

    ``asset_id`` 复用为“来源 UUID”：有内容资产时是 content id，没有资产时是
    external_event id。``source_type`` 负责区分两者，前端据此决定跳原文还是外链。
    """
    async with WorkerSession() as session:
        rows = (
            await session.execute(
                select(OpinionStance, ExternalEvent)
                .join(TopicStance, TopicStance.stance_id == OpinionStance.id)
                .join(ExternalEvent, ExternalEvent.id == OpinionStance.event_id)
                .where(
                    TopicStance.workspace_id == workspace_id,
                    TopicStance.topic_id == topic_id,
                    OpinionStance.workspace_id == workspace_id,
                    ExternalEvent.workspace_id == workspace_id,
                )
            )
        ).all()
    atoms: list[AtomRef] = []
    titles: dict[UUID, str] = {}
    covered: list[UUID] = []
    for stance, event in rows:
        source_id = event.id
        if source_id not in covered:
            covered.append(source_id)
        titles[source_id] = event.title or stance.label
        atoms.append(
            AtomRef(
                asset_id=source_id,
                asset_version=0,
                quote=stance.quote,
                statement=stance.claim,
                kind=stance.camp,
                title=event.title or stance.label,
                url=event.url,
                source_type="OPINION_STANCE",
            )
        )
    return atoms, titles, covered


def context_material(context: dict[str, Any]) -> str:
    """创作会话的头部：目标 / 受众 / 形态 / 约束。"""
    header = f"目标：{context['goal']}\n受众：{context['audience']}\n形态：{context['format']}\n"
    constraints = context.get("constraints") or {}
    if constraints:
        header += "约束：" + "; ".join(f"{k}={v}" for k, v in constraints.items()) + "\n"
    return header


def carry_material(carry: Handoff | None) -> str:
    """交接板材料：选题已定 + 战略正文。没有交接时返回空串。"""
    if carry is None:
        return ""
    text = ""
    topic_block = render_topic(carry)
    if topic_block:
        text += (
            "\n【这次是命题创作】下面这条选题已经定了，不要换题。"
            "你挖的信号必须是写这篇时用得上的矛盾、缺口或立场。\n" + topic_block + "\n"
        )
    if carry.strategy_text:
        text += "\n" + carry.strategy_text + "\n"
    return text


def render_atoms(atoms: list[AtomRef], titles: dict[UUID, str]) -> tuple[str, bool]:
    """按文章分组拼原子材料，超预算就停。返回 (材料, 是否截断)。

    截断按「文章」而不是按「字符」切：半篇文章的原子会拼出跨段的错误关系，
    而少一篇只是少一个视角。
    """
    lines: list[str] = []
    used = 0
    current: UUID | None = None
    truncated = False

    # 计数用 enumerate 而不是再维护一个 used_atoms：两个计数器迟早会有一个忘了加。
    for index, atom in enumerate(atoms):
        block_lines: list[str] = []
        if atom.asset_id != current:
            title = titles.get(atom.asset_id) or "未命名"
            block_lines.append(f"\n《{title}》（第 {atom.asset_version} 版）")
            current = atom.asset_id
        block_lines.append(f"- [{atom.kind}] {atom.statement}")
        block_lines.append(f"  原文：{atom.quote}")

        block = "\n".join(block_lines)
        if used + len(block) > MAX_INPUT_CHARS or index >= MAX_ATOMS_IN_INPUT:
            truncated = True
            break
        lines.append(block)
        used += len(block)

    return "\n".join(lines), truncated


def _build_prompt(
    context: dict[str, Any],
    atoms: list[AtomRef],
    titles: dict[UUID, str],
    *,
    carry: Handoff | None = None,
) -> tuple[str, bool]:
    """兼容旧调用方的整段材料；图 handler 用上面三个拆分函数各传一段。"""
    materials, truncated = render_atoms(atoms, titles)
    prompt = (
        context_material(context)
        + carry_material(carry)
        + "\n以下是材料：\n"
        + materials
    )
    return prompt, truncated


async def _store(
    *,
    workspace_id: UUID,
    session_id: UUID,
    signals: list[VerifiedSignal],
) -> None:
    """一个短事务：删旧信号 → 插新信号 → 会话推到 SIGNALS_READY。

    先删后插是幂等的唯一做法：信号没有稳定的业务主键（同一条主题两次挖出来
    的措辞不会逐字相同），只能按会话整体替换。
    """
    async with WorkerSession() as session:
        await session.execute(
            delete(CreativeSignal).where(
                CreativeSignal.session_id == session_id,
                CreativeSignal.workspace_id == workspace_id,
            )
        )
        session.add_all(
            [
                CreativeSignal(
                    workspace_id=workspace_id,
                    session_id=session_id,
                    signal_type=signal.signal_type,
                    text=signal.claim,
                    evidences=signal.evidences,
                    confidence=signal.confidence(),
                )
                for signal in signals
            ]
        )
        await session.execute(
            update(CreativeSession)
            .where(CreativeSession.id == session_id)
            .values(status=SessionStatus.SIGNALS_READY, updated_at=func.now())
        )
        await session.flush()


async def _reset_to_draft(session_id: UUID) -> None:
    """失败时退回 DRAFT。只在状态仍是 MINING 时生效 —— 写库成功之后失败的话，
    信号已经在了，把会话退回 DRAFT 会让「有信号但状态是草稿」自相矛盾。"""
    async with WorkerSession() as session:
        await session.execute(
            update(CreativeSession)
            .where(
                CreativeSession.id == session_id,
                CreativeSession.status == SessionStatus.MINING,
            )
            .values(status=SessionStatus.DRAFT, updated_at=func.now())
        )
        await session.flush()


async def _resume_mining(session_id: UUID) -> None:
    """自动重试时上一次的 except 已经把状态退回 DRAFT；任务还在就说明要续跑。"""
    async with WorkerSession() as session:
        await session.execute(
            update(CreativeSession)
            .where(CreativeSession.id == session_id)
            .values(status=SessionStatus.MINING, updated_at=func.now())
        )
        await session.flush()
