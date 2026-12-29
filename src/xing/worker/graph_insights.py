"""B 泳道洞察/知识/记忆单发图的 worker handler（C2）。

统一模式：既有 helper 准备输入 → ``invoke_graph`` → 既有校验/落库 helper 应用。
``get_handler`` 现在图优先，这些 handler 是 ``mine_signals`` / ``generate_ideas`` /
``extract_atoms`` 等 task_type 的唯一执行路径。
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import select

from xing.core.errors import ApiError, NonRetryableError
from xing.db.worker import WorkerSession, bind_worker_tenant
from xing.graphs.atom_extractor import AGENT_NAME as ATOM_AGENT
from xing.graphs.atom_extractor import GRAPH as ATOM_GRAPH
from xing.graphs.daily_digest import AGENT_NAME as DIGEST_AGENT
from xing.graphs.daily_digest import GRAPH as DIGEST_GRAPH
from xing.graphs.memory_extractor import AGENT_NAME as MEMORY_AGENT
from xing.graphs.memory_extractor import GRAPH as MEMORY_GRAPH
from xing.graphs.runtime import invoke_graph
from xing.graphs.voice import AGENT_NAME as VOICE_AGENT
from xing.graphs.voice import GRAPH as VOICE_GRAPH
from xing.knowledge import extractor as legacy_atoms
from xing.knowledge.embedding import embed_texts_batched
from xing.llm import direct
from xing.models.voice import CreatorVoice, CreatorVoiceVersion, StyleExemplar
from xing.schemas.digest import DigestDraft
from xing.schemas.knowledge import AtomBatch
from xing.schemas.memory import MemoryBatch, MemoryCreate
from xing.schemas.voice import VoiceRules
from xing.services import digest_service, memory_service, voice_service
from xing.worker.context import TaskContext
from xing.worker.handlers import graph_handler

log = structlog.get_logger(__name__)


@graph_handler("extract_atoms")
async def handle_extract_atoms(task: TaskContext) -> dict[str, Any]:
    raw_asset = task.input.get("asset_id")
    if raw_asset:
        try:
            asset_id = UUID(str(raw_asset))
        except ValueError as exc:
            raise NonRetryableError("asset_id 不是 UUID", code="INVALID_INPUT") from exc
        filename, title, body, source_grade = await legacy_atoms._load_asset_source(
            asset_id, task.workspace_id
        )
        display = str(title or filename or asset_id)
        truncated = len(body) > legacy_atoms.MAX_INPUT_CHARS
        header = f"标题：{display}\n\n导入资料正文" + (
            f"（前 {legacy_atoms.MAX_INPUT_CHARS} 字）" if truncated else ""
        )
        out = await invoke_graph(
            ATOM_GRAPH,
            task,
            agent_name=ATOM_AGENT,
            input={"header": header, "body": body[: legacy_atoms.MAX_INPUT_CHARS]},
            goal=f"提取导入资料原子：{display[:80]}（asset）",
            max_steps=2,
            max_cost=legacy_atoms.MAX_COST,
        )
        batch = AtomBatch.model_validate(out["batch"])
        legacy_batch = [
            legacy_atoms.Atom(kind=item.kind, statement=item.statement, quote=item.quote)
            for item in batch.atoms
        ]
        kept, discarded, over_cap = legacy_atoms.verify_atoms(
            body, legacy_batch, max_atoms=legacy_atoms.MAX_ATOMS_PER_ASSET
        )
        await legacy_atoms._store_asset_atoms(
            workspace_id=task.workspace_id,
            asset_id=asset_id,
            run_id=UUID(str(out["run_id"])),
            atoms=kept,
            discarded=discarded,
            over_cap=over_cap,
            truncated=truncated,
            source_grade=source_grade,
        )
        return {
            "asset_id": str(asset_id),
            "count": len(kept),
            "discarded": discarded,
            "over_cap": over_cap,
            "truncated": truncated,
        }
    raw_id = task.input.get("content_id")
    if not raw_id:
        raise NonRetryableError("extract_atoms 需要 input.content_id", code="INVALID_INPUT")
    content_id = UUID(str(raw_id))
    title, version, body = await legacy_atoms._load_source(content_id, task.workspace_id)
    truncated = len(body) > legacy_atoms.MAX_INPUT_CHARS
    header = f"标题：{title}\n\n正文（第 {version} 版" + (
        f"，前 {legacy_atoms.MAX_INPUT_CHARS} 字）" if truncated else "）"
    )
    out = await invoke_graph(
        ATOM_GRAPH,
        task,
        agent_name=ATOM_AGENT,
        input={"header": header, "body": body[: legacy_atoms.MAX_INPUT_CHARS]},
        goal=f"提取原子：{title[:80] or content_id}（v{version}）",
        max_steps=2,
        max_cost=legacy_atoms.MAX_COST,
    )
    batch = AtomBatch.model_validate(out["batch"])
    legacy_batch = [
        legacy_atoms.Atom(kind=item.kind, statement=item.statement, quote=item.quote)
        for item in batch.atoms
    ]
    kept, discarded, over_cap = legacy_atoms.verify_atoms(body, legacy_batch)
    await legacy_atoms._store(
        workspace_id=task.workspace_id,
        content_id=content_id,
        version=version,
        run_id=UUID(str(out["run_id"])),
        atoms=kept,
        discarded=discarded,
        over_cap=over_cap,
        truncated=truncated,
    )
    return {
        "content_id": str(content_id),
        "version": version,
        "count": len(kept),
        "discarded": discarded,
        "over_cap": over_cap,
        "truncated": truncated,
    }


@graph_handler("build_daily_digest")
async def handle_build_daily_digest(task: TaskContext) -> dict[str, Any]:
    raw_user, raw_day = task.input.get("user_id"), task.input.get("day")
    if not raw_user or not raw_day:
        raise NonRetryableError("缺少 user_id 或 day", code="INVALID_INPUT")
    try:
        user_id = UUID(str(raw_user))
        day = date.fromisoformat(str(raw_day))
    except ValueError as exc:
        raise NonRetryableError(f"非法输入: {exc}", code="INVALID_INPUT") from exc
    tz_name = str(task.input.get("timezone") or "Asia/Shanghai")
    async with WorkerSession() as session:
        lines = await digest_service.summary_input(
            session, workspace_id=task.workspace_id, user_id=user_id, day=day, tz_name=tz_name
        )
    summary_override: str | None = None
    loops_override: list[str] | None = None
    if lines:
        out = await invoke_graph(
            DIGEST_GRAPH,
            task,
            agent_name=DIGEST_AGENT,
            input={"events": "\n".join(lines)},
            goal=f"生成 {day.isoformat()} 的工作摘要",
            max_steps=1,
            max_cost=Decimal("0.2"),
        )
        draft = DigestDraft.model_validate(out["draft"])
        summary_override, loops_override = draft.summary_md, draft.open_loops
    async with WorkerSession() as session:
        digest = await digest_service.build_for_user(
            session,
            workspace_id=task.workspace_id,
            user_id=user_id,
            day=day,
            tz_name=tz_name,
            summary_override=summary_override,
            open_loops_override=loops_override,
        )
    async with WorkerSession() as session:
        await memory_service.enqueue_extraction(
            session, workspace_id=task.workspace_id, user_id=user_id, day=day, tz_name=tz_name
        )
    return {
        "digest_id": str(digest.id),
        "day": digest.digest_date.isoformat(),
        "event_count": digest.event_count,
    }


@graph_handler("extract_memories")
async def handle_extract_memories(task: TaskContext) -> dict[str, Any]:
    raw_user, raw_day = task.input.get("user_id"), task.input.get("day")
    if not raw_user or not raw_day:
        raise NonRetryableError("缺少 user_id 或 day", code="INVALID_INPUT")
    try:
        user_id = UUID(str(raw_user))
        day = date.fromisoformat(str(raw_day))
    except ValueError as exc:
        raise NonRetryableError(f"非法输入: {exc}", code="INVALID_INPUT") from exc
    tz_name = str(task.input.get("timezone") or "Asia/Shanghai")
    async with WorkerSession() as session:
        lines = await memory_service.extraction_input(
            session, workspace_id=task.workspace_id, user_id=user_id, day=day, tz_name=tz_name
        )
    llm_items: list[MemoryCreate] = []
    if lines:
        out = await invoke_graph(
            MEMORY_GRAPH,
            task,
            agent_name=MEMORY_AGENT,
            input={"events": "\n".join(lines)},
            goal="从活动账本抽取长期记忆",
            max_steps=1,
            max_cost=Decimal("0.2"),
        )
        batch = MemoryBatch.model_validate(out["batch"])
        llm_items = [
            MemoryCreate(
                scope="USER",
                kind=item.kind,
                title=item.title[:200],
                content=item.content[:4000],
                importance=item.importance,
                confidence=item.confidence,
            )
            for item in batch.items
            if item.content.strip()
        ]
    async with WorkerSession() as session:
        written = await memory_service.extract_from_events(
            session,
            workspace_id=task.workspace_id,
            user_id=user_id,
            day=day,
            tz_name=tz_name,
            llm_items=llm_items,
        )
    return {"written": written, "day": day.isoformat()}


@graph_handler("derive_voice")
async def handle_derive_voice(task: TaskContext) -> dict[str, Any]:
    kind = str(task.input.get("kind") or "BODY")
    content_type = str(task.input.get("content_type") or voice_service.GENERAL)
    async with WorkerSession() as session:
        learnable = await voice_service.pending_events(
            session,
            workspace_id=task.workspace_id,
            origins=voice_service.LEARNABLE_ORIGINS,
            edit_types=("VOICE", "TONE"),
        )
        existing = await voice_service.get_voice(
            session,
            workspace_id=task.workspace_id,
            kind=kind,
            content_type=content_type,
        )
        # 规则归纳必须看作者原文：只给统计数字和修改对，模型只能产出
        # 「短句、口语、有洞察力」这类无法说明也改不动的评价词。
        samples_text = ""
        if kind == "BODY":
            bodies = await voice_service.sample_texts(
                session, workspace_id=task.workspace_id, content_type=content_type
            )
            excerpts = [
                f"—— 原文 {index} ——\n{body[:1200]}"
                for index, body in enumerate(bodies[:4], start=1)
            ]
            samples_text = "\n\n".join(excerpts)
    rules: dict[str, Any] | None = None
    # 首次建档案时用原文归纳一版基础规则；之后只有出现新的人工反馈才再调模型，
    # 避免每 10 分钟导入合并窗口重跑一次归纳、产出互相打架的规则。
    should_induce = kind == "BODY" and (
        bool(learnable) or existing is None or existing.current_version_number <= 0
    )
    if should_induce:
        lines = "\n".join(
            f"{index}. [{item.signal}] {(item.before_text or '').strip()} → "
            f"{(item.after_text or '').strip()}"
            for index, item in enumerate(learnable[: _VOICE_MAX_FEEDBACK_PAIRS], start=1)
        )
        try:
            out = await invoke_graph(
                VOICE_GRAPH,
                task,
                agent_name=VOICE_AGENT,
                input={
                    "samples": samples_text or "（无原文片段）",
                    "fingerprint": "（见原文片段；统计数字只作诊断，不要抄进规则）",
                    "events": lines,
                },
                goal="归纳创作者表达规则",
                max_steps=2,
                max_cost=Decimal("0.2"),
            )
            voice_rules = VoiceRules.model_validate(out["rules"])
            rules = {
                "tone": voice_rules.tone.strip(),
                "habits": [item.strip() for item in voice_rules.habits if item.strip()],
                "banned": [item.strip() for item in voice_rules.banned if item.strip()],
                "avoid_patterns": [
                    item.strip() for item in voice_rules.avoid_patterns if item.strip()
                ],
            }
        except Exception as exc:  # noqa: BLE001 - 归纳失败不挡档案重算
            log.warning("graph.voice_rules_failed", error=str(exc)[:200])
    async with WorkerSession() as session:
        rebuilt = await voice_service.rebuild(
            session,
            workspace_id=task.workspace_id,
            kind=kind,
            content_type=content_type,
            rules=rules,
            consumed_event_ids=[item.id for item in learnable],
        )
    await _voice_embed_exemplars(task, kind=kind, content_type=content_type)
    if kind == "BODY":
        try:
            async with WorkerSession() as session:
                await voice_service.rebuild(
                    session,
                    workspace_id=task.workspace_id,
                    kind="TITLE",
                    content_type=content_type,
                )
        except ApiError as exc:
            if exc.code != "VOICE_NO_TITLE_SAMPLES":
                log.warning("voice.title_rebuild_skipped", code=exc.code)
        except Exception as exc:  # noqa: BLE001
            log.warning("voice.title_rebuild_failed", error=str(exc)[:200])
    return {**rebuilt, "consumed_events": len(learnable)}


# ---------------------------------------------------------------- voice helper
# 旧 ``agents/voice.py`` 已删；图 handler 仍用这两处（原样搬过来）。

_VOICE_MAX_FEEDBACK_PAIRS = 20


async def _voice_embed_exemplars(
    task: TaskContext, *, kind: str, content_type: str
) -> None:
    """给当前版本的范文补 embedding。失败不影响档案，只留 NULL 等下次。"""
    with bind_worker_tenant(workspace_id=task.workspace_id, user_id=task.created_by):
        async with WorkerSession() as session:
            voice = await session.scalar(
                select(CreatorVoice).where(
                    CreatorVoice.workspace_id == task.workspace_id,
                    CreatorVoice.kind == kind,
                    CreatorVoice.content_type == content_type,
                )
            )
            if voice is None:
                return
            version = await session.scalar(
                select(CreatorVoiceVersion).where(
                    CreatorVoiceVersion.voice_id == voice.id,
                    CreatorVoiceVersion.version_number == voice.current_version_number,
                )
            )
            if version is None:
                return
            rows = list(
                (
                    await session.execute(
                        select(StyleExemplar).where(
                            StyleExemplar.version_id == version.id,
                            StyleExemplar.embedding.is_(None),
                        )
                    )
                ).scalars()
            )
            if not rows:
                return

            run_id = await direct.start_run(
                direct.RunSpec(
                    workspace_id=task.workspace_id,
                    agent_name="voice_embedder",
                    goal=f"向量化 {len(rows)} 段范文（task {task.id}）",
                    # 副 run 不占用主 run 的 (task_id, attempt) 唯一键。向量化是
                    # derive_voice 的附带步骤，不能因为主流程已经开过 run 就插不进去。
                    task_id=None,
                    attempt=1,
                    max_cost=Decimal("0.2"),
                )
            )
            try:
                vectors = await embed_texts_batched(run_id, [row.text for row in rows])
                for row, vector in zip(rows, vectors, strict=True):
                    row.embedding = vector
                await session.flush()
                await direct.finish_run(
                    run_id,
                    output={
                        "exemplars": len(rows),
                        "dimensions": len(vectors[0]) if vectors else 0,
                    },
                )
            except Exception as exc:  # noqa: BLE001 —— 向量化失败不挡档案
                await session.rollback()
                await direct.close_run_safely(run_id, exc)
                log.warning(
                    "voice.exemplar_embedding_failed",
                    kind=kind,
                    content_type=content_type,
                    error=str(exc)[:200],
                )
