"""展开选题域的 helper（原 ``agents/expander.py`` 的 helper 部分，G1 搬到这里）。

``expand_topics`` 只剩图实现（graphs/expander.py + worker/graph_expander.py）；
本模块是它仍要用到的取数 / 检索 / 立场 / 落库 helper。
"""

from __future__ import annotations

import asyncio
from collections import Counter
from decimal import Decimal
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from xing.core.errors import NonRetryableError
from xing.db.worker import WorkerSession
from xing.llm import schemas
from xing.llm import task_runtime as runtime
from xing.models.event import ExternalEvent, SourceType
from xing.models.runtime import LlmPurpose
from xing.models.strategy import Strategy, StrategyStatus, StrategyVersion
from xing.models.topic import OpinionStance, Topic, TopicStance, TopicStatus
from xing.models.trace import RetrievalTrace
from xing.schemas.task import TaskCreate
from xing.search import (
    SearchDoc,
    Searcher,
    SearchError,
    SearchHit,
    SearchOptions,
    squash,
)
from xing.search.sources import DISCUSSION_DOMAINS, SOURCE_KINDS, classify, domain_of
from xing.services.task_service import create_task
from xing.worker.context import TaskContext
from xing.worker.graph_expander_prompts import (  # noqa: F401  （回导给 graph_expander / 测试）
    _SEED_LABEL,
    _SUPPLEMENT_QUERIES,
    ALL_CAMPS,
    DOCS_IN_PROMPT,
    MAX_CHARS_PER_DOC,
    SUPPLEMENT_CAMPS,
    SUPPLEMENT_MAX_QUERIES,
    SYSTEM_CANDIDATES,
    SYSTEM_QUERIES,
    SYSTEM_STANCES,
    SYSTEM_STANCES_SUPPLEMENT,
    _candidate_prompt,
    _merge_stances,
    _missing_camps,
    _plan_prompt,
    _seed_core,
    _stance_prompt,
    _supplement_queries,
)
from xing.worker.graph_expander_types import (  # noqa: F401  （回导给 graph_expander / 测试）
    SEARCH_PER_QUERY,
    Stance,
    _Doc,
    _Grounded,
    _Retrieval,
    _RoundTrace,
    _Supplement,
    _supplement_output,
)

log = structlog.get_logger(__name__)

AGENT_NAME = "expander"

#: 默认展开数量。给 3 个谈不上挑，给 10 个会把每个都摊薄。
DEFAULT_COUNT = 6
MIN_COUNT = 3
MAX_COUNT = 8

MAX_OUTPUT_TOKENS_QUERIES = 600
MAX_OUTPUT_TOKENS_STANCES = 2200
MAX_OUTPUT_TOKENS_CANDIDATES = 2400

#: 一题最多收集多少篇材料。每条 query 一次检索，18 条是成本与覆盖的折中。
MAX_DOCS = 18

#: 立场池的下限。少于 3 个不同立场或只有 1 个阵营，说明这一题没有真实分歧。
MIN_STANCES = 3
MIN_CAMPS = 2


#: 补采一轮最多收几篇。补采的目标很窄，收太多会把第一轮的题重新搜散。
MAX_SUPPLEMENT_DOCS = 8

#: 讨论层：只在「发言单位是人」的站点里检索。
#:
#: 媒体层回答「这件事被怎么报道」，讨论层回答「人自己怎么说」。真实数据里
#: 前者占 17/19 个域名 —— 少了这一层，所谓舆论就是媒体摘要。query 用模板拼，
#: 不额外调模型：这一层的意图是固定的（怎么看 / 亲历），只有词随题变。
DISCUSSION_QUERIES = ("{core} 怎么看", "{core} 亲历 真实感受")

#: 讨论层的时间窗。UGC 的时效性比媒体强：一条三年前的微博代表不了今天的舆论，
#: 而三年前的分析文章仍然可以说明争论的来路 —— 所以只有这一层收窄。
DISCUSSION_TIME_RANGE = "year"





# ------------------------------------------------------------------ 检索


async def _search_one(searcher: Searcher, retrieval: _Retrieval) -> SearchHit | SearchError:
    """单条检索，失败不抛而是把异常当返回值。

    并发时要的是「其他几条照常完成」，所以异常必须在协程内部收住；
    串行路径复用同一个函数，两条路径的容错口径就不会分叉。
    """
    try:
        return await searcher.search(
            retrieval.text,
            max_results=retrieval.limit,
            options=retrieval.options,
        )
    except SearchError as exc:
        log.warning(
            "agent.opinion_search_failed",
            query=retrieval.text,
            layer=retrieval.layer,
            error=str(exc)[:200],
        )
        return exc


def _plan_retrievals(items: list[schemas.OpinionQuery], core: str) -> list[_Retrieval]:
    """媒体层照模型给的查，讨论层用模板补两条。

    为什么要分层：模型规划的 query 没有「查哪个站」的概念，落到通用检索上就
    只会命中媒体与专栏。而「舆论」的定义里必须有一部分是普通人自己在说话。
    这一层只加两条、只在固定的 UGC 域名里查，成本可控（并发，不额外调模型），
    补不到也不阻断 —— 轨迹里能看到它到底是空还是被限制卡住。
    """
    media = [_Retrieval(text=item.query, layer="MEDIA", target=item.target) for item in items]
    if not core:
        return media
    discussion = [
        _Retrieval(
            text=template.format(core=core),
            layer="DISCUSSION",
            target="VOICE",
            options=SearchOptions(
                include_domains=DISCUSSION_DOMAINS,
                time_range=DISCUSSION_TIME_RANGE,
            ),
        )
        for template in DISCUSSION_QUERIES
    ]
    return [*media, *discussion]


def _merge_docs(
    docs: tuple[SearchDoc, ...],
    seen: dict[str, SearchDoc],
    skip: set[str],
    limit: int,
) -> tuple[list[dict[str, Any]], int]:
    """把一批结果并进 ``seen``，同时记下每一条的去留与原因。

    判定顺序就是优先级：上一轮已有 → 本轮重复 → 超出上限 → 采用。丢掉的原因
    必须写清楚，否则「明明搜到 6 条，材料池只多了 1 条」会变成一个无法解释的
    差额 —— 这三种原因的处理方式完全不同（补采要不要换词、上限要不要调）。
    """
    entries: list[dict[str, Any]] = []
    new_count = 0
    for rank, doc in enumerate(docs, 1):
        kind, rule = classify(doc.url, doc.source_label)
        entry: dict[str, Any] = {
            "rank": rank,
            "title": doc.title[:200],
            "url": doc.url,
            "domain": domain_of(doc.url),
            "source_kind": kind,
            "kind_rule": rule,
            "published_at": doc.published_at.isoformat() if doc.published_at else None,
            "kept": False,
            "drop_reason": None,
        }
        if doc.identity in skip:
            entry["drop_reason"] = "EXCLUDED_PREVIOUS_ROUND"
        elif doc.identity in seen:
            entry["drop_reason"] = "DUPLICATE"
        elif len(seen) >= limit:
            entry["drop_reason"] = "OVER_LIMIT"
        else:
            seen[doc.identity] = doc
            entry["kept"] = True
            new_count += 1
        entries.append(entry)
    return entries, new_count


async def _search_all(
    searcher: Searcher,
    retrievals: list[_Retrieval],
    *,
    limit: int = MAX_DOCS,
    exclude: set[str] | None = None,
) -> tuple[list[SearchDoc], list[_RoundTrace]]:
    """检索所有 query，按文档身份去重，并留下每一条 query 的取证记录。

    HTTP 型检索并发跑：一次展开 3~5 条 query，串行等待是这一环最大的空转
    （实测占总耗时 7~12 秒）。能不能并发由 ``searcher.concurrent_safe`` 说了算 ——
    模型端检索要在同一个 run 里占 ``call_seq``，并发会撞唯一索引。

    并发后仍**按 query 顺序合并**：``stored`` 的编号会被立场抽取按
    ``doc_index`` 引用，顺序随网络返回早晚漂移会让同一批材料的编号不可复现。
    轨迹同理按 ``seq`` 排序，不按完成时间。

    ``exclude`` 是上一轮已经拿到的文档身份：补采时不重复喂同一批材料，
    否则抽出来的立场只会和第一轮一模一样，白花一次分析。
    """
    skip = exclude or set()

    if searcher.concurrent_safe and len(retrievals) > 1:
        outcomes = list(await asyncio.gather(*(_search_one(searcher, r) for r in retrievals)))
    else:
        # 串行：模型端检索每次都要记一笔账，顺序还必须是确定的。
        outcomes = [await _search_one(searcher, retrieval) for retrieval in retrievals]

    seen: dict[str, SearchDoc] = {}
    failure: Exception | None = None
    traces: list[_RoundTrace] = []

    for seq, (retrieval, outcome) in enumerate(zip(retrievals, outcomes, strict=True), start=1):
        if isinstance(outcome, SearchError):
            failure = outcome
            traces.append(
                _RoundTrace(
                    seq=seq,
                    retrieval=retrieval,
                    provider=searcher.name,
                    status="ERROR",
                    options=retrieval.options.as_dict(),
                    error=str(outcome)[:500],
                )
            )
            continue

        entries, new_count = _merge_docs(outcome.docs, seen, skip, limit)
        traces.append(
            _RoundTrace(
                seq=seq,
                retrieval=retrieval,
                provider=outcome.provider,
                status="OK" if outcome.docs else "EMPTY",
                latency_ms=outcome.latency_ms,
                result_count=len(outcome.docs),
                new_count=new_count,
                # 以 provider 回传的为准：调用方以为的参数和真正下发的不一定一致。
                options=outcome.options.as_dict(),
                docs=entries,
            )
        )

    if not seen and failure is not None:
        # 一条都没成功：检索不可用，不是「这题没人讨论」。原样抛 → 重试。
        raise failure
    return list(seen.values()), traces


def _source_mix(stored: list[_Doc]) -> dict[str, int]:
    """材料池按来源类型的构成，顺序固定（``SOURCE_KINDS``）以便比对。"""
    counts = Counter(item.source_kind for item in stored)
    return {kind: counts[kind] for kind in SOURCE_KINDS if counts[kind]}


def _merge_mix(*parts: dict[str, int]) -> dict[str, int]:
    total: Counter[str] = Counter()
    for part in parts:
        total.update(part)
    return {kind: total[kind] for kind in SOURCE_KINDS if total[kind]}


async def _record_traces(
    task: TaskContext,
    run_id: UUID,
    *,
    round_no: int,
    traces: list[_RoundTrace],
) -> None:
    """把这一轮的检索记录写进 ``retrieval_traces``。

    写失败只记日志，不阻断展开：轨迹是诊断数据，它坏了不该让一次正常的
    展开跟着失败。反过来，如果为了它放弃整条链，等于用观测手段绑架业务。
    """
    if not traces:
        return
    try:
        async with WorkerSession() as session:
            for trace in traces:
                await session.execute(
                    pg_insert(RetrievalTrace)
                    .values(
                        workspace_id=task.workspace_id,
                        task_id=task.id,
                        run_id=run_id,
                        attempt=task.attempt,
                        round=round_no,
                        seq=trace.seq,
                        layer=trace.retrieval.layer,
                        query=trace.retrieval.text,
                        target=trace.retrieval.target,
                        provider=trace.provider,
                        options=trace.options,
                        status=trace.status,
                        latency_ms=trace.latency_ms,
                        result_count=trace.result_count,
                        new_count=trace.new_count,
                        docs=trace.docs,
                        error=trace.error,
                    )
                    .on_conflict_do_nothing(constraint="retrieval_traces_attempt_seq_key")
                )
            await session.commit()
    except Exception:
        log.exception("agent.trace_write_failed", task_id=str(task.id), round=round_no)


async def _persist_docs(task: TaskContext, docs: list[SearchDoc]) -> list[_Doc]:
    """材料落 ``external_events(SEARCH)``，返回带编号与 id 的列表。

    幂等打在 ``external_events_source_unique`` 上：同一条 URL 第二次进来
    ``ON CONFLICT DO NOTHING``，再查回既有行。重跑不会让材料翻倍。
    """
    stored: list[_Doc] = []
    async with WorkerSession() as session:
        for doc in docs:
            kind, _rule = classify(doc.url, doc.source_label)
            inserted = await session.scalar(
                pg_insert(ExternalEvent)
                .values(
                    workspace_id=task.workspace_id,
                    source_type=SourceType.SEARCH,
                    source_kind=kind,
                    external_id=doc.identity,
                    title=doc.title[:500],
                    summary=doc.snippet,
                    url=doc.url,
                    source_published_at=doc.published_at,
                    raw_payload={
                        **doc.raw,
                        "source_label": doc.source_label,
                        "source_kind_rule": _rule,
                    },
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
            stored.append(_Doc(index=len(stored) + 1, doc=doc, event_id=inserted, source_kind=kind))
        await session.commit()
    return stored


# ------------------------------------------------------------------ 立场


def _validate_stances(raw: schemas.StanceSet, stored: list[_Doc]) -> tuple[list[Stance], int]:
    """引文机检：``quote`` 必须是材料片段的子串，否则丢弃。

    没有模型参与，所以可复现。这一条挡的是「模型假装材料里有人这么说」——
    放宽到「意思相近」，等于把这件事交给另一个模型去判，而它恰好最容易被
    相似的措辞骗过。
    """
    by_index = {item.index: item for item in stored}
    accepted: list[Stance] = []
    rejected = 0

    for item in raw.stances:
        target = by_index.get(item.doc_index)
        if target is None:
            rejected += 1
            continue

        quote = squash(item.quote)
        if not quote or quote not in squash(target.doc.snippet):
            rejected += 1
            continue

        accepted.append(
            Stance(
                event_id=target.event_id,
                label=item.label.strip()[:40],
                camp=item.camp,
                claim=item.claim.strip()[:240],
                audience=item.audience.strip()[:120],
                # 存原文里那一段（保留大小写与标点），不是 squash 之后的版本。
                quote=item.quote.strip()[:400],
            )
        )

    return accepted, rejected


async def _supplement(
    task: TaskContext,
    run_id: UUID,
    searcher: Searcher,
    seed_text: str,
    stances: list[Stance],
    missing: list[str],
    *,
    known: set[str],
) -> _Supplement:
    """针对缺失阵营补采一轮，返回新增的立场（不合并，由调用方合并）。

    只有**一次**模型调用：从新材料里抽立场。查询由模板生成 —— 缺口是确定的，
    措辞有没有覆盖到也是确定的，再让模型规划一遍只是多等 4~5 秒。
    ``known`` 里的文档不重复喂，抽立场时只给补采到的材料，所以 ``doc_index``
    天然从 1 开始，不需要换算。
    """
    queries = _supplement_queries(seed_text, missing)
    if not queries:
        return _Supplement(missing_before=tuple(missing))

    try:
        docs, traces = await _search_all(
            searcher,
            [_Retrieval(text=query, layer="SUPPLEMENT") for query in queries],
            limit=MAX_SUPPLEMENT_DOCS,
            exclude=known,
        )
        await _record_traces(task, run_id, round_no=1, traces=traces)
    except SearchError as exc:
        # 第一轮已经拿到了材料，补采整体失败不该把整个任务判死 ——
        # 缺阵营是「信息不足」，不是「这一题不能做」。留在案，不重试。
        log.warning("agent.opinion_supplement_failed", error=str(exc)[:200])
        return _Supplement(queries=tuple(queries), missing_before=tuple(missing))

    if not docs:
        # 补不到新东西不是错误：说明这些声音在公开语料里确实稀薄。
        # 缺口由调用方原样记进 brief，不在这里造数据。
        log.info("agent.opinion_supplement_empty", queries=list(queries))
        return _Supplement(queries=tuple(queries), missing_before=tuple(missing))

    stored = await _persist_docs(task, docs)
    if not stored:
        return _Supplement(queries=tuple(queries), missing_before=tuple(missing))

    stance_step = await runtime.begin_step(run_id)
    raw = await runtime.call_structured(
        run_id,
        purpose=LlmPurpose.ANALYZE,
        step_no=stance_step,
        system=SYSTEM_STANCES_SUPPLEMENT,
        prompt=_stance_prompt(seed_text, stored),
        schema=schemas.StanceSet,
        shape=schemas.STANCE_SET_SHAPE,
        max_output_tokens=MAX_OUTPUT_TOKENS_STANCES,
    )
    accepted, rejected = _validate_stances(raw, stored)
    merged, duplicates = _merge_stances(stances, accepted)

    log.info(
        "agent.opinion_supplement",
        queries=list(queries),
        missing=list(missing),
        docs=len(stored),
        new_stances=len(accepted),
        duplicate_stances=duplicates,
        dropped_stances=rejected,
    )
    return _Supplement(
        queries=tuple(queries),
        docs=len(stored),
        source_mix=_source_mix(stored),
        stances=tuple(merged[len(stances) :]),
        dropped_stances=rejected,
        duplicate_stances=duplicates,
        missing_before=tuple(missing),
    )




async def _persist_stances(task: TaskContext, stances: list[Stance]) -> list[UUID]:
    """立场落库，返回与 ``stances`` 一一对应的 id。

    同一篇材料上的同一个标签由唯一索引吸收（重跑 upsert），所以返回的 id
    可能重复 —— 调用方按位置取值即可，写关联时再去重。
    """
    ids: list[UUID] = []
    async with WorkerSession() as session:
        for item in stances:
            stmt = pg_insert(OpinionStance).values(
                workspace_id=task.workspace_id,
                seed_task_id=task.id,
                event_id=item.event_id,
                label=item.label,
                camp=item.camp,
                claim=item.claim,
                audience=item.audience,
                quote=item.quote,
            )
            row_id = await session.scalar(
                stmt.on_conflict_do_update(
                    index_elements=["seed_task_id", "event_id", "label"],
                    set_={
                        "camp": stmt.excluded.camp,
                        "claim": stmt.excluded.claim,
                        "audience": stmt.excluded.audience,
                        "quote": stmt.excluded.quote,
                    },
                ).returning(OpinionStance.id)
            )
            if row_id is None:
                # ON CONFLICT DO UPDATE 必然返回行；真没有说明表结构或权限被改过，
                # 不是「这次模型发挥不好」，交给 worker 重试并留下清楚的错误。
                raise RuntimeError(f"立场落库没有返回 id：{item.label!r}")
            ids.append(row_id)
        await session.commit()
    return ids


def _ground(
    result: schemas.GroundedCandidates, stances: list[Stance]
) -> tuple[list[_Grounded], int]:
    """只保留引用了真实立场的候选；引用为空或全部越界的直接丢掉。

    这是「禁止模型先验」的落地点：模型想不出切面时，唯一的选择是从立场池里找。
    """
    kept: list[_Grounded] = []
    dropped = 0
    for candidate in result.candidates:
        indexes = tuple(
            dict.fromkeys(index for index in candidate.stance_indexes if 1 <= index <= len(stances))
        )
        if not indexes:
            dropped += 1
            continue
        kept.append(_Grounded(candidate=candidate, indexes=indexes))
    return kept, dropped


# ------------------------------------------------------------------ 落库


async def _persist(
    task: TaskContext,
    grounded: list[_Grounded],
    stances: list[Stance],
    stance_ids: list[UUID],
    seed_event_id: UUID | None,
    run_id: UUID,
    *,
    provider: str,
    doc_count: int,
    source_mix: dict[str, int],
    supplement: _Supplement,
) -> list[UUID]:
    """候选与它的立场引用一起写入。

    不写 ``primary_event_id``：那是深入之后确定的主证据，
    ``topics_one_per_primary_event`` 是唯一索引，展开阶段占它会让一个事件
    只能展开一个选题 —— 与这一步的目的直接冲突。
    """
    async with WorkerSession() as session:
        rows: list[Topic] = []
        links: list[tuple[Topic, tuple[int, ...]]] = []

        for item in grounded:
            candidate = item.candidate
            cited = [stances[index - 1] for index in item.indexes]
            topic = Topic(
                workspace_id=task.workspace_id,
                seed_task_id=task.id,
                seed_event_id=seed_event_id,
                title=candidate.title[:500],
                description=f"{candidate.angle}｜{candidate.audience}",
                status=TopicStatus.CANDIDATE,
                brief={
                    "stage": "EXPANDED",
                    "angle": candidate.angle,
                    "audience": candidate.audience,
                    "thesis": candidate.thesis,
                    "why_now": candidate.why_now,
                    # 前端要展示「这个切面建立在什么之上」，所以留一份精简副本；
                    # 完整证据（quote + 出处）在 opinion_stances 里。
                    "stances": [
                        {
                            "label": stance.label,
                            "camp": stance.camp,
                            "claim": stance.claim,
                            "audience": stance.audience,
                        }
                        for stance in cited
                    ],
                    "opinion": {"checked": False},
                    "seed_grounded": True,
                    "sources": {
                        "provider": provider,
                        "doc_count": doc_count,
                        "stance_count": len(stances),
                        # 「这些立场是谁说的」：全 MEDIA 时 camp_counts 只是
                        # 几篇文章站哪边，不是多少人站哪边。
                        "source_mix": source_mix,
                        # 补采留痕：补了几轮、补了什么、补完还缺什么。
                        # 缺口的最终结论在 check_opinion 的 coverage 里再算一遍
                        # （那里读的是库里全部立场，含补采新增的）。
                        "supplement": {
                            "rounds": 1 if supplement.ran else 0,
                            "queries": list(supplement.queries),
                            "new_docs": supplement.docs,
                            "new_stances": len(supplement.stances),
                            "duplicate_stances": supplement.duplicate_stances,
                            "missing_before": list(supplement.missing_before),
                            "missing_after": list(supplement.missing_after),
                        },
                    },
                    "run_id": str(run_id),
                },
            )
            session.add(topic)
            rows.append(topic)
            links.append((topic, item.indexes))

        await session.flush()

        stance_rows: list[dict[str, Any]] = []
        for topic, indexes in links:
            seen_ids: set[UUID] = set()
            for position, index in enumerate(indexes):
                stance_id = stance_ids[index - 1]
                if stance_id in seen_ids:
                    continue
                seen_ids.add(stance_id)
                stance_rows.append(
                    {
                        "workspace_id": task.workspace_id,
                        "topic_id": topic.id,
                        "stance_id": stance_id,
                        # 第一个引用是主立场：写作时需要知道「这篇主要回应的
                        # 是哪种声音」，其余是支撑。
                        "is_primary": position == 0,
                    }
                )
        if stance_rows:
            await session.execute(pg_insert(TopicStance).values(stance_rows))

        await session.commit()
        return [row.id for row in rows]


async def _enqueue_opinion_check(task: TaskContext) -> UUID | None:
    """把舆论检测排进队列。``dedup_key`` 让展开重跑不会排第二遍。"""
    async with WorkerSession() as session:
        created = await create_task(
            session,
            workspace_id=task.workspace_id,
            created_by=task.created_by,
            payload=TaskCreate(
                task_type="check_opinion",
                input={"seed_task_id": str(task.id)},
                assigned_agent="opinion",
                priority=task.priority,
                dedup_key=f"{task.id}:opinion",
            ),
        )
    return created.id


# ------------------------------------------------------------------ 取数


async def _resolve_seed(task: TaskContext, seed_type: str) -> tuple[str, UUID | None]:
    """把「事件」或「方向」统一成一段种子文本。

    事件型要回查库：既确认它存在，也确认它属于本租户 —— worker 是 BYPASSRLS，
    写错 workspace_id 不会被策略挡住。方向型不需要回查，文本就是全部输入。
    """
    if seed_type == "event":
        raw = task.input.get("event_id")
        if not raw:
            raise NonRetryableError("seed_type=event 需要 input.event_id", code="MISSING_EVENT_ID")
        event_id = UUID(str(raw))

        async with WorkerSession() as session:
            event = await session.scalar(
                select(ExternalEvent).where(
                    ExternalEvent.id == event_id,
                    ExternalEvent.workspace_id == task.workspace_id,
                )
            )
        if event is None:
            raise NonRetryableError(
                f"事件不存在或不属于当前工作区: {event_id}", code="EVENT_NOT_FOUND"
            )

        lines = [f"事件：{event.title}"]
        if event.summary:
            lines.append(f"摘要：{event.summary}")
        if event.url:
            lines.append(f"来源：{event.url}")
        return "\n".join(lines), event.id

    direction = str(task.input.get("direction") or "").strip()
    if not direction:
        raise NonRetryableError(
            "seed_type=direction 需要 input.direction", code="MISSING_DIRECTION"
        )
    return f"方向：{direction}", None


async def _existing_topics(task: TaskContext) -> list[UUID]:
    async with WorkerSession() as session:
        rows = (
            await session.execute(
                select(Topic.id)
                .where(
                    Topic.workspace_id == task.workspace_id,
                    Topic.seed_task_id == task.id,
                )
                .order_by(Topic.created_at)
            )
        ).scalars()
        return list(rows)


async def _active_strategy_config(workspace_id: UUID) -> dict[str, Any] | None:
    """当前生效战略的配置。

    直接 JOIN ``strategy_versions`` 而不是走 ``Strategy.current_version``
    关系：异步会话里访问未 eager load 的关系会抛 ``MissingGreenlet``。
    """
    async with WorkerSession() as session:
        row = (
            await session.execute(
                select(StrategyVersion.strategy_config)
                .join(Strategy, Strategy.id == StrategyVersion.strategy_id)
                .where(
                    Strategy.workspace_id == workspace_id,
                    Strategy.status == StrategyStatus.ACTIVE,
                    StrategyVersion.version_number == Strategy.current_version_number,
                )
                .limit(1)
            )
        ).first()

    if row is None:
        # 没有战略不是错误：候选仍然成立，只是相关度打分没有依据。
        return None
    return dict(row[0] or {})




def _clamp(raw: int) -> int:
    return max(MIN_COUNT, min(MAX_COUNT, raw))


def _max_cost(task: TaskContext) -> Decimal:
    raw = task.input.get("max_cost")
    return Decimal(str(raw)) if raw is not None else Decimal("0.9")


__all__ = ["AGENT_NAME"]
