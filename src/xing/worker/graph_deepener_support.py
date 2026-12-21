"""深入选题域的 helper（原 ``agents/deepener.py`` 的 helper 部分，G1 搬到这里）。

``deepen_topic`` 只剩图实现（graphs/deepener.py + worker/graph_deepener.py）；
本模块是它仍要用到的取数 / 检索 / 落库 helper。
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import select, update
from sqlalchemy import text as sa_text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError

from xing.agents import schemas
from xing.content.provenance import build_span, claim_hash, claim_kind, quote_hash
from xing.core.config import settings
from xing.core.errors import NonRetryableError
from xing.db.worker import WorkerSession
from xing.editorial.brief_render import render_brief
from xing.editorial.compiler import compile_research_pack
from xing.editorial.packs import ResearchPack
from xing.models.event import ExternalEvent, SourceType
from xing.models.evidence import Claim, ClaimEvidence, EvidenceSpan
from xing.models.topic import Topic, TopicEvent, TopicStatus
from xing.schemas.task import TaskCreate
from xing.search import (
    SearchDoc,
    Searcher,
    SearchError,
    squash,
)
from xing.services.task_service import create_task
from xing.worker.context import TaskContext

log = structlog.get_logger(__name__)

AGENT_NAME = "deepener"

#: 进 prompt 的材料条数。再多只是把输出预算摊薄 —— 模型不会因为看到第 20 条
#: 就多写一个论点，只会把每一条都写得更浅。
MAX_DOCS_IN_PROMPT = 12
#: 每条材料进 prompt 的字符上限。校验用的是完整片段，不是这个截断版。
MAX_CHARS_PER_DOC = 600
#: 一题最多收集多少条材料，成本闸门。
MAX_DOCS = 16

#: 角色 → 权重。权重只表达「这条证据有多硬」，不是模型打的分：
#: 直接支撑论点的原始报道最硬，背景材料最软。
ROLE_WEIGHT: dict[str, Decimal] = {
    "PRIMARY": Decimal("1.0"),
    "CONTRADICTING": Decimal("0.9"),
    "SUPPORTING": Decimal("0.7"),
    "BACKGROUND": Decimal("0.3"),
}

SYSTEM_QUERIES = """你是 XING 的检索规划 Agent。给定一个选题，写出用来核查它的事实材料的检索需求。

硬性要求：
1. 2~5 条 query，每条只查一件事。不要写「XX 的背景与现状」这种大而全的句子。
2. **至少一条 purpose=COUNTER**：专门去找与论点相反的事实、失败案例、反例。
   找不到反例的选题不值得写。
3. 至少一条 purpose=DATA：具体的数字、比例、金额、时间。
4. query 要像人在搜索框里输入的话，带主体和时间限定（如「2026年」），
   不要用「探讨」「分析」这类没有检索价值的词。
5. purpose 取值：FACT（事实核查）/ COUNTER（反例）/ DATA（数据）/ BACKGROUND（背景）。

只输出 JSON：{"queries": [{"query": "...", "purpose": "FACT"}]}
不要输出解释、不要 Markdown 代码块。"""

SYSTEM_DIGEST = """你是 XING 的内容策划 Agent。你会看到一批带编号的检索材料，以及一个选题。
据此写出一份可以直接交给写作者的 brief，并挑出支撑它的证据。

要求：
1. thesis：一句可被反驳的判断。不要复述选题标题，不要把「很重要」当论点。
2. differentiator：这篇内容与同类内容的不同之处。写不出来说明选题没有价值。
3. outline：3~6 条。每条是一个「要讲清的点」，不是「第一部分」「背景介绍」这种空壳。
4. counterpoints：1~3 条 —— 这个论点最容易被怎么反驳。想不出反例的论点通常是废话。
   **每个元素只能是一个字符串**（一句话）：不能是对象，不能写成 "反驳点": "..."，
   也不能把 evidence 放进这个数组 —— counterpoints 和 evidence 是**平级**的两个键。
5. evidence：3~6 条，挑最能撑住判断的。两条够用就写两条，不要为凑数稀释。
   - doc_index：材料编号。
   - quote：**逐字复制**材料里的原句，不超过 120 字。
     不要用省略号把两处拼接起来，不要改写、不要翻译 —— 引文会在落库前做子串机检，
     接不上原文的整条会被丢弃。宁可短一句，也不要长而拼不成原句。
   - role：PRIMARY 直接支撑论点 / SUPPORTING 补充 / CONTRADICTING 反例 / BACKGROUND 背景。
   - claim：用你自己的话说明这条证据证明了什么，一句话，不超过 60 字。
6. 材料里没有的事实、数字、机构名，一律不要写进 brief。

只输出**一个** JSON 对象，五个键平级，顺序照抄：
{"thesis": "...", "differentiator": "...", "outline": ["..."],
 "counterpoints": ["..."],
 "evidence": [{"doc_index": 1, "role": "PRIMARY", "quote": "...", "claim": "..."}]}
不要输出解释、不要 Markdown 代码块、不要在字符串里直接换行。"""


@dataclass(frozen=True, slots=True)
class _Doc:
    """一条材料 + 它落库后的 id + 在 prompt 里的编号。"""

    index: int
    doc: SearchDoc
    event_id: UUID


@dataclass(frozen=True, slots=True)
class Evidence:
    event_id: UUID
    role: str
    weight: Decimal
    quote: str
    claim: str


async def _search_all(searcher: Searcher, plan: schemas.SearchPlan) -> list[SearchDoc]:
    """逐条检索并按文档身份去重。

    串行而不是并发：模型端检索走 ``runtime.call_model``，而 ``call_seq`` 是
    ``max+1`` 求出来的 —— 同一个 run 上并发插入会撞唯一索引。串行的代价是
    延迟，但检索本来就是这一环最慢的部分，并发省下的那点时间不值得为它
    在账本上开一个并发写入口。

    单条失败继续：一次 429 不该让整道题作废，只要还有材料就能往下走。
    """
    seen: dict[str, SearchDoc] = {}
    failure: Exception | None = None

    for item in plan.queries:
        try:
            hit = await searcher.search(item.query, max_results=_max_results())
        except SearchError as exc:
            failure = exc
            log.warning("agent.search_failed", query=item.query, error=str(exc)[:200])
            continue

        for doc in hit.docs:
            if doc.identity in seen:
                continue
            seen[doc.identity] = doc
            if len(seen) >= MAX_DOCS:
                return list(seen.values())

    if not seen and failure is not None:
        # 一条都没成功：这不是「内容问题」，是检索不可用。原样抛出 → worker 重试。
        raise failure
    return list(seen.values())


async def _persist_docs(task: TaskContext, docs: list[SearchDoc]) -> list[_Doc]:
    """材料落 ``external_events(SEARCH)``，返回带编号与 id 的列表。

    幂等打在 ``external_events_source_unique`` 上：同一条 URL 第二次进来
    ``ON CONFLICT DO NOTHING``，再查回既有行。重跑不会让证据翻倍，
    也不会因为「已存在」就跳过 —— 两条路径合一。
    """
    stored: list[_Doc] = []
    async with WorkerSession() as session:
        for doc in docs:
            inserted = await session.scalar(
                pg_insert(ExternalEvent)
                .values(
                    workspace_id=task.workspace_id,
                    source_type=SourceType.SEARCH,
                    external_id=doc.identity,
                    title=doc.title[:500],
                    summary=doc.snippet,
                    url=doc.url,
                    source_published_at=doc.published_at,
                    raw_payload={**doc.raw, "source_label": doc.source_label},
                )
                .on_conflict_do_nothing(
                    index_elements=["workspace_id", "source_type", "external_id"]
                )
                .returning(ExternalEvent.id)
            )
            if inserted is None:
                inserted = await session.scalar(
                    select(ExternalEvent.id).where(
                        ExternalEvent.workspace_id == task.workspace_id,
                        ExternalEvent.source_type == SourceType.SEARCH,
                        ExternalEvent.external_id == doc.identity,
                    )
                )
            if inserted is None:
                continue
            stored.append(_Doc(index=len(stored) + 1, doc=doc, event_id=inserted))
        await session.commit()
    return stored


# ------------------------------------------------------------------ 证据


def _validate(digest: schemas.DeepenResult, stored: list[_Doc]) -> tuple[list[Evidence], int]:
    """引文机检：``quote`` 必须是材料片段的子串，否则丢弃。

    这一步没有模型参与，所以结论可复现。放宽到「意思相近」就等于把
    「编引文」这件事交给另一个模型去判，而它恰好最容易被相似的措辞骗过。
    """
    by_index = {item.index: item for item in stored}
    accepted: list[Evidence] = []
    seen: set[tuple[UUID, str]] = set()
    rejected = 0

    for item in digest.evidence:
        target = by_index.get(item.doc_index)
        if target is None:
            rejected += 1
            continue

        quote = squash(item.quote)
        if not quote or quote not in squash(target.doc.snippet):
            rejected += 1
            continue

        key = (target.event_id, quote[:80])
        if key in seen:
            continue
        seen.add(key)

        accepted.append(
            Evidence(
                event_id=target.event_id,
                role=item.role,
                weight=ROLE_WEIGHT[item.role],
                # 存原文里那一段（保留大小写与标点），不是 squash 之后的版本。
                quote=item.quote.strip()[:600],
                claim=item.claim.strip()[:300],
            )
        )

    return accepted, rejected


def _fallback(stored: list[_Doc]) -> list[Evidence]:
    """引文全废时的兜底：拿材料原文自己当证据。

    这不是「凑数」—— 引文变成材料片段本身，没有任何模型改写，可信度反而
    不低于模型摘的那句。问题只是它没有经过筛选，所以角色只能给 BACKGROUND。
    """
    return [
        Evidence(
            event_id=item.event_id,
            role="BACKGROUND",
            weight=ROLE_WEIGHT["BACKGROUND"],
            quote=item.doc.snippet[:600],
            claim=item.doc.title[:300],
        )
        for item in stored[:3]
    ]


async def _write_evidence(task: TaskContext, topic_id: UUID, evidence: list[Evidence]) -> None:
    """证据写 ``topic_events``。同一事件重跑时更新角色/原文，不新增行。

    必须先按 ``event_id`` 去重再写：模型会把同一篇材料同时当支撑和反驳
    （真实跑出现过 —— 一篇讲「认知差距」的文章，两段话各支持一边）。
    Postgres 不允许一条 INSERT 里 ON CONFLICT 命中同一行两次，整条语句会直接
    报 ``cannot affect row a second time``，于是深入这一步白跑一次重试。
    """
    if not evidence:
        return
    rows = [
        {
            "topic_id": topic_id,
            "event_id": item.event_id,
            "role": item.role,
            "weight": item.weight,
            "quote": item.quote,
        }
        for item in _dedupe_evidence(evidence)
    ]
    async with WorkerSession() as session:
        stmt = pg_insert(TopicEvent).values(rows)
        await session.execute(
            stmt.on_conflict_do_update(
                index_elements=["topic_id", "event_id"],
                set_={
                    "role": stmt.excluded.role,
                    "weight": stmt.excluded.weight,
                    "quote": stmt.excluded.quote,
                },
            )
        )
        await session.commit()


async def _write_provenance(
    task: TaskContext, topic_id: UUID, evidence: list[Evidence]
) -> int:
    """把引文钉成 span，并把每条证据的 claim 落库。

    返回「定位到全文」的条数 —— 它决定这次深入有多少证据从摘要级升到原文级。
    定位不到就不建 span（宁缺毋滥）；claim 的 support 由 span 的来源决定，
    不由模型自评。
    """
    if not evidence:
        return 0
    items = _dedupe_evidence(evidence)
    fulltext_spans = 0
    async with WorkerSession() as session:
        rows = (
            await session.execute(
                select(
                    ExternalEvent.id, ExternalEvent.full_text, ExternalEvent.summary
                ).where(
                    ExternalEvent.id.in_([item.event_id for item in items]),
                    ExternalEvent.workspace_id == task.workspace_id,
                )
            )
        ).all()
        by_id = {row.id: row for row in rows}

        for item in items:
            meta = by_id.get(item.event_id)
            if meta is None:
                continue
            span = build_span(
                full_text=meta.full_text, summary=meta.summary, quote=item.quote
            )
            span_id: UUID | None = None
            if span is not None:
                span_id = await session.scalar(
                    pg_insert(EvidenceSpan)
                    .values(
                        workspace_id=task.workspace_id,
                        event_id=item.event_id,
                        start_offset=span.start,
                        end_offset=span.end,
                        quote=span.quote,
                        window_text=span.window,
                        quote_hash=quote_hash(item.quote),
                        origin=span.origin,
                        verified=True,
                    )
                    .on_conflict_do_update(
                        index_elements=["event_id", "quote_hash"],
                        set_={
                            "start_offset": span.start,
                            "end_offset": span.end,
                            "quote": span.quote,
                            "window_text": span.window,
                            "origin": span.origin,
                            "verified": True,
                        },
                    )
                    .returning(EvidenceSpan.id)
                )
                if span.origin == "FULLTEXT":
                    fulltext_spans += 1

            claim_text = str(item.claim or "").strip()
            if not claim_text or span_id is None:
                continue
            support = "FULL" if span and span.origin == "FULLTEXT" else "PARTIAL"
            claim_id = await session.scalar(
                pg_insert(Claim)
                .values(
                    workspace_id=task.workspace_id,
                    topic_id=topic_id,
                    text=claim_text[:500],
                    text_hash=claim_hash(claim_text),
                    kind=claim_kind(claim_text),
                    support=support,
                )
                .on_conflict_do_update(
                    index_elements=["topic_id", "text_hash"],
                    index_where=sa_text("topic_id IS NOT NULL"),
                    set_={"support": support, "kind": claim_kind(claim_text)},
                )
                .returning(Claim.id)
            )
            if claim_id is None:
                continue
            relation = (
                "CONTRADICTS"
                if item.role == "CONTRADICTING"
                else ("CONTEXT" if item.role == "BACKGROUND" else "SUPPORTS")
            )
            await session.execute(
                pg_insert(ClaimEvidence)
                .values(
                    workspace_id=task.workspace_id,
                    claim_id=claim_id,
                    event_id=item.event_id,
                    span_id=span_id,
                    relation=relation,
                )
                .on_conflict_do_nothing()
            )
        await session.commit()
    return fulltext_spans


async def _enqueue_full_text(task: TaskContext, event_ids: list[UUID]) -> None:
    """抓全文是后续动作，不阻塞本次深入。"""
    ids = sorted({str(item) for item in event_ids})
    if not ids:
        return
    digest = hashlib.sha1("|".join(ids).encode("utf-8")).hexdigest()[:16]
    async with WorkerSession() as session:
        await create_task(
            session,
            workspace_id=task.workspace_id,
            created_by=task.created_by,
            payload=TaskCreate(
                task_type="fetch_event_text",
                input={"event_ids": ids},
                assigned_agent="fetcher",
                dedup_key=f"fetch:{digest}",
            ),
        )


async def _write_brief(
    task: TaskContext, topic: Topic, brief: dict[str, Any], evidence: list[Evidence]
) -> None:
    """brief 与主证据一起写回。

    ``primary_event_id`` 上有 ``topics_one_per_primary_event`` 唯一索引：
    一个事件只能是一个选题的主证据。被占用时**不报错**，留 NULL ——
    证据已经挂在 ``topic_events`` 上了，少一个「主」字不影响可核性，
    而报错会让整道题白跑。
    """
    primary = _pick_primary(evidence)
    async with WorkerSession() as session:
        values: dict[str, Any] = {"brief": brief}
        if primary is not None:
            taken = await session.scalar(
                select(Topic.id).where(
                    Topic.workspace_id == task.workspace_id,
                    Topic.primary_event_id == primary,
                    Topic.id != topic.id,
                )
            )
            if taken is None:
                values["primary_event_id"] = primary
        try:
            await session.execute(
                update(Topic)
                .where(Topic.id == topic.id, Topic.workspace_id == task.workspace_id)
                .values(**values)
                .execution_options(synchronize_session=False)
            )
            await session.commit()
        except IntegrityError:
            # 并发下另一个选题刚好认领了同一事件。退一步只写 brief。
            await session.rollback()
            await session.execute(
                update(Topic)
                .where(Topic.id == topic.id, Topic.workspace_id == task.workspace_id)
                .values(brief=brief)
                .execution_options(synchronize_session=False)
            )
            await session.commit()


#: 一条材料被赋予多个角色时，保留谁。数字越小越强。
#: PRIMARY 是直接支撑论点的原话，丢了它这张题就没有主证据。
ROLE_PRIORITY: dict[str, int] = {
    "PRIMARY": 0,
    "CONTRADICTING": 1,
    "SUPPORTING": 2,
    "BACKGROUND": 3,
}


def _dedupe_evidence(evidence: list[Evidence]) -> list[Evidence]:
    """同一篇材料只保留一个角色，顺序按首次出现。

    判据是「这条证据能证明什么」而不是「模型说了几次」：一篇材料里既有支撑
    又有反驳时，先留下更强的那个角色；同强度则保留先出现的引文（模型的排序
    通常就是相关性排序）。
    """
    best: dict[UUID, Evidence] = {}
    for item in evidence:
        current = best.get(item.event_id)
        if current is None or ROLE_PRIORITY.get(item.role, 9) < ROLE_PRIORITY.get(current.role, 9):
            best[item.event_id] = item
    return list(best.values())


def _pick_primary(evidence: list[Evidence]) -> UUID | None:
    """最强的那条 PRIMARY；没有 PRIMARY 就用最重的非反例证据。

    只有 CONTRADICTING / BACKGROUND 时不设主证据：把反例当「主证据」会让
    下游误以为论点有直接支撑。
    """
    primaries = [item for item in evidence if item.role == "PRIMARY"]
    pool = primaries or [item for item in evidence if item.role in ("SUPPORTING", "BACKGROUND")]
    if not pool:
        return None
    return max(pool, key=lambda item: item.weight).event_id


def _build_brief(
    *,
    topic: Topic,
    digest: schemas.DeepenResult,
    evidence: list[Evidence],
    plan: schemas.SearchPlan,
    provider: str,
    doc_count: int,
    run_id: UUID,
    rejected: int,
) -> dict[str, Any]:
    """合并成 ``stage=DEEPENED`` 的完整 brief。

    保留 expand 写的 angle/audience/why_now：它们解释「为什么是这个角度」，
    deepen 只补充「这个角度的事实与结构」，不覆盖。
    """
    base = dict(topic.brief or {})
    return {
        **base,
        "stage": "DEEPENED",
        "thesis": digest.thesis,
        "differentiator": digest.differentiator,
        "outline": list(digest.outline),
        "counterpoints": list(digest.counterpoints),
        "evidence_refs": [
            {"event_id": str(item.event_id), "role": item.role, "weight": float(item.weight)}
            for item in evidence
        ],
        "search": {
            "provider": provider,
            "queries": [{"query": q.query, "purpose": q.purpose} for q in plan.queries],
            "doc_count": doc_count,
            "evidence_count": len(evidence),
            "rejected_quotes": rejected,
            # stub 检索器的每一条材料都是假的，这里必须留痕。
            "degraded": provider == "stub",
            "run_id": str(run_id),
        },
        "deepened_at": datetime.now(UTC).isoformat(),
    }


# ------------------------------------------------------------------ 排产


async def _maybe_enqueue_generation(
    task: TaskContext, topic: Topic, brief: dict[str, Any]
) -> dict[str, str]:
    """排产的归属：有 editorial run 时交给控制面，避免两条链各建一套。

    没有 run 的历史链路保持原行为；有 run 时这里只返回空指针 ——
    控制面会在 G3 通过后自己建「写作」任务，并带上自己的 dedup_key。
    """
    if task.input.get("editorial_run_id"):
        return {"write_task_id": "", "title_task_id": "", "review_task_id": ""}
    return await _enqueue_generation(task, topic, brief)


async def _enqueue_generation(
    task: TaskContext, topic: Topic, brief: dict[str, Any]
) -> dict[str, str]:
    """深入完成后把「写 + 审」排进队列。

    为什么排产放在这里而不是再引一个 orchestrator：这条链从深入到成稿是
    一对一直链（深入 → 写 → 审），结构没有分叉，也没有模型需要决定的步骤。
    ``plan_content`` 之所以有 orchestrator，是因为它从一句 goal 出发，
    「分几步、每步做什么」本身需要判断；这里不需要。
    """
    text = render_brief(topic.title, brief)
    common = {
        "topic_id": str(topic.id),
        "actor_id": task.input.get("actor_id"),
        "content_type": task.input.get("content_type"),
    }
    common = {key: value for key, value in common.items() if value is not None}

    async with WorkerSession() as session:
        write = await create_task(
            session,
            workspace_id=task.workspace_id,

            created_by=task.created_by,
            payload=TaskCreate(
                task_type="write_content",
                input={**common, "title": topic.title, "brief": text},
                assigned_agent="writer",
                # 继承 deepen 的优先级：一条被标急的选题，落到写作时不该重新排队。
                priority=task.priority,
                dedup_key=f"{topic.id}:write",
            ),
        )
        title = await create_task(
            session,
            workspace_id=task.workspace_id,

            created_by=task.created_by,
            payload=TaskCreate(
                task_type="generate_titles",
                depends_on=[write.id],
                input={
                    **common,
                    "upstream_task_id": str(write.id),
                    "brief": text,
                    "content_type": task.input.get("content_type"),
                },
                assigned_agent="title_editor",
                priority=task.priority,
                dedup_key=f"{topic.id}:titles",
            ),
        )
        review = await create_task(
            session,
            workspace_id=task.workspace_id,

            created_by=task.created_by,
            payload=TaskCreate(
                task_type="review_content",
                depends_on=[write.id, title.id],
                input={
                    **common,
                    "focus": (
                        "事实是否都能在证据里找到出处；有没有把证据的结论强度放大；"
                        "论点是否被反例拆掉却没有回应。"
                    ),
                    "upstream_task_id": str(write.id),
                    "title_task_id": str(title.id),
                },
                assigned_agent="reviewer",
                priority=task.priority,
                dedup_key=f"{topic.id}:review",
            ),
        )
    return {
        "write_task_id": str(write.id),
        "title_task_id": str(title.id),
        "review_task_id": str(review.id),
    }


async def _load_topic(task: TaskContext, topic_id: UUID) -> Topic:
    async with WorkerSession() as session:
        topic = await session.scalar(
            select(Topic).where(Topic.id == topic_id, Topic.workspace_id == task.workspace_id)
        )
    if topic is None:
        # 交叉租户与不存在共用同一个错误：worker 是 BYPASSRLS，这条查询是唯一防线。
        raise NonRetryableError(f"选题不存在或不属于当前工作区: {topic_id}", code="TOPIC_NOT_FOUND")
    if topic.status not in (*TopicStatus.SELECTABLE, TopicStatus.SELECTED):
        raise NonRetryableError(f"选题状态为 {topic.status}，不能深入", code="TOPIC_NOT_DEEPENABLE")
    return topic


def _is_deepened(topic: Topic) -> bool:
    return (topic.brief or {}).get("stage") == "DEEPENED"


async def _plan_prompt(task: TaskContext, topic: Topic) -> str:
    """检索规划的输入：把上一阶段的立场与缺口带进来。

    以前这里只读 ``topic.brief`` 的四个字段，于是 expander 花一次调用采到的
    立场分布（``topic_stances`` / ``source_mix`` / ``missing_camps``）全部作废，
    deepener 从零重新规划检索。现在缺口直接进 prompt，并要求至少补一条。
    """
    try:
        async with WorkerSession() as session:
            pack = await compile_research_pack(
                session, workspace_id=task.workspace_id, topic=topic
            )
    except Exception as exc:  # noqa: BLE001 —— 取不到立场不该让深入整条失败
        log.warning(
            "agent.research_pack_failed",
            task_id=str(task.id),
            error=str(exc)[:200],
        )
        pack = ResearchPack(title=topic.title)

    parts = [pack.render()]
    if pack.missing_camps:
        parts.append(
            "上一阶段缺的是：" + "、".join(pack.missing_camps) + "。"
            "至少用一条 query 去补其中一个，不要重复已经采到的立场。"
        )
    if pack.stances:
        parts.append("已采到的立场不要重复检索；新 query 要能带来新事实或反例。")
    parts.append("请给出检索需求。")
    return "\n\n".join(parts)


def _digest_prompt(topic: Topic, stored: list[_Doc]) -> str:
    brief = topic.brief or {}
    lines = [f"选题：{topic.title}"]
    if brief.get("angle"):
        lines.append(f"角度：{brief['angle']}")
    if brief.get("audience"):
        lines.append(f"受众：{brief['audience']}")
    lines.append("")
    lines.append("检索材料：")
    for item in stored[:MAX_DOCS_IN_PROMPT]:
        snippet = squash(item.doc.snippet)[:MAX_CHARS_PER_DOC]
        lines.append(
            f"[{item.index}] {item.doc.title[:120]}\n"
            f"    来源：{item.doc.source}\n"
            f"    原文：{snippet}"
        )
    return "\n".join(lines)


def _max_results() -> int:
    return max(1, min(settings.search_max_results, 8))


def _max_cost(task: TaskContext) -> Decimal:
    raw = task.input.get("max_cost")
    return Decimal(str(raw)) if raw is not None else Decimal("0.8")


__all__ = ["AGENT_NAME"]
