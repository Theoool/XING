"""评论 → 受众问题：规则预筛 → LLM 抽取 → 写入 ``audience_questions``。

三步，和 ``docs/COMMENT_COLLECTION.md`` §5 对齐：

1. **规则预筛**（``xing.topics.question_mining``，纯函数）：问号 / 疑问词 / 求教词 →
   高召回候选；按赞数倒序、按文本去重。
2. **LLM 抽取**（``direct.call_structured``）：合并同义问法、去掉反问与调侃、
   保留提问者原意；输出 ``QuestionExtraction``。
3. **入账本**：走 ``topic_ledger_service.add_question`` —— 同一问题再被问只累加
   ``frequency``；``source=COMMENT``，``source_ref`` 记 ``comment_ids`` / ``author_id``。

模型故障不阻断：返回「抽到 0 条」的结果（已采集的评论还在库里，随时可重跑）。
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.llm import direct
from xing.models.author import TrackedAuthor
from xing.models.comment import WorkComment
from xing.models.runtime import LlmPurpose
from xing.prompts.comment_questions import SYSTEM_PROMPT
from xing.schemas.comment_questions import (
    CommentQuestionExtractionOut,
    ExtractedQuestionOut,
    QuestionExtraction,
)
from xing.schemas.topic_ledger import AudienceQuestionCreate
from xing.services import topic_ledger_service
from xing.topics import ledger, question_mining

log = structlog.get_logger(__name__)

#: 一次抽题扫描的评论条数（默认 / 上限）。
SCAN_LIMIT_DEFAULT = 200
SCAN_LIMIT_MAX = 500
#: 单次抽题调用的预算上限（与分析类任务同量级）。
MAX_COST = Decimal("0.2")


async def _load_comments(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    author_id: UUID,
    work_id: UUID | None,
    limit: int,
) -> list[tuple[str, str, int | None]]:
    """按「赞多 → 新 → 晚」取评论，返回 ``(platform_comment_id, text, like_count)``。"""
    stmt = select(
        WorkComment.platform_comment_id, WorkComment.text, WorkComment.like_count
    ).where(
        WorkComment.workspace_id == workspace_id,
        WorkComment.author_id == author_id,
    )
    if work_id is not None:
        stmt = stmt.where(WorkComment.work_id == work_id)
    stmt = stmt.order_by(
        WorkComment.like_count.desc().nullslast(),
        WorkComment.published_at.desc().nullslast(),
        WorkComment.created_at.desc(),
    ).limit(limit)
    rows = (await session.execute(stmt)).all()
    return [(str(r[0]), str(r[1]), r[2]) for r in rows]


async def _author_owner(session: AsyncSession, *, workspace_id: UUID, author_id: UUID) -> str:
    """``self`` = 创作者自己的号；``competitor`` = 对标号（更像内容缺口）。"""
    is_own = await session.scalar(
        select(TrackedAuthor.is_own_account).where(
            TrackedAuthor.id == author_id,
            TrackedAuthor.workspace_id == workspace_id,
        )
    )
    return "self" if is_own else "competitor"


async def _ask_model(*, workspace_id: UUID, prompt: str) -> QuestionExtraction | None:
    """一次结构化调用；任何失败都返回 None（调用方按「抽到 0 条」处理）。"""
    run_id = await direct.start_run(
        direct.RunSpec(
            workspace_id=workspace_id,
            agent_name="comment_question_miner",
            goal="从评论里抽受众问题",
            max_steps=2,
            max_cost=MAX_COST,
        )
    )
    try:
        step_no = await direct.begin_step(run_id)
        draft = await direct.call_structured(
            run_id,
            purpose=LlmPurpose.ANALYZE,
            step_no=step_no,
            system=SYSTEM_PROMPT,
            prompt=prompt,
            schema=QuestionExtraction,
            max_output_tokens=1200,
        )
        await direct.finish_run(run_id, output=draft.model_dump(mode="json"))
        return draft
    except Exception as exc:  # noqa: BLE001 - 模型故障只让本轮抽不到，不影响已入库评论
        log.warning("comment_questions.extract_failed", error=str(exc)[:200])
        await direct.close_run_safely(run_id, exc)
        return None


def _accept(
    draft: QuestionExtraction, candidates: list[question_mining.QuestionCandidate]
) -> list[ExtractedQuestionOut]:
    """校验模型输出：序号必须落在候选范围内；同一次抽题内按问题去重。"""
    accepted: list[ExtractedQuestionOut] = []
    seen: set[str] = set()
    for item in draft.questions:
        indexes = sorted({i for i in item.comment_indexes if 1 <= i <= len(candidates)})
        question = item.question.strip()
        if not indexes or not question:
            continue
        key = ledger.question_key(question)
        if key in seen:
            continue
        seen.add(key)
        audience = (item.audience or "").strip() or None
        accepted.append(
            ExtractedQuestionOut(
                question=question,
                audience=audience,
                comment_ids=[candidates[i - 1].comment_id for i in indexes],
            )
        )
    return accepted


async def extract_questions_from_comments(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    author_id: UUID,
    work_id: UUID | None = None,
    limit: int = SCAN_LIMIT_DEFAULT,
) -> CommentQuestionExtractionOut:
    """扫一遍作者（或某条作品）的评论，把「像问题」的交给模型，再写进选题账本。"""
    limit = max(1, min(limit, SCAN_LIMIT_MAX))
    rows = await _load_comments(
        session, workspace_id=workspace_id, author_id=author_id, work_id=work_id, limit=limit
    )
    candidates = question_mining.select_candidates(rows)
    if not candidates:
        return CommentQuestionExtractionOut(
            scanned=len(rows), candidates=0, extracted=0, created=0, merged=0
        )

    owner = await _author_owner(session, workspace_id=workspace_id, author_id=author_id)
    draft = await _ask_model(
        workspace_id=workspace_id,
        prompt=question_mining.render_candidates(candidates),
    )
    if draft is None:
        return CommentQuestionExtractionOut(
            scanned=len(rows),
            candidates=len(candidates),
            extracted=0,
            created=0,
            merged=0,
        )

    accepted = _accept(draft, candidates)
    created = 0
    merged = 0
    for item in accepted:
        source_ref: dict[str, Any] = {
            "comment_ids": item.comment_ids,
            "author_id": str(author_id),
            "owner": owner,
        }
        if work_id is not None:
            source_ref["work_id"] = str(work_id)
        record = await topic_ledger_service.add_question(
            session,
            workspace_id=workspace_id,
            payload=AudienceQuestionCreate(
                question=item.question,
                audience=item.audience,
                source="COMMENT",
                source_ref=source_ref,
            ),
        )
        if record.frequency == 1:
            created += 1
        else:
            merged += 1

    return CommentQuestionExtractionOut(
        scanned=len(rows),
        candidates=len(candidates),
        extracted=len(accepted),
        created=created,
        merged=merged,
        questions=accepted,
    )


__all__ = [
    "SCAN_LIMIT_DEFAULT",
    "SCAN_LIMIT_MAX",
    "extract_questions_from_comments",
]
