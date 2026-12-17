"""Code-side Tool handlers.

The database ToolVersion.handler_key points at one of these keys. It never
contains an import path supplied by a user, and the gateway never evaluates
strings. Adding a Tool means adding code, a registry seed and tests.
"""

from __future__ import annotations

import re
import statistics
from collections import Counter
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import jieba
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.db.worker import WorkerSession
from xing.factcheck.checker import check_facts, iter_output_text
from xing.models.content import Content, ContentVersion
from xing.models.knowledge import KnowledgeItem
from xing.retrieval.service import search as retrieval_search

ToolHandler = Callable[[UUID, dict[str, Any]], Awaitable[dict[str, Any]]]

_HANDLERS: dict[str, ToolHandler] = {}

#: 多资产证据读取的总字符预算。20 篇时单篇约 4000 字，10 篇时约 8000 字。
_EVIDENCE_TOTAL_CHARS = 80_000
_EVIDENCE_MIN_PER_ASSET = 2_000


def tool_handler(handler_key: str) -> Callable[[ToolHandler], ToolHandler]:
    def register(fn: ToolHandler) -> ToolHandler:
        if handler_key in _HANDLERS:
            raise RuntimeError(f"tool handler 已注册: {handler_key}")
        _HANDLERS[handler_key] = fn
        return fn

    return register


def get_tool_handler(handler_key: str) -> ToolHandler | None:
    return _HANDLERS.get(handler_key)


@tool_handler("xing.tools.format:markdown")
async def format_markdown(_workspace_id: UUID, payload: dict[str, Any]) -> dict[str, Any]:
    text = str(payload["text"]).replace("\r\n", "\n").strip()
    # Unwrap a single outer fenced block. Do not strip inner fences: they may be
    # part of the content (code examples), and losing them changes the draft.
    fenced = re.fullmatch(r"```(?:[^\n]*)\n(.*)\n```", text, flags=re.DOTALL)
    if fenced:
        text = fenced.group(1).strip()
    return {"markdown": text}


@tool_handler("xing.tools.content:read")
async def read_content(workspace_id: UUID, payload: dict[str, Any]) -> dict[str, Any]:
    try:
        asset_id = UUID(str(payload["asset_id"]))
    except (TypeError, ValueError) as exc:
        raise ValueError("asset_id 不是合法 UUID") from exc

    async with WorkerSession() as session:
        content = await session.scalar(
            select(Content).where(
                Content.id == asset_id,
                Content.workspace_id == workspace_id,
                Content.deleted_at.is_(None),
            )
        )
        if content is None:
            raise ValueError("内容不存在或不属于当前工作区")
        version = await session.scalar(
            select(ContentVersion)
            .where(
                ContentVersion.content_id == content.id,
                ContentVersion.workspace_id == workspace_id,
            )
            .order_by(ContentVersion.version_number.desc())
            .limit(1)
        )
        if version is None:
            raise ValueError("内容还没有正文版本")
        return {
            "id": str(content.id),
            "title": content.title,
            "asset_type": content.asset_type,
            "version": version.version_number,
            "body": version.body,
            "metadata": version.extra_metadata or {},
        }


@tool_handler("xing.tools.style:slop_scan")
async def scan_style_slop(_workspace_id: UUID, payload: dict[str, Any]) -> dict[str, Any]:
    """Scan text for explainable Chinese AI-style signals.

    The tool deliberately reads the body passed by the previous step rather than
    the database, so it can also be reused later on generated text before it is
    persisted as an asset.
    """
    from xing.style.slop import scan

    body = str(payload["body"])
    title = payload.get("title")
    return {
        "title": title if isinstance(title, str) else None,
        "body": body,
        "slop_scan": scan(body),
    }


__all__ = [
    "ToolHandler",
    "get_tool_handler",
    "tool_handler",
]


@tool_handler("xing.tools.style:measure")
async def measure_style(workspace_id: UUID, payload: dict[str, Any]) -> dict[str, Any]:
    asset_ids = payload.get("asset_ids", [])
    if not isinstance(asset_ids, list) or not asset_ids:
        raise ValueError("asset_ids 至少需要一篇内容")
    ids = []
    for raw in asset_ids:
        try:
            ids.append(UUID(str(raw)))
        except (TypeError, ValueError) as exc:
            raise ValueError("asset_ids 里有非法 UUID") from exc

    bodies: list[str] = []
    async with WorkerSession() as session:
        for asset_id in ids:
            content = await session.scalar(
                select(Content).where(
                    Content.id == asset_id,
                    Content.workspace_id == workspace_id,
                    Content.deleted_at.is_(None),
                )
            )
            if content is None:
                continue
            version = await session.scalar(
                select(ContentVersion)
                .where(
                    ContentVersion.content_id == content.id,
                    ContentVersion.workspace_id == workspace_id,
                )
                .order_by(ContentVersion.version_number.desc())
                .limit(1)
            )
            if version is not None and version.body.strip():
                bodies.append(version.body)

    if not bodies:
        raise ValueError("没有可分析的正文字段")

    text = "\n\n".join(bodies)
    paragraphs = [part.strip() for part in re.split(r"\n\s*\n", text) if part.strip()]
    sentences = [
        part.strip()
        for part in re.split(r"(?<=[。！？!?；;])\s*|\n+", text)
        if len(part.strip()) >= 2
    ]
    sentence_lengths = [len(item) for item in sentences] or [0]
    avg_sentence = sum(sentence_lengths) / len(sentence_lengths)
    std_sentence = statistics.pstdev(sentence_lengths) if len(sentence_lengths) > 1 else 0.0
    questions = sum(item.endswith(("？", "?")) for item in sentences)
    exclamations = sum(item.endswith(("！", "!")) for item in sentences)
    first_person = len(re.findall(r"我|我们|I\b|my\b", text, flags=re.IGNORECASE))

    stop = {
        "的", "了", "是", "在", "和", "与", "就", "都", "而", "及", "或",
        "一个", "我们", "你们", "他们", "这个", "那个", "可以", "不是", "没有",
        "the", "and", "for", "with", "that", "this", "you", "are",
    }
    terms: Counter[str] = Counter()
    for raw in jieba.cut(text, cut_all=False):
        term = raw.strip()
        if not term or term in stop:
            continue
        if not (re.search(r"[\u4e00-\u9fff]", term) or term.isascii()):
            continue
        if len(term) < 2:
            continue
        terms[term] += 1
    top_terms = [{"term": term, "count": count} for term, count in terms.most_common(10)]

    traits: list[str] = []
    if avg_sentence >= 35:
        traits.append("长句居多")
    elif avg_sentence <= 18:
        traits.append("短句密集")
    if questions / max(1, len(sentences)) >= 0.15:
        traits.append("常用提问推进")
    if first_person / max(1, len(sentences)) >= 0.3:
        traits.append("第一人称明显")
    if exclamations / max(1, len(sentences)) >= 0.1:
        traits.append("语气外放")
    if not traits:
        traits.append("句长和语气相对平衡")

    sample_count = len(bodies)
    return {
        "sample_count": sample_count,
        "confidence": round(min(1.0, sample_count / 5), 2),
        "metrics": {
            "char_count": len(text),
            "sentence_count": len(sentences),
            "avg_sentence_chars": round(avg_sentence, 2),
            "sentence_length_std": round(std_sentence, 2),
            "paragraph_count": len(paragraphs),
            "avg_paragraph_chars": round(
                sum(len(item) for item in paragraphs) / max(1, len(paragraphs)), 2
            ),
            "first_person_rate": round(first_person / max(1, len(sentences)), 3),
            "question_rate": round(questions / max(1, len(sentences)), 3),
            "exclamation_rate": round(exclamations / max(1, len(sentences)), 3),
        },
        "top_terms": top_terms,
        "traits": traits,
    }


@tool_handler("xing.tools.retrieval:search")
async def retrieval_tool(workspace_id: UUID, payload: dict[str, Any]) -> dict[str, Any]:
    query = str(payload.get("query", "")).strip()
    if not query:
        raise ValueError("query 不能为空")
    k = int(payload.get("k", 8))
    async with WorkerSession() as session:
        hits = await retrieval_search(
            session,
            workspace_id=workspace_id,
            query=query,
            k=k,
        )
    return {
        "hits": [
            {
                "chunk_id": str(hit.chunk_id),
                "score": round(float(hit.score), 6),
                "content": hit.content,
                "item_title": hit.item_title,
                "source_asset_id": str(hit.source_asset_id) if hit.source_asset_id else None,
            }
            for hit in hits
        ]
    }


@tool_handler("xing.tools.evidence:read")
async def read_evidence(workspace_id: UUID, payload: dict[str, Any]) -> dict[str, Any]:
    try:
        asset_id = UUID(str(payload["asset_id"]))
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("asset_id 不是合法 UUID") from exc
    max_body_chars = _max_body_chars(payload)
    async with WorkerSession() as session:
        return await _evidence_for_asset(
            session,
            workspace_id=workspace_id,
            asset_id=asset_id,
            max_body_chars=max_body_chars,
        )


@tool_handler("xing.tools.evidence:read_many")
async def read_evidence_many(workspace_id: UUID, payload: dict[str, Any]) -> dict[str, Any]:
    raw_ids = payload.get("asset_ids")
    if not isinstance(raw_ids, list) or not raw_ids:
        raise ValueError("asset_ids 至少需要一篇内容")
    ids: list[UUID] = []
    for raw in raw_ids:
        try:
            ids.append(UUID(str(raw)))
        except (TypeError, ValueError) as exc:
            raise ValueError("asset_ids 里有非法 UUID") from exc
    requested = _max_body_chars(payload)
    # 多资产读取按总字符预算分摊：单篇仍受 requested 限制，但 20 篇时
    # 不会把 20×12000 字全部塞进 prompt。
    per_asset_chars = min(
        requested,
        max(_EVIDENCE_MIN_PER_ASSET, _EVIDENCE_TOTAL_CHARS // len(ids)),
    )
    async with WorkerSession() as session:
        sources = [
            await _evidence_for_asset(
                session,
                workspace_id=workspace_id,
                asset_id=asset_id,
                max_body_chars=per_asset_chars,
            )
            for asset_id in ids
        ]
    return {"source_count": len(sources), "sources": sources}


async def _evidence_for_asset(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    asset_id: UUID,
    max_body_chars: int,
) -> dict[str, Any]:
    content = await session.scalar(
        select(Content).where(
            Content.id == asset_id,
            Content.workspace_id == workspace_id,
            Content.deleted_at.is_(None),
        )
    )
    if content is None:
        raise ValueError("内容不存在或不属于当前工作区")
    version = await session.scalar(
        select(ContentVersion)
        .where(
            ContentVersion.content_id == content.id,
            ContentVersion.workspace_id == workspace_id,
        )
        .order_by(ContentVersion.version_number.desc())
        .limit(1)
    )
    if version is None:
        raise ValueError("内容还没有正文版本")
    atom_rows = (
        await session.execute(
            select(KnowledgeItem).where(
                KnowledgeItem.workspace_id == workspace_id,
                KnowledgeItem.source_asset_id == content.id,
                KnowledgeItem.source_version_number == version.version_number,
            )
        )
    ).scalars().all()

    body = version.body or ""
    body_compact = _compact_text(body)
    atoms: list[dict[str, Any]] = []
    covered_chars = 0
    atom_chars = 0
    seen_quotes: set[str] = set()
    for atom in atom_rows:
        quote = str(atom.evidence_quote or "")
        quote_key = _compact_text(quote)
        if not quote_key or quote_key not in body_compact or quote_key in seen_quotes:
            continue
        size = len(str(atom.body or "")) + len(quote)
        if atom_chars + size > max_body_chars:
            break
        seen_quotes.add(quote_key)
        covered_chars += len(quote_key)
        atom_chars += size
        atoms.append(
            {
                "atom_id": str(atom.id),
                "kind": atom.kind,
                "statement": atom.body,
                "quote": quote,
            }
        )

    coverage = min(1.0, covered_chars / max(1, len(body_compact)))
    use_atoms = len(atoms) >= 5 and coverage >= 0.5
    body_out = ""
    body_truncated = False
    if not use_atoms:
        body_out = body[:max_body_chars]
        body_truncated = len(body) > max_body_chars

    return {
        "source_asset_id": str(content.id),
        "source_version": version.version_number,
        "title": content.title,
        "evidence_mode": "ATOMS" if use_atoms else "BODY",
        "body": body_out,
        "body_truncated": body_truncated,
        "atom_count": len(atoms),
        "coverage_ratio": round(coverage, 4),
        "atoms": atoms,
    }


def _max_body_chars(payload: dict[str, Any]) -> int:
    value = int(payload.get("max_body_chars", 12000))
    if value < 1000 or value > 20000:
        raise ValueError("max_body_chars 必须在 1000-20000 之间")
    return value



@tool_handler("xing.tools.brief:evidence")
async def read_brief_evidence(workspace_id: UUID, payload: dict[str, Any]) -> dict[str, Any]:
    try:
        brief_id = UUID(str(payload["brief_asset_id"]))
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("brief_asset_id 不是合法 UUID") from exc
    async with WorkerSession() as session:
        content = await session.scalar(
            select(Content).where(
                Content.id == brief_id,
                Content.workspace_id == workspace_id,
                Content.deleted_at.is_(None),
            )
        )
        if content is None:
            raise ValueError("简报资产不存在或不属于当前工作区")
        version = await session.scalar(
            select(ContentVersion)
            .where(
                ContentVersion.content_id == content.id,
                ContentVersion.workspace_id == workspace_id,
            )
            .order_by(ContentVersion.version_number.desc())
            .limit(1)
        )
        if version is None:
            raise ValueError("简报资产还没有正文版本")
        metadata = version.extra_metadata or {}
        brief = metadata.get("brief")
        raw_sources = metadata.get("source_asset_ids")
        if not isinstance(brief, dict) or not isinstance(raw_sources, list) or not raw_sources:
            raise ValueError("简报资产缺少 brief 或 source_asset_ids")
        source_ids: list[UUID] = []
        for raw in raw_sources:
            try:
                source_ids.append(UUID(str(raw)))
            except (TypeError, ValueError) as exc:
                raise ValueError("简报的 source_asset_ids 含非法 UUID") from exc
        sources = [
            await _evidence_for_asset(
                session,
                workspace_id=workspace_id,
                asset_id=asset_id,
                max_body_chars=12000,
            )
            for asset_id in source_ids
        ]
    return {
        "brief_asset_id": str(content.id),
        "brief": brief,
        "source_count": len(sources),
        "sources": sources,
    }

def _compact_text(text: str) -> str:
    return re.sub(r"\s+", "", text or "")


@tool_handler("xing.tools.factcheck:run")
async def fact_check_tool(workspace_id: UUID, payload: dict[str, Any]) -> dict[str, Any]:
    try:
        asset_id = UUID(str(payload["source_asset_id"]))
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("source_asset_id 不是合法 UUID") from exc
    output = payload.get("output")
    if not isinstance(output, dict):
        raise ValueError("output 必须是对象")

    async with WorkerSession() as session:
        content = await session.scalar(
            select(Content).where(
                Content.id == asset_id,
                Content.workspace_id == workspace_id,
                Content.deleted_at.is_(None),
            )
        )
        if content is None:
            raise ValueError("母文不存在或不属于当前工作区")
        version = await session.scalar(
            select(ContentVersion)
            .where(
                ContentVersion.content_id == content.id,
                ContentVersion.workspace_id == workspace_id,
            )
            .order_by(ContentVersion.version_number.desc())
            .limit(1)
        )
        if version is None:
            raise ValueError("母文还没有正文版本")

    result = check_facts(
        version.body or "",
        iter_output_text(output),
        source_version=version.version_number,
    )
    result["checked_at"] = datetime.now(UTC).isoformat()
    return result
