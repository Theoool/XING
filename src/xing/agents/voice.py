"""风格学习的两个后台环节。

    capture_style_feedback   两版正文之间的差异 → 一条带分类的反馈事件
    derive_voice             反馈事件 + 历史正文 → 一版新档案

## 为什么中间要隔一张事件表

``capture`` 不写档案，``derive`` 才写。这条边界是这个模块最重要的设计：一次
修改可能是「不喜欢这个措辞」，也可能是「这个事实写错了」。前者要学，后者学了
就是把事实错误记成风格。事件表让「记录」和「学习」分开，中间留出人工复核
与批量判断的位置。

## 为什么采集要异步

判差异是纯计算（毫秒级），但**落库写的是用户刚保存的那一版**。放在请求里做，
会让一次保存多出一次写事务与一次分析；放在 worker 里，最坏情况是少记一条 ——
而少记一条反馈，比保存变慢更能接受。
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import select

from xing.agents import runtime, schemas
from xing.core.config import settings
from xing.core.errors import ApiError, NonRetryableError
from xing.db.worker import WorkerSession
from xing.knowledge.embedding import embed_texts_batched
from xing.models.content import ContentVersion
from xing.models.runtime import LlmPurpose
from xing.models.voice import CreatorVoice, CreatorVoiceVersion, StyleExemplar
from xing.services import voice_service
from xing.style import diff as style_diff
from xing.worker.context import TaskContext
from xing.worker.handlers import handler

log = structlog.get_logger(__name__)

AGENT_NAME = "voice"

#: 归纳规则时最多喂多少组「改前/改后」。给太多会稀释重点，也让调用变贵。
MAX_FEEDBACK_PAIRS = 20

SYSTEM_PROMPT = """你在为一个中文创作者建立写作风格档案。给定他的量化风格指标、
用户亲手做过的若干处修改，产出可执行的表达规则。

要求：
1. 只输出能被检查的东西。禁止输出「有洞察力」「克制」这类评价词。
2. banned 是禁用词清单：从修改里能看出他不喜欢的表达（尤其是 AI 腔与公文腔）。
3. avoid_patterns 是句式禁令，写成「不要……」，最多 6 条。
4. habits 是「他习惯怎么写」的判断，每条一句话，最多 6 条。
5. tone 一句话，说明整体语气。
6. 没有把握的字段留空，不要编。

只输出 JSON：{"tone": "...", "habits": ["..."], "banned": ["..."], "avoid_patterns": ["..."]}
"""


@handler("capture_style_feedback")
async def capture_style_feedback(task: TaskContext) -> dict[str, Any]:
    """两版之间的差异 → 反馈事件。**不改档案**。"""
    content_id = _uuid(task.input.get("content_id"))
    base = _int(task.input.get("base_version"))
    new = _int(task.input.get("new_version"))
    if content_id is None or base is None or new is None:
        raise NonRetryableError(
            "capture_style_feedback 需要 content_id / base_version / new_version",
            code="MISSING_INPUT",
        )

    pair = await _bodies(task, content_id=content_id, base=base, new=new)
    if pair is None:
        # 用户改完又删了正文：学习是机会性的，不该把任务判成失败。
        return {"recorded": False, "reason": "版本已不存在（可能已删除）"}
    before, after = pair
    signal = style_diff.classify(before, after)
    if signal is None:
        return {"recorded": False, "reason": "两版正文相同"}

    async with WorkerSession() as session:
        event = await voice_service.record_feedback(
            session,
            workspace_id=task.workspace_id,
            signal=signal,
            origin=str(task.input.get("origin") or "USER_REVISION"),
            content_id=content_id,
        )
        await session.commit()
        event_id = event.id

    log.info(
        "voice.feedback_captured",
        content_id=str(content_id),
        edit_type=signal.edit_type,
        signal=signal.signal,
        confidence=signal.confidence,
    )
    return {
        "recorded": True,
        "event_id": str(event_id),
        "edit_type": signal.edit_type,
        "signal": signal.signal,
        "learnable": signal.learnable,
    }


@handler("derive_voice")
async def derive_voice(task: TaskContext) -> dict[str, Any]:
    """重算档案：指纹来自正文，规则来自指纹 + 反馈。"""
    kind = str(task.input.get("kind") or "BODY")
    content_type = str(task.input.get("content_type") or voice_service.GENERAL)

    async with WorkerSession() as session:
        # 只消费人给的信号。``SELECTION``（用户要求模型改、并保留了结果）
        # 仍然入库，但不在自动重算里学习 —— 那会把模型自己的口吻写回档案。
        learnable = await voice_service.pending_events(
            session,
            workspace_id=task.workspace_id,
            origins=voice_service.LEARNABLE_ORIGINS,
            edit_types=("VOICE", "TONE"),
        )

        rules: dict[str, Any] | None = None
        if learnable:
            rules = await _induce_rules(task, workspace_id=task.workspace_id, events=learnable)

        result = await voice_service.rebuild(
            session,
            workspace_id=task.workspace_id,
            kind=kind,
            content_type=content_type,
            rules=rules,
            consumed_event_ids=[e.id for e in learnable],
        )

    # 范文向量是锦上添花：失败只记日志，档案已经提交。放在重算之后，
    # 因为这时才知道这一版最终选了哪几段。
    await _embed_exemplars(task, kind=kind, content_type=content_type)

    # 正文重算顺带把标题档案也刷新一遍。标题样本不够时静默跳过；
    # 不让「还没有 5 个标题」把正文档案的重算判成失败。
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
        except Exception as exc:  # noqa: BLE001 —— 标题档案是附带产物
            log.warning("voice.title_rebuild_failed", error=str(exc)[:200])

    log.info(
        "voice.derived",
        kind=kind,
        content_type=content_type,
        version=result["version_number"],
        samples=result["sample_count"],
        consumed=len(learnable),
    )
    return {**result, "consumed_events": len(learnable)}


async def _embed_exemplars(
    task: TaskContext, *, kind: str, content_type: str
) -> None:
    """给当前版本的范文补 embedding。失败不影响档案，只留 NULL 等下次。"""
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

        run_id = await runtime.start_run(
            runtime.RunSpec(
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
            await session.commit()
            await runtime.finish_run(
                run_id,
                output={
                    "exemplars": len(rows),
                    "dimensions": len(vectors[0]) if vectors else 0,
                },
            )
        except Exception as exc:  # noqa: BLE001 —— 向量化失败不挡档案
            await session.rollback()
            await runtime.close_run_safely(run_id, exc)
            log.warning(
                "voice.exemplar_embedding_failed",
                kind=kind,
                content_type=content_type,
                error=str(exc)[:200],
            )


async def _induce_rules(
    task: TaskContext, *, workspace_id: UUID, events: list[Any]
) -> dict[str, Any] | None:
    """让模型把「他改了什么」归纳成规则。

    失败一律降级为 ``None``：指纹本身已经能渲染出「习惯」那一段，规则归纳只是
    让它更贴人话。为了更贴人话而让整次重算失败，是把锦上添花当成了必需品。
    """
    if settings.llm_provider == "stub":
        return None

    run_id = await runtime.start_run(
        runtime.RunSpec(
            workspace_id=workspace_id,
            agent_name=AGENT_NAME,
            goal="归纳创作者表达规则",
            task_id=task.id,
            attempt=task.attempt,
            max_cost=Decimal("0.2"),
        )
    )
    try:
        step_no = await runtime.begin_step(run_id)
        result = await runtime.call_structured(
            run_id,
            purpose=LlmPurpose.GENERATE,
            step_no=step_no,
            system=SYSTEM_PROMPT,
            prompt=_prompt(events),
            schema=schemas.VoiceRules,
            shape=schemas.VOICE_RULES_SHAPE,
            max_output_tokens=700,
        )
        rules = {
            "tone": result.tone.strip(),
            "habits": [h.strip() for h in result.habits if h.strip()],
            "banned": [b.strip() for b in result.banned if b.strip()],
            "avoid_patterns": [p.strip() for p in result.avoid_patterns if p.strip()],
        }
        await runtime.finish_run(run_id, output=rules)
        return rules
    except Exception as exc:  # noqa: BLE001 - 归纳失败不该让重算失败
        log.warning("voice.rules_failed", error=str(exc)[:200])
        await runtime.close_run_safely(run_id, exc)
        return None


def _prompt(events: list[Any]) -> str:
    lines = ["用户做过的修改（改前 → 改后）："]
    for index, event in enumerate(events[:MAX_FEEDBACK_PAIRS], start=1):
        before = (event.before_text or "").strip().replace("\n", " ")
        after = (event.after_text or "").strip().replace("\n", " ")
        lines.append(f"{index}. [{event.signal}] {before} → {after}")
    return "\n".join(lines)


async def _bodies(
    task: TaskContext, *, content_id: UUID, base: int, new: int
) -> tuple[str, str] | None:
    async with WorkerSession() as session:
        rows = (
            await session.execute(
                select(ContentVersion.version_number, ContentVersion.body).where(
                    ContentVersion.content_id == content_id,
                    ContentVersion.workspace_id == task.workspace_id,
                    ContentVersion.version_number.in_((base, new)),
                )
            )
        ).all()
    by_version = {int(number): body or "" for number, body in rows}
    if base not in by_version or new not in by_version:
        return None
    return by_version[base], by_version[new]


def _int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _uuid(value: Any) -> UUID | None:
    try:
        return UUID(str(value)) if value else None
    except ValueError:
        return None


__all__ = ["AGENT_NAME", "capture_style_feedback", "derive_voice"]
