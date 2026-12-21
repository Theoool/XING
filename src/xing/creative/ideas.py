"""创意下注：一批信号 → 5–10 个「只有他能写」的题。

## 这一步唯一要防的失败，是「把标题换个说法」

H1 第一轮（``docs/H1_VALIDATION.md``）用 10 篇旧文跑通了前两跳，结论很具体：
17 条信号里能出成好题的是 2 条 TENSION 和 1 条 GAP，THEME 出的题全部退化成
标题复述。所以这里的权重是 ``TENSION > GAP > EVOLUTION/POSITION > THEME``，
而且它不是写在提示词里就算数：

- **``basis`` 由引文反推**。创意声明它引用了哪几条信号，系统按这些信号的类型
  算权重。让模型自报来源，等于让它给自己的权重打分。
- **排序落库**（``rank``）。只在查询里排序的话，换一个接口就换一个顺序，
  「TENSION 优先」在界面上就不成立了。
- **THEME 单独成题有配额**。机器只能验到「这条创意站在哪条信号上」，验不到
  「两篇是不是真的说了不同的话」—— 后者是 H1b 的人工抽检。所以代码先把
  THEME-only 压到 20% 以内（至少留 1 条），人工再判它值不值。

## 四类机检，每类都对应一种「模型会犯的错」

1. **字段缺一不入库**（F2-12）。不是形式主义：``first_step`` 空的创意看起来
   完整，但写起来第一步就卡住，最后变成「记下来但没写」。
2. **引文必须等于某条信号的引文**（信任链）。创意 → 信号 → 原子 → 正文，
   每一跳都能点回去。允许子串会让创意指向一段没被抽成信号的文字，界面上没有落点。
3. **``why_you`` 必须引到原文一句**（F2-14）。「你有丰富经验」这种话谁都写得出来，
   它不构成「只有你能写」。
4. **同源即重复**（2.8）。两条创意引用同一批信号（Jaccard ≥ 0.8）就是一条，
   哪怕措辞完全不同 —— 模型很擅长把同一个想法写成两个标题。

## 分数：两个算的，两个估的

``fit`` = 来源数加权（``30 + 15×资产数 + 5×引文数``），因为「依据越多越站得住」
是可以用数据核对的。``novelty`` = 与旧作的向量距离，不让模型打分 —— 模型没有
时间感知，让它估新颖度必然虚高（H1 阶段的人工估计在文档里已标注为不可复用）。

比较的是 ``angle + differentiation``（「新在哪里」），不是 ``thesis``（「说的是什么」）：
后者本来就该和作者旧作相似，拿它算新颖度会把最好的 CONTRAST / REVIVE 判成最旧。

``risk`` / ``effort`` 由模型给，只用于排序参考，不参与任何门槛。四个分数都落库，
但「能不能入库」从不看它们。

## 幂等与失败

重新生成是整体替换（该会话的 PROPOSED 创意先删后插）。跨会话去重必须排除本会话，
否则第二次生成会把自己上一次的产物当成「已存在」全部丢掉 —— 这个错不会报错，
只会让创意板变空。

生成失败把会话退回**生成前的那一态**（``from_status``，随任务一起下发）：
从 ``IDEAS_READY`` 重生成失败时退回 ``SIGNALS_READY``，会让界面上原本好好的
一批创意突然消失。
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal
from difflib import SequenceMatcher
from typing import Any
from uuid import UUID

import structlog
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select, text, update

from xing.core.errors import NonRetryableError
from xing.creative.handoff import Handoff, render_topic
from xing.creative.handoff import load as load_handoff
from xing.db.worker import WorkerSession
from xing.llm import task_runtime as runtime
from xing.models.content import Content
from xing.models.creative import (
    IDEA_TYPES,
    MAX_IDEAS_PER_SESSION,
    SIGNAL_WEIGHT,
    CreativeIdea,
    CreativeSession,
    CreativeSignal,
    IdeaStatus,
    SessionStatus,
)
from xing.models.runtime import LlmPurpose
from xing.worker.context import TaskContext
from xing.worker.handlers import handler

log = structlog.get_logger(__name__)

TASK_TYPE = "generate_ideas"
AGENT_NAME = "idea_generator"

MAX_COST = Decimal("2.0")

#: 送进模型的信号条数上限。PRD 一轮最多保留 20 条信号，这里留同样的数：
#: 信号再多样，出题时也读不完 —— 多出来的部分只会稀释提示词的有效部分。
MAX_SIGNALS_IN_INPUT = 20
MAX_INPUT_CHARS = 16_000

#: 近 30 天被拒绝的创意作为负例（F2-21）。15 条 ≈ 1.5k 字符，在上限内；
#: 给太多会让模型开始「猜你讨厌什么」，反而缩到一个很窄的角度里。
MAX_REJECTED_EXAMPLES = 15

#: 会话内 + 跨会话（90 天）判定「同一个创意」的余弦阈值（F2-16）。
DEDUP_SIMILARITY = 0.85
#: 引用同一批信号即同一条（TODO 2.8）。Jaccard 而不是「有交集」：
#: 两条创意各引 5 条、只重合 1 条，那是两个角度，不是重复。
EVIDENCE_OVERLAP = 0.8

#: THEME 单独成题的占比上限。H1 的结论是不能让它当主力；机器能验的只有
#: 「这条创意站在 THEME 上」，验不到「两篇说了不同的话」，所以先限量再人工判。
THEME_ONLY_SHARE = 0.2

MAX_TITLE_CHARS = 80
MIN_QUOTE_CHARS = 6

#: 13 个内容字段的长度区间。下限不是凑数：``thesis`` 只有一句话时，
#: 它和 ``one_liner`` 就是同一个东西，写的时候没有可展开的东西。
FIELD_LIMITS: dict[str, tuple[int, int]] = {
    "title": (4, MAX_TITLE_CHARS),
    "one_liner": (8, 120),
    "thesis": (20, 400),
    "angle": (8, 200),
    "why_now": (8, 300),
    "why_you": (10, 400),
    "audience": (2, 120),
    "format": (2, 60),
    "differentiation": (8, 300),
    "risk": (6, 300),
    "first_step": (6, 300),
}

MIN_GAP_CHARS = 4
MAX_GAP_CHARS = 300

#: 模型偶尔会把「信号类型」当成「创意类型」填进来。直接丢弃会让一次出题
#: 只剩一两条；这里只做语义明确的近似映射，不认识的值仍然丢弃。
_IDEA_TYPE_ALIASES: dict[str, str] = {
    "THEME": "TOPIC",
    "TENSION": "CONTRAST",
    "GAP": "ANGLE",
    "POSITION": "ANGLE",
    "EVOLUTION": "REVIVE",
    "AUDIENCE_PAIN": "AUDIENCE",
    "QUESTION": "ANGLE",
}


class EvidenceDraft(BaseModel):
    """模型给出的一条待验证引用。``signal_id`` 是提示词里的标签（S1、S2…）。"""

    signal_id: str = ""
    quote: str = ""


class IdeaDraft(BaseModel):
    """一条候选创意。所有字段都有默认值，缺失在机检里逐条计数 —— 一个字段
    写坏不该让整批 10 条一起作废（与信号的取舍一致）。
    """

    idea_type: str = ""
    title: str = ""
    one_liner: str = ""
    thesis: str = ""
    angle: str = ""
    why_now: str = ""
    why_you: str = ""
    audience: str = ""
    format: str = ""
    evidence: list[EvidenceDraft] = Field(default_factory=list)
    asset_gap: str = ""
    differentiation: str = ""
    risk: str = ""
    first_step: str = ""
    #: 模型估计，0–100。越界会被夹到区间内，不丢弃整条。
    #: 遵守账号标题规则的候选标题。由模型给，_brief_from_idea 再用
    #: 战略里的硬规则过滤一次 —— 提示词说「不要超过 12 字」，模型不一定听。
    title_options: list[str] = Field(default_factory=list)
    risk_score: int = 50
    effort_score: int = 50


class IdeaBatch(BaseModel):
    ideas: list[IdeaDraft] = Field(default_factory=list)


#: 给 StubProvider 合成确定性响应用。与 ``IdeaBatch`` 漂移由契约用例发现。
IDEAS_SHAPE = {
    "ideas": [
        {
            "idea_type": "enum:" + "|".join(IDEA_TYPES),
            "title": "str",
            "one_liner": "str",
            "thesis": "str",
            "angle": "str",
            "why_now": "str",
            "why_you": "str",
            "audience": "str",
            "format": "str",
            "evidence": [{"signal_id": "str", "quote": "str"}],
            "asset_gap": "str",
            "differentiation": "str",
            "risk": "str",
            "first_step": "str",
            "title_options": "repeat:6:str",
            "risk_score": "int",
            "effort_score": "int",
        }
    ]
}

SYSTEM_PROMPT = """你在做「创意下注」：给一个创作者出下一篇值得写的题。
材料是他过去文章里抽出的信号，每条都带原文引用。你的任务不是总结他写过什么，
而是找出他还没写、但只有他能写的那个判断。

出题权重是硬规则：
1. 优先站在 TENSION（自相矛盾）和 GAP（提过没展开）上。这两类来自他自己的盲区，
   是唯一不会写成「标题换个说法」的来源。
2. THEME（反复关注的主题）只有在你能说清「哪两篇文章在同一主题上说了不同的话」
   时才允许用。说不清就不要用。把标题改写成一句判断，不算创意。
3. 一条创意可以同时站在多条信号上，但至少有一条要是 TENSION 或 GAP。

七种类型（idea_type），按结构选，不要按话题选：
- CONTRAST：用他 A 文的结论反驳他 B 文的建议（或同一篇的前后半段打架）
- COMBINE：把两篇里各自成立、合起来才成立的两句话拼成一个新判断
- ANGLE：换一个提问的角度重看旧结论（从制度看改成从激励看）
- REVIVE：旧观点遇到新变量（agent、新政策、新数据），旧结论需要重写
- AUDIENCE：把结论落到某类人的具体处境，说清他们真正卡在哪
- FORMAT：内容没问题但形态错了（长文改成对照表 / 清单 / 脚本）
- TOPIC：一个完整的新题，不依赖上面任何一种结构。最多占一半。

每条创意必须给全这些字段，少一个或明显敷衍会被系统丢弃：
- title：一句可以被反驳的判断，不是「关于 X 的思考」，不超过 40 字
- one_liner：一句话说清要写什么
- thesis：核心命题，说清为什么这个判断成立
- angle：从哪儿切，与常见写法差在哪
- why_now：为什么是现在，不要写「随着 AI 发展」这种永远成立的话
- why_you：必须逐字引用他原文里的一句（放在「」里），再说这句话意味着什么。
  写「你有丰富经验」「你一直关注这个领域」会被丢弃。
- audience：写给谁看
- format：做成什么形态（可以比会话设定更具体）
- differentiation：别人会怎么写，你为什么不一样
- risk：这篇写砸的最大风险是什么
- first_step：明天就能做的第一步，要具体到动作（找谁要什么、统计什么）
- asset_gap：材料里缺什么才能写扎实；不缺就留空字符串

evidence 每条写成 {"signal_id": "S1", "quote": "……"}：
- signal_id 只能是材料里出现过的标签
- quote 必须**逐字复制**该信号「原文：」后面的整句，不要改写、不要省略、
  不要把两句拼在一起、不要自己造
- 一条创意至少一条 evidence；只要有一条对不上，整条创意作废

另外：
- 出 8 到 10 条候选，系统会机检后筛掉不合格的；TOPIC 不超过一半。
- idea_type 只能用 TOPIC / ANGLE / COMBINE / CONTRAST / FORMAT / REVIVE / AUDIENCE
  这七个英文枚举，不要填 THEME、GAP、POSITION 等信号类型。
- 不要重复「他拒绝过的角度」（见材料末尾），也不要只换个措辞。
- 不要出「AI 很重要」「效率与风险并存」这类正确但没信息量的题。
- risk_score / effort_score 给 0-100 的整数。fit 与 novelty 不要打分，系统会算。

只输出 JSON，形如：
{"ideas": [{"idea_type": "CONTRAST", "title": "……", "one_liner": "……",
  "thesis": "……", "angle": "……", "why_now": "……",
  "why_you": "你在《……》里写「……」，这句话意味着……",
  "audience": "……", "format": "……",
  "evidence": [{"signal_id": "S1", "quote": "原文句子"}],
  "asset_gap": "", "differentiation": "……", "risk": "……",
  "first_step": "……", "risk_score": 55, "effort_score": 60}]}
不要 Markdown 代码块，不要任何解释。"""


@dataclass(frozen=True)
class SignalRef:
    """一条信号在出题时的投影。``label`` 是提示词里的 S1、S2…"""

    id: UUID
    label: str
    signal_type: str
    text: str
    evidences: list[dict[str, Any]]


@dataclass
class VerifiedIdea:
    idea_type: str
    title: str
    one_liner: str
    thesis: str
    angle: str
    why_now: str
    why_you: str
    audience: str
    format: str
    differentiation: str
    risk: str
    first_step: str
    asset_gap: dict[str, Any] | None
    evidence_refs: list[dict[str, Any]]
    source_asset_ids: list[str]
    basis: dict[str, Any]
    title_options: list[str]
    weight: int
    fit_score: int
    risk_score: int
    effort_score: int
    #: 由向量距离算出，机检阶段还是 0。
    novelty_score: int = 0
    rank: int = 0
    embedding: list[float] = field(default_factory=list)


#: 句末/引号外常见的标点。模型引用整句时常把句号留在「」外面，
#: 这不是编造，不该让整条创意作废；其余字符仍须逐字一致。
_TRAILING_PUNCT = "。．.!！?？;；,，、"


def _squash(value: str) -> str:
    return "".join(value.split())


def _nucleus(value: str) -> str:
    """去掉空白与句末标点后的引用本体，用于「同一句话」的比较。"""
    return _squash(value).rstrip(_TRAILING_PUNCT)


def _clean(value: str) -> str:
    return " ".join(value.split())


def _similar(a: str, b: str) -> float:
    return SequenceMatcher(None, _squash(a), _squash(b)).ratio()


def _jaccard(a: set[tuple[str, str]], b: set[tuple[str, str]]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _fit_score(assets: int, evidences: int) -> int:
    """来源数加权（F2-17）。三篇四引 ≈ 95，一篇两引 = 55。"""
    return min(100, 30 + 15 * assets + 5 * evidences)


def _weight(types: set[str]) -> int:
    return max((SIGNAL_WEIGHT.get(item, 1) for item in types), default=1)


def _resolve_evidence(
    refs: list[EvidenceDraft], by_label: dict[str, SignalRef]
) -> tuple[list[dict[str, Any]], bool]:
    """把模型给的标签 + 引文解析成可点回的引用。

    返回 ``(refs, missed)``。只要有一条对不上就 ``missed=True``：一条创意里
    混着真引用和编的句子，比全编更难发现，因为它看起来是真的。
    """
    resolved: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    missed = False
    for ref in refs:
        signal = by_label.get(ref.signal_id.strip().upper())
        quote = _squash(ref.quote)
        if signal is None or len(quote) < MIN_QUOTE_CHARS:
            missed = True
            continue
        match = next(
            (item for item in signal.evidences if _nucleus(str(item["quote"])) == _nucleus(quote)),
            None,
        )
        if match is None:
            missed = True
            continue
        key = (str(signal.id), str(match["quote"]))
        if key in seen:
            continue
        seen.add(key)
        resolved.append(
            {
                "signal_id": str(signal.id),
                "asset_id": str(match["asset_id"]),
                "asset_version": int(match["asset_version"]),
                "quote": str(match["quote"]),
                "title": match.get("title"),
                "url": match.get("url"),
                "source_type": match.get("source_type") or "CONTENT",
            }
        )
    return resolved, missed


def verify_ideas(
    signals: list[SignalRef], drafts: list[IdeaDraft]
) -> tuple[list[VerifiedIdea], dict[str, int]]:
    """机检 + 排序 + 会话内去重 + 配额 + 截断。

    每一步的计数分开记，因为它们指向不同的修法：``evidence_miss`` 要改提示词，
    ``field_invalid`` 要降低字段要求或换模型，``duplicate`` 说明它在重复自己，
    ``theme_over_cap`` 说明它只看得见主题。
    """
    by_label = {signal.label: signal for signal in signals}
    stats = {
        "type_invalid": 0,
        "field_invalid": 0,
        "evidence_miss": 0,
        "why_you_generic": 0,
        "duplicate": 0,
        "topic_over_cap": 0,
        "theme_over_cap": 0,
        "over_cap": 0,
    }
    candidates: list[VerifiedIdea] = []

    for draft in drafts:
        idea_type = draft.idea_type.strip().upper()
        idea_type = _IDEA_TYPE_ALIASES.get(idea_type, idea_type)
        if idea_type not in IDEA_TYPES:
            stats["type_invalid"] += 1
            continue

        values = {name: _clean(getattr(draft, name)) for name in FIELD_LIMITS}
        bad = [
            name
            for name, (low, high) in FIELD_LIMITS.items()
            if not (low <= len(values[name]) <= high)
        ]
        if bad:
            stats["field_invalid"] += 1
            log.info("creative.idea_field_invalid", idea_type=idea_type, fields=bad)
            continue

        gap_text = _clean(draft.asset_gap)
        if gap_text and not (MIN_GAP_CHARS <= len(gap_text) <= MAX_GAP_CHARS):
            stats["field_invalid"] += 1
            log.info("creative.idea_field_invalid", idea_type=idea_type, fields=["asset_gap"])
            continue

        evidence_refs, missed = _resolve_evidence(draft.evidence, by_label)
        if missed or not evidence_refs:
            stats["evidence_miss"] += 1
            continue

        why_you = values["why_you"]
        if not any(
            len(_nucleus(str(item["quote"]))) >= MIN_QUOTE_CHARS
            and _nucleus(str(item["quote"])) in _nucleus(why_you)
            for item in evidence_refs
        ):
            stats["why_you_generic"] += 1
            continue

        title_options = [
            item.strip()
            for item in getattr(draft, "title_options", []) or []
            if item.strip()
        ][:12]
        source_asset_ids = sorted({str(item["asset_id"]) for item in evidence_refs})
        signal_ids = list(dict.fromkeys(str(item["signal_id"]) for item in evidence_refs))
        id_to_type = {str(signal.id): signal.signal_type for signal in signals}
        types = {id_to_type[item] for item in signal_ids if item in id_to_type}

        candidates.append(
            VerifiedIdea(
                idea_type=idea_type,
                title=values["title"],
                one_liner=values["one_liner"],
                thesis=values["thesis"],
                angle=values["angle"],
                why_now=values["why_now"],
                why_you=values["why_you"],
                audience=values["audience"],
                format=values["format"],
                differentiation=values["differentiation"],
                risk=values["risk"],
                first_step=values["first_step"],
                asset_gap={"missing": gap_text} if gap_text else None,
                evidence_refs=evidence_refs,
                source_asset_ids=source_asset_ids,
                title_options=title_options,
                basis={
                    "signal_ids": signal_ids,
                    "types": sorted(types),
                    "title_options": title_options,
                },
                weight=_weight(types),
                fit_score=_fit_score(len(source_asset_ids), len(evidence_refs)),
                risk_score=max(0, min(100, draft.risk_score)),
                effort_score=max(0, min(100, draft.effort_score)),
            )
        )

    # 先按权重排，再在「谁留下」的判定里用这个顺序：合并重复时保留更靠前的那条，
    # 而不是模型恰好先输出的那条。
    candidates.sort(key=lambda idea: (-idea.weight, -idea.fit_score, idea.title))

    kept: list[VerifiedIdea] = []
    for candidate in candidates:
        quotes = {(str(item["signal_id"]), str(item["quote"])) for item in candidate.evidence_refs}
        duplicate = next(
            (
                existing
                for existing in kept
                if _jaccard(
                    quotes,
                    {
                        (str(item["signal_id"]), str(item["quote"]))
                        for item in existing.evidence_refs
                    },
                )
                >= EVIDENCE_OVERLAP
                or _similar(
                    f"{existing.title}\n{existing.thesis}",
                    f"{candidate.title}\n{candidate.thesis}",
                )
                >= DEDUP_SIMILARITY
            ),
            None,
        )
        if duplicate is not None:
            stats["duplicate"] += 1
            continue
        kept.append(candidate)

    kept, dropped = _trim(kept, lambda idea: idea.idea_type == "TOPIC", max(1, len(kept) // 2))
    stats["topic_over_cap"] = dropped

    kept, dropped = _trim(
        kept,
        lambda idea: idea.basis["types"] == ["THEME"],
        max(1, int(len(kept) * THEME_ONLY_SHARE)),
    )
    stats["theme_over_cap"] = dropped

    stats["over_cap"] = max(0, len(kept) - MAX_IDEAS_PER_SESSION)
    kept = kept[:MAX_IDEAS_PER_SESSION]
    for position, idea in enumerate(kept, start=1):
        idea.rank = position
    return kept, stats


def _trim(
    items: list[VerifiedIdea], predicate: Callable[[VerifiedIdea], bool], cap: int
) -> tuple[list[VerifiedIdea], int]:
    """从队尾（权重最低）开始丢，直到满足配额。"""
    excess = sum(1 for item in items if predicate(item)) - cap
    if excess <= 0:
        return items, 0
    dropped = 0
    result: list[VerifiedIdea] = []
    for item in reversed(items):
        if excess > 0 and predicate(item):
            excess -= 1
            dropped += 1
            continue
        result.append(item)
    result.reverse()
    return result, dropped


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

    context = {
        "goal": row.goal,
        "audience": row.audience,
        "format": row.format,
        "constraints": row.constraints or {},
    }
    return (
        context,
        row.status,
        [UUID(item) for item in (row.resolved_asset_ids or [])],
        row.topic_id,
    )


async def _load_signals(
    workspace_id: UUID, session_id: UUID
) -> tuple[list[SignalRef], dict[UUID, str]]:
    """取出信号并按权重排序、打上 S1…Sn 的标签。

    排序在打标签之前：标签顺序就是提示词里的优先级顺序，模型会顺着它写。
    """
    async with WorkerSession() as session:
        rows = (
            (
                await session.execute(
                    select(CreativeSignal)
                    .where(
                        CreativeSignal.workspace_id == workspace_id,
                        CreativeSignal.session_id == session_id,
                    )
                    .order_by(CreativeSignal.confidence.desc())
                )
            )
            .scalars()
            .all()
        )
        asset_ids = {UUID(str(item["asset_id"])) for row in rows for item in (row.evidences or [])}
        titles = (
            {
                item[0]: item[1]
                for item in (
                    await session.execute(
                        select(Content.id, Content.title).where(
                            Content.workspace_id == workspace_id,
                            Content.id.in_(asset_ids),
                        )
                    )
                ).all()
            }
            if asset_ids
            else {}
        )
        # 外部立场没有 content 行，标题直接带在 evidence 里。
        for row in rows:
            for item in row.evidences or []:
                if item.get("title"):
                    with contextlib.suppress(KeyError, ValueError):
                        titles[UUID(str(item["asset_id"]))] = str(item["title"])

    ordered = sorted(
        rows,
        key=lambda row: (
            -SIGNAL_WEIGHT.get(row.signal_type, 1),
            -float(row.confidence),
            str(row.id),
        ),
    )[:MAX_SIGNALS_IN_INPUT]

    signals = [
        SignalRef(
            id=row.id,
            label=f"S{position}",
            signal_type=row.signal_type,
            text=row.text,
            evidences=list(row.evidences or []),
        )
        for position, row in enumerate(ordered, start=1)
    ]
    return signals, titles


async def _load_rejected(workspace_id: UUID, session_id: UUID) -> list[dict[str, str]]:
    """近 30 天被拒绝的创意，作为负例（F2-21）。只取标题与一句话。"""
    async with WorkerSession() as session:
        rows = (
            await session.execute(
                select(CreativeIdea.title, CreativeIdea.one_liner)
                .where(
                    CreativeIdea.workspace_id == workspace_id,
                    CreativeIdea.session_id != session_id,
                    CreativeIdea.status == IdeaStatus.REJECTED,
                    CreativeIdea.created_at >= text("now() - interval '30 days'"),
                )
                .order_by(CreativeIdea.created_at.desc())
                .limit(MAX_REJECTED_EXAMPLES)
            )
        ).all()
    return [{"title": str(row[0]), "one_liner": str(row[1])} for row in rows]


def _build_prompt(
    context: dict[str, Any],
    signals: list[SignalRef],
    titles: dict[UUID, str],
    rejected: list[dict[str, str]],
    *,
    carry: Handoff | None = None,
) -> str:
    header = f"目标：{context['goal']}\n受众：{context['audience']}\n形态：{context['format']}\n"
    constraints = context.get("constraints") or {}
    if constraints:
        header += "约束：" + "; ".join(f"{k}={v}" for k, v in constraints.items()) + "\n"

    # 选题已定时，创意是在这个判断下找切面，不是另起一题。
    if carry is not None:
        topic_block = render_topic(carry)
        if topic_block:
            header += "\n" + topic_block + "\n"
            header += (
                "\n选题已经定了：不要换题，也不要把标题改写成另一件事。"
                "每条创意都必须是这个判断下的一个切面。\n"
            )
        if carry.strategy_text:
            header += "\n" + carry.strategy_text + "\n"
        rule = carry.title_rule
        bits: list[str] = []
        if rule.max_chars is not None:
            bits.append(f"标题不超过 {rule.max_chars} 字")
        if rule.forbid:
            bits.append("标题不得包含：" + "、".join(rule.forbid))
        if bits:
            header += "标题硬规则：" + "；".join(bits) + "\n"
        header += "每条创意要附带 6~8 个候选标题（title_options），全部满足上面的规则。\n"

    blocks: list[str] = []
    used = 0
    for signal in signals:
        lines = [f"\n## 信号 {signal.label} [{signal.signal_type}] {signal.text}"]
        for item in signal.evidences:
            title = titles.get(UUID(str(item["asset_id"]))) or "未命名"
            lines.append(f"- 《{title}》原文：{item['quote']}")
        block = "\n".join(lines)
        if used + len(block) > MAX_INPUT_CHARS:
            # 截断按信号切，不按字符切：半条信号的引文会让模型引用出
            # 一条不存在的出处，而机检只会在最后把它整条丢掉，白花一次钱。
            break
        blocks.append(block)
        used += len(block)

    parts = [header, "\n以下是材料：", "".join(blocks)]
    if rejected:
        parts.append("\n\n他拒绝过的角度（不要重复，也不要只换措辞）：")
        parts.extend(f"- {item['title']}：{item['one_liner']}" for item in rejected)
    return "".join(parts)


def _build_repair_prompt(prompt: str, stats: dict[str, int], signals: list[SignalRef]) -> str:
    """第二遍出题：把机检的具体拒绝原因和「可引用的原文整句」一起放回去。

    第一遍全被拒时直接失败，用户点「重试」只会拿到同一份缓存输出（回放键相同），
    会话就永远停在 SIGNALS_READY。这里用一条不同的提示词换一次真正的重写，
    并把允许引用的整句摊开，避免模型继续截短引文。
    """
    reasons: list[str] = []
    if stats.get("evidence_miss"):
        reasons.append(
            f"{stats['evidence_miss']} 条创意的 evidence.quote 不是原文整句"
            "（截短、改写或把两句拼在一起都会作废）"
        )
    if stats.get("why_you_generic"):
        reasons.append(f"{stats['why_you_generic']} 条创意的 why_you 没有逐字引用原文里的一句")
    if stats.get("field_invalid"):
        reasons.append(f"{stats['field_invalid']} 条创意有字段缺失或过短")
    if stats.get("type_invalid"):
        reasons.append(f"{stats['type_invalid']} 条创意的 idea_type 不在允许范围内")
    if not reasons:
        reasons.append("没有一条通过机检")

    quotes = "\n".join(
        f"- {signal.label} 原文：{item['quote']}" for signal in signals for item in signal.evidences
    )
    return (
        prompt
        + "\n\n## 上一版被机检全部拒绝\n"
        + "\n".join(f"- {reason}" for reason in reasons)
        + "\n\n以下是允许引用的原文整句：evidence.quote 必须与其中一行完全一致，"
        "一个字都不能改，也不能只截取半句。\n"
        + quotes
        + "\n\n请重新输出 5 到 10 条完整创意；不要沿用上一版的标题，"
        "每条都要有至少一条 evidence，且 why_you 里要原样带上同一句原文。"
    )


_NEAREST_IDEA_SQL = text(
    """
    SELECT 1 - (embedding <=> CAST(:vec AS vector)) AS sim
      FROM creative_ideas
     WHERE workspace_id = CAST(:ws AS uuid)
       AND session_id <> CAST(:session AS uuid)
       AND created_at >= now() - interval '90 days'
     ORDER BY embedding <=> CAST(:vec AS vector)
     LIMIT 1
    """
)

#: 新颖度 = 与「最像的一篇旧作」的文本距离。
#:
#: 按文章先算平均余弦再取最大值：单块最相似会把任何一篇提到过相同词的旧作
#: 都算成「你写过了」；整篇平均又会被长文稀释。先平均到文章、再取最像的一篇，
#: 才是「你写过最接近的东西有多接近」。
_NOVELTY_SQL = text(
    """
    WITH per_content AS (
        SELECT c.content_id, AVG(c.embedding <=> CAST(:vec AS vector)) AS dist
          FROM content_chunks c
          JOIN contents ct ON ct.id = c.content_id
         WHERE c.workspace_id = CAST(:ws AS uuid)
           AND c.version_number = ct.current_version_number
           AND ct.status <> 'ARCHIVED'
           AND ct.deleted_at IS NULL
         GROUP BY c.content_id
    )
    SELECT 1 - MIN(dist) AS sim, count(*) AS contents FROM per_content
    """
)


def _vector(values: list[float]) -> str:
    return "[" + ",".join(map(str, values)) + "]"


async def _nearest_idea_similarity(
    session_id: UUID, workspace_id: UUID, vector: list[float]
) -> float | None:
    async with WorkerSession() as session:
        row = (
            await session.execute(
                _NEAREST_IDEA_SQL,
                {"vec": _vector(vector), "ws": str(workspace_id), "session": str(session_id)},
            )
        ).first()
    if row is None or row[0] is None:
        return None
    return float(row[0])


async def _novelty(workspace_id: UUID, vector: list[float]) -> int:
    async with WorkerSession() as session:
        row = (
            await session.execute(_NOVELTY_SQL, {"vec": _vector(vector), "ws": str(workspace_id)})
        ).first()
    if row is None or row[1] == 0 or row[0] is None:
        # 没有可比对的旧作时给中位数，不给 100：无从比较不等于全新。
        return 50
    novelty = round(100 * (1 - float(row[0])))
    return max(0, min(100, novelty))


async def _score_and_dedup(
    run_id: UUID,
    workspace_id: UUID,
    session_id: UUID,
    ideas: list[VerifiedIdea],
) -> tuple[list[VerifiedIdea], dict[str, int]]:
    """跨会话去重 + 新颖度。两件事都要向量，所以放在同一步。

    去重必须排除本会话：重新生成时，上一次的产物就在库里，不排除会把新一批
    全部判成「已存在」—— 这个错不报错，只让创意板变空。
    """
    stats = {"duplicate_existing": 0}
    dedup_vectors = await _embed(run_id, [f"{idea.title}\n{idea.thesis}" for idea in ideas])

    kept: list[VerifiedIdea] = []
    for idea, vector in zip(ideas, dedup_vectors, strict=True):
        idea.embedding = vector
        nearest = await _nearest_idea_similarity(session_id, workspace_id, vector)
        if nearest is not None and nearest >= DEDUP_SIMILARITY:
            stats["duplicate_existing"] += 1
            continue
        kept.append(idea)

    if not kept:
        return [], stats

    novelty_vectors = await _embed(
        run_id, [f"{idea.angle}\n{idea.differentiation}" for idea in kept]
    )
    for idea, vector in zip(kept, novelty_vectors, strict=True):
        idea.novelty_score = await _novelty(workspace_id, vector)

    kept.sort(key=lambda idea: (-idea.weight, -idea.fit_score, -idea.novelty_score, idea.title))
    for position, idea in enumerate(kept, start=1):
        idea.rank = position
    return kept, stats


async def _embed(run_id: UUID, texts: list[str]) -> list[list[float]]:
    # 延迟导入：``knowledge.embedding`` 依赖 agents.runtime，而 runtime 在
    # 模块导入期会拉起 provider —— 这里放在函数内是为了不让「只读创意的接口」
    # 也付一次 provider 初始化的代价。
    from xing.knowledge.embedding import embed_texts_batched

    return await embed_texts_batched(run_id, texts)


async def _store(*, workspace_id: UUID, session_id: UUID, ideas: list[VerifiedIdea]) -> None:
    """整体替换：删该会话的 PROPOSED 创意 → 插新一批 → 会话推到 IDEAS_READY。"""
    async with WorkerSession() as session:
        await session.execute(
            delete(CreativeIdea).where(
                CreativeIdea.session_id == session_id,
                CreativeIdea.workspace_id == workspace_id,
                CreativeIdea.status == IdeaStatus.PROPOSED,
            )
        )
        session.add_all(
            [
                CreativeIdea(
                    workspace_id=workspace_id,
                    session_id=session_id,
                    idea_type=idea.idea_type,
                    rank=idea.rank,
                    title=idea.title,
                    one_liner=idea.one_liner,
                    thesis=idea.thesis,
                    angle=idea.angle,
                    why_now=idea.why_now,
                    why_you=idea.why_you,
                    audience=idea.audience,
                    format=idea.format,
                    evidence_refs=idea.evidence_refs,
                    source_asset_ids=idea.source_asset_ids,
                    asset_gap=idea.asset_gap,
                    differentiation=idea.differentiation,
                    risk=idea.risk,
                    first_step=idea.first_step,
                    fit_score=idea.fit_score,
                    novelty_score=idea.novelty_score,
                    risk_score=idea.risk_score,
                    effort_score=idea.effort_score,
                    basis=idea.basis,
                    embedding=idea.embedding,
                    status=IdeaStatus.PROPOSED,
                )
                for idea in ideas
            ]
        )
        await session.execute(
            update(CreativeSession)
            .where(CreativeSession.id == session_id)
            .values(status=SessionStatus.IDEAS_READY, updated_at=func.now())
        )
        await session.commit()


async def _reset(session_id: UUID, to_status: str) -> None:
    """失败时退回生成前的那一态。只在状态仍是 GENERATING 时生效 ——
    写库成功之后再失败还退回上一态，会让「有创意但状态是未生成」自相矛盾。"""
    async with WorkerSession() as session:
        await session.execute(
            update(CreativeSession)
            .where(
                CreativeSession.id == session_id,
                CreativeSession.status == SessionStatus.GENERATING,
            )
            .values(status=to_status, updated_at=func.now())
        )
        await session.commit()


async def _resume_generating(session_id: UUID) -> None:
    """自动重试时上一次的 except 已经把状态退回 SIGNALS_READY；任务还在就说明要续跑。"""
    async with WorkerSession() as session:
        await session.execute(
            update(CreativeSession)
            .where(CreativeSession.id == session_id)
            .values(status=SessionStatus.GENERATING, updated_at=func.now())
        )
        await session.commit()


@handler(TASK_TYPE)
async def generate_ideas(task: TaskContext) -> dict[str, Any]:
    raw_id = task.input.get("session_id")
    if not raw_id:
        raise NonRetryableError("generate_ideas 需要 input.session_id", code="INVALID_INPUT")
    session_id = UUID(str(raw_id))

    force = bool(task.input.get("force"))
    from_status = str(task.input.get("from_status") or SessionStatus.SIGNALS_READY)
    if from_status not in (SessionStatus.SIGNALS_READY, SessionStatus.IDEAS_READY):
        from_status = SessionStatus.SIGNALS_READY

    context, status, asset_ids, topic_id = await _load_session(session_id, task.workspace_id)
    if status not in (SessionStatus.GENERATING, SessionStatus.IDEAS_READY):
        if status == from_status and task.attempt > 1:
            await _resume_generating(session_id)
        else:
            raise NonRetryableError(
                f"会话当前状态是 {status}，不接受出题", code="SESSION_STATE_INVALID"
            )

    signals, titles = await _load_signals(task.workspace_id, session_id)
    if not signals:
        await _reset(session_id, from_status)
        raise NonRetryableError("这次会话还没有信号，先挖掘信号", code="NO_SIGNALS")

    rejected = await _load_rejected(task.workspace_id, session_id)
    carry = await load_handoff(task.workspace_id, topic_id)
    prompt = _build_prompt(context, signals, titles, rejected, carry=carry)

    run_id = await runtime.start_run(
        runtime.RunSpec(
            workspace_id=task.workspace_id,
            agent_name=AGENT_NAME,
            goal=f"出题：{context['goal'][:60]}",
            task_id=task.id,
            attempt=task.attempt,
            max_cost=MAX_COST,
            max_steps=3,
        )
    )

    try:
        kept: list[VerifiedIdea] = []
        stats: dict[str, int] = {}
        attempt_prompt = prompt
        for attempt in range(2):
            step_no = await runtime.begin_step(run_id)
            batch = await runtime.call_structured(
                run_id,
                purpose=LlmPurpose.IDEATE,
                step_no=step_no,
                system=SYSTEM_PROMPT,
                prompt=attempt_prompt,
                schema=IdeaBatch,
                shape=IDEAS_SHAPE,
                max_output_tokens=6000,
                # 用户重试/强制重生成时不要复读上一轮缓存答案。
                allow_replay=not force and task.attempt <= 1 and attempt == 0,
            )
            kept, stats = verify_ideas(signals, batch.ideas)
            if kept:
                break
            log.info(
                "creative.ideas_all_rejected",
                session_id=str(session_id),
                attempt=attempt + 1,
                **stats,
            )
            if attempt == 0:
                attempt_prompt = _build_repair_prompt(prompt, stats, signals)
        if not kept:
            raise NonRetryableError(
                "没有一条创意通过机检（字段不全、引文对不上或全是主题复述），换一批信号或重试一次",
                code="NO_VALID_IDEAS",
            )

        kept, dedup_stats = await _score_and_dedup(run_id, task.workspace_id, session_id, kept)
        if not kept:
            raise NonRetryableError(
                "这一批创意和近 90 天的旧创意几乎一样，没有可入库的新题",
                code="ALL_DUPLICATE",
            )

        await _store(workspace_id=task.workspace_id, session_id=session_id, ideas=kept)
        output = {
            "session_id": str(session_id),
            "count": len(kept),
            "signals": len(signals),
            "assets": len(asset_ids),
            "top_fit": max(idea.fit_score for idea in kept),
            "type_dist": _count_by(kept, lambda idea: idea.idea_type),
            "basis_dist": _count_by(kept, lambda idea: "+".join(idea.basis["types"]) or "NONE"),
            **stats,
            **dedup_stats,
        }
        await runtime.finish_run(run_id, output=output)
    except BaseException as exc:
        await runtime.close_run_safely(run_id, exc)
        await _reset(session_id, from_status)
        raise

    log.info("creative.ideas_generated", **output)
    return output


def _count_by(ideas: list[VerifiedIdea], key: Any) -> dict[str, int]:
    counts: dict[str, int] = {}
    for idea in ideas:
        value = key(idea)
        counts[value] = counts.get(value, 0) + 1
    return counts
