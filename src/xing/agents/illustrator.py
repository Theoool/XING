"""配图 Agent：拆槽位、搜库/搜网、决定来源、挂图。

LLM 负责决策，代码负责工具执行。P0 先做「库 → Pexels → AI」的主链路；
视觉复核（qwen3.8-max 看图）放到 P1，但接口已经留好。
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import func, select

from xing.agents import runtime
from xing.agents.illustration_schemas import (
    ILLUSTRATION_PLAN_SHAPE,
    SLOT_DECISION_SHAPE,
    IllustrationPlan,
    PlannedSlot,
    SlotDecision,
)
from xing.content import segments as segment_tools
from xing.core.config import settings
from xing.core.errors import ApiError, NonRetryableError
from xing.db.worker import WorkerSession
from xing.media.base import FetchedImage, ImageSearchResult, MediaError
from xing.media.fetch import fetch_remote_image
from xing.media.generate import generate_image
from xing.media.pexels import PexelsClient
from xing.media.style_presets import style_prompt, with_style_prompt
from xing.media.tavily import TavilyImageClient
from xing.media.vision import VisionResult, inspect_image
from xing.media.vision import match_score as _vision_score
from xing.models.content import Content, ContentVersion
from xing.models.media import IllustrationCandidate, IllustrationSlot, MediaAsset
from xing.models.runtime import LlmPurpose
from xing.schemas.task import TaskCreate
from xing.services import illustration_service, media_service, task_service
from xing.storage import get_storage
from xing.worker.context import TaskContext
from xing.worker.handlers import handler

log = structlog.get_logger(__name__)

AGENT_NAME = "illustrator"
MAX_BODY_CHARS = 6000


@dataclass(slots=True)
class InspectedLibrary:
    hit: media_service.LibraryHit
    vision: VisionResult | None


@dataclass(slots=True)
class InspectedWeb:
    result: ImageSearchResult
    fetched: FetchedImage | None
    vision: VisionResult | None

PLAN_SYSTEM_PROMPT = """你是微信公众号的配图编辑。给定一篇已经写完的中文文章，拆出配图槽位。

要求：
1. 必须有且只有 1 个封面槽位（role=COVER），anchor_segment_index / anchor_segment_hash 留空。
2. 内文槽位 2~4 个（role=INLINE），每个锚定到一段的 index 和 hash。
3. 内文槽位不能落在同一段，且两槽之间至少隔 1 段。
4. 每个槽位写 purpose（为什么这里需要图）、visual_brief（画面：主体/环境/光线/情绪）、
   search_queries（2~3 条可拍摄的具体场景，中英文都可，不要写抽象主题）。
5. 不要让图里出现文字；数据图会走模板，不要为数字配图。
6. 不要要求「真实新闻照片」「现场拍摄」；生成图不能伪装成纪实照片。
7. 封面优先用文章开头最具体的物件/场景；内文优先用能承上启下的画面。
8. 每个槽位必须写两个 brief：
   - search_brief：只写一个可拍摄的主体/场景，最多 2 个关键元素，给搜图和视觉复核用；
     不要写「无文字」「暖光」「背景虚化」这类附加条件。
   - visual_brief：完整理想画面，给 AI 生图用，可以包含光线、构图、情绪和附加元素。

只输出 JSON，不要 Markdown 代码块。"""

DECISION_SYSTEM_PROMPT = """你是配图编辑，要从候选里为槽位选一张图，或决定生成/跳过。

来源优先级：
1. 用户素材库（LIBRARY）—— 优先复用，成本最低。
2. 网络图片（WEB）—— Pexels 等；授权明确优先。
3. AI 生图（GENERATE）—— 只有前两者都没有合适图时才用。

判定标准：
- 画面必须能对应 visual_brief 的具体主体/场景，不要选「抽象氛围图」。
- 构图要给正文留空间；横图优先，避免大段文字/水印。
- 授权：LICENSE_FREE / CC / PUBLIC_DOMAIN / OWNED 可直接用；
  UNKNOWN 在开关打开时可用，但 reason 要写清来源；ALL_RIGHTS_RESERVED 不能用。
- 分数 0~1；0.72 以上才允许自动挂。
- 素材库/网络候选只要最高 vision >= 0.45，且没有 watermark/text/BLOCK，
  就优先 USE_WEB/USE_LIBRARY；不要为了“完美匹配”直接生成。
- GENERATE 只在最高 vision < 0.45 或全部候选不可用时使用；SKIP 只用于确实没有可用图。
- 不要编造 asset_id / web_index，只能从给定候选里选。

只输出 JSON，不要 Markdown 代码块。"""


@handler("illustrate_content")
async def illustrate_content(task: TaskContext) -> dict[str, Any]:
    content_id = _uuid(task.input.get("content_id"), "content_id")
    version_number = _int(task.input.get("version_number"))
    max_inline = max(2, min(_int(task.input.get("max_inline")) or 3, 4))
    style_key = str(task.input.get("style_key") or "editorial_film")
    source_preference = str(task.input.get("source_preference") or "AUTO")
    auto_attach = bool(task.input.get("auto_attach", True))

    content, version, segments = await _load_content(task.workspace_id, content_id, version_number)
    if settings.llm_provider == "stub":
        plan = _fallback_plan(segments, max_inline)
    else:
        plan = await _ask_plan(task, content, version, segments, max_inline, style_key)
    plan = _ensure_plan_shape(plan, segments, max_inline)

    async with WorkerSession() as session:
        try:
            async with session.begin_nested():
                plan_id, slots = await illustration_service.plan_slots(
                    session,
                    workspace_id=task.workspace_id,
                    content_id=content.id,
                    version=version,
                    plan=plan,
                    style_key=style_key,
                    source_preference=source_preference,
                    user_id=task.created_by,
                )
        except ApiError:
            # 模型给的锚点重复/越界时，规则版方案兜底一次；仍失败才终止。
            plan = _fallback_plan(segments, max_inline)
            try:
                async with session.begin_nested():
                    plan_id, slots = await illustration_service.plan_slots(
                        session,
                        workspace_id=task.workspace_id,
                        content_id=content.id,
                        version=version,
                        plan=plan,
                        style_key=style_key,
                        source_preference=source_preference,
                        user_id=task.created_by,
                    )
            except ApiError as exc:
                raise NonRetryableError(exc.message, code=exc.code) from exc
        await session.commit()
        slot_ids = [slot.id for slot in slots]
        # 槽位串行执行：先封面、再内文。这样 AI 配额计数不会被并发绕过，
        # 也避免同一篇文章同时打爆 Pexels/视觉模型。单槽失败只终止自己。
        previous_task_id: UUID | None = None
        for slot_id in slot_ids:
            child = await task_service.create_task(
                session,
                workspace_id=task.workspace_id,
                created_by=task.created_by,
                payload=TaskCreate(
                    task_type="illustrate_slot",
                    input={
                        "slot_id": str(slot_id),
                        "auto_attach": auto_attach,
                    },
                    depends_on=[previous_task_id] if previous_task_id else [],
                    dedup_key=f"slot:{slot_id}:illustrate:1",
                    assigned_agent=AGENT_NAME,
                ),
            )
            previous_task_id = child.id

    log.info(
        "illustrator.planned",
        content_id=str(content.id),
        version=version.version_number,
        slots=len(slot_ids),
        plan_id=str(plan_id),
    )
    return {
        "content_id": str(content.id),
        "version_number": version.version_number,
        "plan_id": str(plan_id),
        "slot_ids": [str(item) for item in slot_ids],
    }


@handler("illustrate_slot")
async def illustrate_slot(task: TaskContext) -> dict[str, Any]:
    try:
        return await _illustrate_slot(task)
    except Exception as exc:  # noqa: BLE001 - 单槽失败不能阻断后面的槽位
        slot_id = task.input.get("slot_id")
        log.warning(
            "illustrator.slot_failed",
            slot_id=str(slot_id),
            error=str(exc)[:300],
        )
        await _mark_slot_failed(task.workspace_id, slot_id, str(exc))
        return {
            "slot_id": str(slot_id),
            "action": "SKIP",
            "reason": str(exc)[:300],
        }


async def _illustrate_slot(task: TaskContext) -> dict[str, Any]:
    slot_id = _uuid(task.input.get("slot_id"), "slot_id")
    auto_attach = bool(task.input.get("auto_attach", True))

    context = await _load_slot_context(task.workspace_id, slot_id)
    slot = context["slot"]
    content = context["content"]
    version = context["version"]

    async with WorkerSession() as session:
        slot.status = "RUNNING"
        await session.commit()

    library = await _search_library(task.workspace_id, slot)
    web_results = await _search_web(slot)
    inspected_library = await _inspect_library(task.workspace_id, slot, library)
    inspected_web = await _inspect_web(slot, web_results)

    decision = await _decide(
        task, content, slot, version, inspected_library, inspected_web
    )
    decision = _enforce_source_policy(decision, slot, inspected_library, inspected_web)
    if decision.action == "GENERATE" and _is_data_slot(slot):
        decision = SlotDecision(
            action="SKIP",
            score=0,
            reason="数据图应走确定性模板，不生成照片",
        )
    if decision.action == "GENERATE" and await _ai_budget_exhausted(
        task.workspace_id, slot.content_id
    ):
        decision = _best_existing_fallback(slot, inspected_library, inspected_web)
    asset: MediaAsset | None = None
    vision: VisionResult | None = None
    source_type = "LIBRARY"
    score = float(decision.score)
    reason = decision.reason or "Agent 选择"
    attribution = decision.attribution_text

    if decision.action == "USE_LIBRARY":
        picked_library = _pick_inspected_library(inspected_library, decision.asset_id)
        if picked_library is None:
            decision = SlotDecision(action="SKIP", score=0, reason="LLM 指定的素材不存在")
        else:
            asset, vision = picked_library.hit.asset, picked_library.vision
            source_type = "LIBRARY"
    elif decision.action == "USE_WEB":
        picked_web = _pick_inspected_web(inspected_web, decision.web_index)
        if picked_web is None:
            decision = SlotDecision(action="SKIP", score=0, reason="LLM 指定的网络结果不存在")
        else:
            asset, source_type, reason, vision = await _save_web_result(
                task, picked_web, reason
            )
    elif decision.action == "GENERATE":
        if settings.llm_provider == "stub":
            decision = SlotDecision(action="SKIP", score=0, reason="测试环境不调用 AI 生图")
        elif slot.source_preference in {"NO_AI", "LIBRARY_ONLY", "WEB_ONLY"}:
            decision = SlotDecision(action="SKIP", score=0, reason="当前槽位不允许 AI 生图")
        else:
            try:
                asset, source_type, vision = await _generate(task, slot, decision, reason)
            except (MediaError, NonRetryableError) as exc:
                log.warning(
                    "illustrator.generate_failed_fallback",
                    slot_id=str(slot.id),
                    error=str(exc)[:300],
                )
                fallback = _best_existing_fallback(slot, inspected_library, inspected_web)
                decision = fallback
                if fallback.action == "USE_WEB":
                    fallback_web = _pick_inspected_web(inspected_web, fallback.web_index)
                    if fallback_web is not None:
                        asset, source_type, reason, vision = await _save_web_result(
                            task, fallback_web, fallback.reason
                        )
                elif fallback.action == "USE_LIBRARY":
                    fallback_library = _pick_inspected_library(
                        inspected_library, fallback.asset_id
                    )
                    if fallback_library is not None:
                        asset, vision = fallback_library.hit.asset, fallback_library.vision
                        source_type = "LIBRARY"
                        reason = fallback.reason

    vision_score = vision.matches_brief if vision is not None else None
    effective_score = score
    if vision_score is not None:
        effective_score = max(round(0.6 * score + 0.4 * vision_score, 4), vision_score)

    async with WorkerSession() as session:
        fresh = await session.get(IllustrationSlot, slot.id)
        if fresh is None:
            raise NonRetryableError("槽位已被删除", code="SLOT_DELETED")
        if asset is None:
            fresh.status = "SKIPPED" if decision.action == "SKIP" else "FAILED"
            await session.commit()
            return {
                "slot_id": str(slot.id),
                "action": decision.action,
                "reason": decision.reason,
                "media_asset_id": None,
            }

        allowed = _license_allowed(asset) and _vision_allows(vision)
        auto_select = (
            auto_attach
            and allowed
            and effective_score >= settings.illustration_auto_attach_score
            and asset.safety_status != "BLOCK"
        )
        candidate = await illustration_service.attach_candidate(
            session,
            workspace_id=task.workspace_id,
            slot_id=fresh.id,
            asset=asset,
            source_type=source_type,
            score=effective_score,
            reason=reason + (f"；{attribution}" if attribution else ""),
            rank=0,
            auto_select=auto_select,
            vision_score=vision_score,
            vision_reason=vision.reason if vision is not None else None,
            vision_checked=vision is not None,
        )
        # 素材库的其他候选也挂上，方便前端换图；网络候选不额外挂，避免重复下载。
        if source_type == "LIBRARY":
            for rank, item in enumerate(inspected_library[1:4], start=1):
                if item.hit.asset.id == asset.id:
                    continue
                if not _license_allowed(item.hit.asset) or not _vision_allows(item.vision):
                    continue
                item_score = item.hit.score
                if item.vision is not None:
                    item_score = round(
                        0.6 * item.hit.score + 0.4 * item.vision.matches_brief, 4
                    )
                await illustration_service.attach_candidate(
                    session,
                    workspace_id=task.workspace_id,
                    slot_id=fresh.id,
                    asset=item.hit.asset,
                    source_type="LIBRARY",
                    score=item_score,
                    reason=item.hit.reason,
                    rank=rank,
                    auto_select=False,
                    vision_score=item.vision.matches_brief if item.vision else None,
                    vision_reason=item.vision.reason if item.vision else None,
                    vision_checked=item.vision is not None,
                )
        await session.commit()

    log.info(
        "illustrator.slot_done",
        slot_id=str(slot.id),
        action=decision.action,
        source=source_type,
        asset_id=str(asset.id),
        score=effective_score,
        vision_score=vision_score,
    )
    return {
        "slot_id": str(slot.id),
        "action": decision.action,
        "source_type": source_type,
        "media_asset_id": str(asset.id),
        "candidate_id": str(candidate.id),
        "score": effective_score,
        "vision_score": vision_score,
        "auto_selected": auto_select,
    }

async def _mark_slot_failed(
    workspace_id: UUID, slot_id: Any, reason: str
) -> None:
    try:
        sid = UUID(str(slot_id))
    except (TypeError, ValueError):
        return
    async with WorkerSession() as session:
        slot = await session.scalar(
            select(IllustrationSlot).where(
                IllustrationSlot.id == sid,
                IllustrationSlot.workspace_id == workspace_id,
            )
        )
        if slot is None:
            return
        slot.status = "FAILED"
        slot.updated_at = datetime.now(UTC)
        await session.commit()


async def _ask_plan(
    task: TaskContext,
    content: Content,
    version: ContentVersion,
    segments: list[segment_tools.Segment],
    max_inline: int,
    style_key: str = "editorial_film",
) -> IllustrationPlan:
    run_id = await runtime.start_run(
        runtime.RunSpec(
            workspace_id=task.workspace_id,
            agent_name=AGENT_NAME,
            goal=f"为《{content.title}》拆配图槽位",
            task_id=task.id,
            attempt=task.attempt,
            max_cost=Decimal("0.4"),
        )
    )
    try:
        step_no = await runtime.begin_step(run_id)
        result = await runtime.call_structured(
            run_id,
            purpose=LlmPurpose.GENERATE,
            step_no=step_no,
            system=PLAN_SYSTEM_PROMPT,
            prompt=_plan_prompt(content, version, segments, max_inline, style_key),
            schema=IllustrationPlan,
            shape=ILLUSTRATION_PLAN_SHAPE,
            max_output_tokens=1600,
        )
        await runtime.finish_run(run_id, output=result.model_dump(mode="json"))
        return result
    except Exception as exc:  # noqa: BLE001 - 方案失败回退到规则版，不阻断配图
        log.warning("illustrator.plan_failed", error=str(exc)[:300])
        await runtime.close_run_safely(run_id, exc)
        return _fallback_plan(segments, max_inline)


async def _decide(
    task: TaskContext,
    content: Content,
    slot: IllustrationSlot,
    version: ContentVersion,
    library: list[InspectedLibrary],
    web_results: list[InspectedWeb],
) -> SlotDecision:
    usable_library = [
        item
        for item in library
        if _license_allowed(item.hit.asset) and _vision_allows(item.vision)
    ]
    usable_web = [item for item in web_results if _vision_allows(item.vision)]
    if settings.llm_provider == "stub":
        return _heuristic_decision(usable_library, usable_web, slot)

    run_id = await runtime.start_run(
        runtime.RunSpec(
            workspace_id=task.workspace_id,
            agent_name=AGENT_NAME,
            goal=f"为《{content.title}》的配图槽位选图",
            task_id=task.id,
            attempt=task.attempt,
            max_cost=Decimal("0.3"),
        )
    )
    try:
        step_no = await runtime.begin_step(run_id)
        result = await runtime.call_structured(
            run_id,
            purpose=LlmPurpose.GENERATE,
            step_no=step_no,
            system=DECISION_SYSTEM_PROMPT,
            prompt=_decision_prompt(content, slot, version, usable_library, usable_web),
            schema=SlotDecision,
            shape=SLOT_DECISION_SHAPE,
            max_output_tokens=700,
        )
        await runtime.finish_run(run_id, output=result.model_dump(mode="json"))
        return result
    except Exception as exc:  # noqa: BLE001 - 决策失败回退启发式
        log.warning("illustrator.decision_failed", error=str(exc)[:300])
        await runtime.close_run_safely(run_id, exc)
        return _heuristic_decision(usable_library, usable_web, slot)


async def _ai_budget_exhausted(workspace_id: UUID, content_id: UUID) -> bool:
    cap = settings.illustration_max_ai_per_content
    if cap <= 0:
        return False
    async with WorkerSession() as session:
        count = await session.scalar(
            select(func.count())
            .select_from(IllustrationCandidate)
            .join(IllustrationSlot, IllustrationSlot.id == IllustrationCandidate.slot_id)
            .where(
                IllustrationCandidate.workspace_id == workspace_id,
                IllustrationSlot.content_id == content_id,
                IllustrationCandidate.source_type == "AI",
                IllustrationCandidate.status.in_(["CANDIDATE", "SELECTED"]),
            )
        )
    return int(count or 0) >= cap


def _best_existing_fallback(
    slot: IllustrationSlot,
    library: list[InspectedLibrary],
    web_results: list[InspectedWeb],
) -> SlotDecision:
    if slot.source_preference != "WEB_ONLY" and library:
        best_library_candidate = max(
            library,
            key=lambda library_item: _vision_score(library_item.vision),
            default=None,
        )
        if (
            best_library_candidate is not None
            and _license_allowed(best_library_candidate.hit.asset)
            and _vision_allows(best_library_candidate.vision)
        ):
            score = (
                _vision_score(best_library_candidate.vision)
                or best_library_candidate.hit.score
            )
            return SlotDecision(
                action="USE_LIBRARY",
                asset_id=str(best_library_candidate.hit.asset.id),
                score=max(0.35, score),
                reason="AI 配额已用完，改用素材库候选",
            )
    if slot.source_preference != "LIBRARY_ONLY" and web_results:
        best_index = max(
            range(len(web_results)),
            key=lambda index: _vision_score(web_results[index].vision),
            default=0,
        )
        best_web_candidate = web_results[best_index]
        if _vision_allows(best_web_candidate.vision):
            score = _vision_score(best_web_candidate.vision) or 0.4
            return SlotDecision(
                action="USE_WEB",
                web_index=best_index,
                score=max(0.35, score),
                reason="AI 配额已用完，改用网络候选（建议人工确认）",
            )
    return SlotDecision(action="SKIP", score=0, reason="AI 配额已用完，且没有可用的现成图")


def _enforce_source_policy(
    decision: SlotDecision,
    slot: IllustrationSlot,
    library: list[InspectedLibrary],
    web_results: list[InspectedWeb],
) -> SlotDecision:
    """视觉够好时，不让模型直接跳到 AI。

    这是「AI 不是主力」的硬约束：素材库/网络只要有 vision >= 0.45 的候选，
    就先用现有图；LLM 仍负责在候选里选哪一张、写理由。AI 只在都低于阈值时兜底。
    """
    if slot.source_preference == "AI_ONLY":
        return decision

    best_library: InspectedLibrary | None = None
    best_library_score = 0.0
    if slot.source_preference != "WEB_ONLY":
        for library_item in library:
            if not _license_allowed(library_item.hit.asset) or not _vision_allows(
                library_item.vision
            ):
                continue
            library_score = _vision_score(library_item.vision)
            if library_score > best_library_score:
                best_library, best_library_score = library_item, library_score
    if best_library is not None and best_library_score >= 0.45:
        if decision.action != "USE_LIBRARY":
            return SlotDecision(
                action="USE_LIBRARY",
                asset_id=str(best_library.hit.asset.id),
                score=best_library_score,
                reason=f"视觉匹配 {best_library_score:.2f}，优先复用素材库",
            )
        return decision

    best_web: InspectedWeb | None = None
    best_web_index = 0
    best_web_score = 0.0
    if slot.source_preference != "LIBRARY_ONLY":
        for index, web_item in enumerate(web_results):
            if not _vision_allows(web_item.vision):
                continue
            web_score = _vision_score(web_item.vision)
            if web_score > best_web_score:
                best_web, best_web_index, best_web_score = web_item, index, web_score
    if best_web is not None and best_web_score >= 0.45 and decision.action in {"GENERATE", "SKIP"}:
        return SlotDecision(
            action="USE_WEB",
            web_index=best_web_index,
            score=best_web_score,
            reason=f"视觉匹配 {best_web_score:.2f}，按策略优先使用网络图（AI 仅兜底）",
        )
    return decision


def _is_data_slot(slot: IllustrationSlot) -> bool:
    text = f"{slot.purpose} {slot.search_brief} {slot.visual_brief}"
    return any(token in text for token in ("数据", "统计", "百分比", "柱状", "图表", "%"))


def _heuristic_decision(
    library: list[InspectedLibrary],
    web_results: list[InspectedWeb],
    slot: IllustrationSlot,
) -> SlotDecision:
    if slot.source_preference not in {"WEB_ONLY", "AI_ONLY"}:
        best_library = max(
            library,
            key=lambda item: _combined_score(item.hit.score, item.vision),
            default=None,
        )
        if best_library is not None:
            combined = _combined_score(best_library.hit.score, best_library.vision)
            if combined >= settings.illustration_auto_attach_score:
                return SlotDecision(
                    action="USE_LIBRARY",
                    asset_id=str(best_library.hit.asset.id),
                    score=combined,
                    reason=best_library.hit.reason,
                )
    if slot.source_preference in {"AUTO", "WEB_ONLY", "NO_AI"} and web_results:
        best_index = max(
            range(len(web_results)),
            key=lambda index: _combined_score(0.62, web_results[index].vision),
            default=0,
        )
        best = web_results[best_index]
        return SlotDecision(
            action="USE_WEB",
            web_index=best_index,
            score=_combined_score(0.62, best.vision),
            reason=best.vision.reason if best.vision else "素材库没有高匹配图，使用网络搜索结果",
        )
    if slot.source_preference in {"AUTO", "AI_ONLY"}:
        return SlotDecision(
            action="GENERATE",
            score=0.55,
            reason="素材库与网络都没有合适图，使用 AI 兜底",
            generation_prompt=slot.visual_brief,
        )
    return SlotDecision(action="SKIP", score=0, reason="当前来源策略下没有可用图")


async def _search_library(
    workspace_id: UUID, slot: IllustrationSlot
) -> list[media_service.LibraryHit]:
    queries = _queries(slot)
    merged: dict[UUID, media_service.LibraryHit] = {}
    async with WorkerSession() as session:
        for query in queries[:4]:
            hits = await media_service.search_library(
                session,
                workspace_id=workspace_id,
                query=query,
                limit=6,
                license_safe_only=False,
                orientation=_orientation(slot.aspect_ratio),
            )
            for hit in hits:
                current = merged.get(hit.asset.id)
                if current is None or hit.score > current.score:
                    merged[hit.asset.id] = hit
    return sorted(merged.values(), key=lambda item: item.score, reverse=True)[:6]


async def _search_web(slot: IllustrationSlot) -> list[ImageSearchResult]:
    if slot.source_preference in {"LIBRARY_ONLY", "AI_ONLY"}:
        return []

    async def pexels() -> list[ImageSearchResult]:
        client = PexelsClient()
        if not client.enabled:
            return []
        merged: dict[str, ImageSearchResult] = {}
        for query in _pexels_queries(slot)[:3]:
            try:
                results = await client.search(
                    query,
                    per_page=6,
                    orientation=_orientation(slot.aspect_ratio),
                    size="large",
                )
            except MediaError as exc:
                log.warning("illustrator.pexels_failed", error=str(exc)[:200])
                continue
            for item in results:
                merged.setdefault(item.external_id or item.image_url, item)
        return list(merged.values())[:6]

    async def tavily() -> list[ImageSearchResult]:
        client = TavilyImageClient()
        if not client.enabled:
            return []
        merged: dict[str, ImageSearchResult] = {}
        for query in _tavily_queries(slot)[:3]:
            try:
                results = await client.search(
                    query, max_results=settings.tavily_image_max_results
                )
            except MediaError as exc:
                log.warning("illustrator.tavily_failed", error=str(exc)[:200])
                continue
            for item in results:
                merged.setdefault(item.image_url, item)
        return list(merged.values())[:6]

    gathered = await asyncio.gather(pexels(), tavily(), return_exceptions=True)
    buckets: dict[str, list[ImageSearchResult]] = {}
    for provider, result in zip(("pexels", "tavily"), gathered, strict=False):
        if isinstance(result, BaseException):
            log.warning(
                "illustrator.web_provider_failed",
                provider=provider,
                error=str(result)[:200],
            )
            continue
        buckets[provider] = result
    return _interleave(buckets, limit=10)


def _interleave(
    buckets: dict[str, list[ImageSearchResult]], *, limit: int
) -> list[ImageSearchResult]:
    ordered: list[ImageSearchResult] = []
    seen: set[str] = set()
    queues = [list(buckets.get(key) or []) for key in ("pexels", "tavily")]
    while len(ordered) < limit and any(queues):
        for queue in queues:
            if not queue:
                continue
            item = queue.pop(0)
            if item.image_url in seen:
                continue
            seen.add(item.image_url)
            ordered.append(item)
            if len(ordered) >= limit:
                break
    return ordered


def _pexels_queries(slot: IllustrationSlot) -> list[str]:
    values = [str(item).strip() for item in (slot.search_queries or []) if str(item).strip()]
    brief = " ".join(slot.search_brief.split())[:80]
    if brief and brief not in values:
        values.append(brief)
    fallback = " ".join(slot.visual_brief.split())[:80]
    if fallback and fallback not in values:
        values.append(fallback)
    return values or ["article illustration"]


def _tavily_queries(slot: IllustrationSlot) -> list[str]:
    values: list[str] = []
    brief = " ".join(slot.search_brief.split())[:80]
    if brief:
        values.append(brief)
    for item in slot.search_queries or []:
        text = str(item).strip()
        if text and text not in values:
            values.append(text)
    return values or ["article illustration"]


async def _inspect_library(
    workspace_id: UUID,
    slot: IllustrationSlot,
    hits: list[media_service.LibraryHit],
) -> list[InspectedLibrary]:
    if not settings.vision_enabled:
        return [InspectedLibrary(hit=hit, vision=None) for hit in hits]
    limit = max(1, settings.vision_max_candidates // 2)
    store = get_storage()
    inspected: list[InspectedLibrary] = []
    for hit in hits[:limit]:
        vision = None
        try:
            data = await store.get(hit.asset.storage_key)
            vision = await inspect_image(
                data,
                hit.asset.mime,
                brief=slot.search_brief or slot.visual_brief,
                caption_hint=hit.asset.caption,
            )
            log.info(
                "illustrator.vision_library",
                asset_id=str(hit.asset.id),
                vision=vision.matches_brief,
                safety=vision.safety,
                reason=vision.reason[:160],
            )
            await _persist_asset_vision(workspace_id, hit.asset.id, vision)
        except Exception as exc:  # noqa: BLE001 - 视觉失败降级为文本排序
            log.warning(
                "illustrator.vision_library_failed",
                asset_id=str(hit.asset.id),
                error=str(exc)[:250],
            )
        inspected.append(InspectedLibrary(hit=hit, vision=vision))
    return inspected


def _select_web_for_inspection(
    results: list[ImageSearchResult], limit: int
) -> list[ImageSearchResult]:
    """按 provider 轮询取前 N 张，保证 Pexels/Tavily 都有机会被视觉复核。"""
    buckets: dict[str, list[ImageSearchResult]] = {}
    for item in results:
        buckets.setdefault(item.provider, []).append(item)
    ordered: list[ImageSearchResult] = []
    keys = list(buckets)
    while len(ordered) < limit and any(buckets[key] for key in keys):
        for key in keys:
            if buckets[key] and len(ordered) < limit:
                ordered.append(buckets[key].pop(0))
    return ordered


async def _inspect_web(
    slot: IllustrationSlot, results: list[ImageSearchResult]
) -> list[InspectedWeb]:
    if not settings.vision_enabled:
        return [InspectedWeb(result=item, fetched=None, vision=None) for item in results]
    limit = max(1, settings.vision_max_candidates // 2)
    inspected: list[InspectedWeb] = []
    for result in _select_web_for_inspection(results, limit):
        fetched = None
        vision = None
        try:
            fetched = await fetch_remote_image(result.image_url)
            vision = await inspect_image(
                fetched.data,
                fetched.mime,
                brief=slot.search_brief or slot.visual_brief,
                caption_hint=result.title,
            )
            log.info(
                "illustrator.vision_web",
                provider=result.provider,
                external_id=result.external_id,
                vision=vision.matches_brief,
                safety=vision.safety,
                reason=vision.reason[:160],
            )
        except Exception as exc:  # noqa: BLE001 - 单张失败不影响其他候选
            log.warning(
                "illustrator.vision_web_failed",
                provider=result.provider,
                external_id=result.external_id,
                error=str(exc)[:250],
            )
        inspected.append(InspectedWeb(result=result, fetched=fetched, vision=vision))
    return inspected


async def _persist_asset_vision(
    workspace_id: UUID, asset_id: UUID, vision: VisionResult
) -> None:
    async with WorkerSession() as session:
        asset = await session.scalar(
            select(MediaAsset).where(
                MediaAsset.id == asset_id,
                MediaAsset.workspace_id == workspace_id,
            )
        )
        if asset is None:
            return
        _apply_vision(asset, vision)
        await session.commit()


def _apply_vision(asset: MediaAsset, vision: VisionResult) -> None:
    asset.vision = vision.to_json()
    asset.vision_checked_at = datetime.now(UTC)
    asset.vision_model = vision.model
    asset.safety_status = vision.safety
    asset.text_in_image = vision.text_in_image
    asset.watermark = vision.watermark
    if vision.caption and (not asset.caption or asset.ai_generated):
        asset.caption = vision.caption


def _combined_score(base: float, vision: VisionResult | None) -> float:
    if vision is None:
        return round(float(base), 4)
    return max(
        round(0.6 * float(base) + 0.4 * vision.matches_brief, 4),
        vision.matches_brief,
    )


def _vision_allows(vision: VisionResult | None) -> bool:
    if vision is None:
        return True
    if vision.safety == "BLOCK":
        return False
    return not (vision.watermark or vision.text_in_image)


async def _save_web_result(
    task: TaskContext, item: InspectedWeb, reason: str
) -> tuple[MediaAsset, str, str, VisionResult | None]:
    result = item.result
    try:
        async with WorkerSession() as session:
            if item.fetched is not None:
                asset, _ = await media_service.save_fetched(
                    session,
                    workspace_id=task.workspace_id,
                    user_id=task.created_by,
                    fetched=item.fetched,
                    provider=result.provider,
                    external_id=result.external_id,
                    source_type="WEB",
                    source_url=result.image_url,
                    source_page_url=result.page_url,
                    source_domain=result.source_domain,
                    source_title=result.title,
                    author=result.author,
                    license_type=result.license_type,
                    license_url=result.license_url,
                    attribution_text=result.attribution_text,
                    caption=result.title,
                    alt_text=result.title,
                    tags=[],
                )
            else:
                asset, _ = await media_service.save_web_result(
                    session,
                    workspace_id=task.workspace_id,
                    user_id=task.created_by,
                    result=result,
                )
            if item.vision is not None:
                _apply_vision(asset, item.vision)
            await session.commit()
        return asset, "WEB", reason, item.vision
    except MediaError as exc:
        raise NonRetryableError(f"网络图片下载失败：{exc}", code="MEDIA_DOWNLOAD_FAILED") from exc

async def _generate(
    task: TaskContext, slot: IllustrationSlot, decision: SlotDecision, reason: str
) -> tuple[MediaAsset, str, VisionResult | None]:
    prompt = with_style_prompt(slot.style_key, decision.generation_prompt or slot.visual_brief)
    try:
        fetched = await generate_image(prompt, aspect_ratio=slot.aspect_ratio)
    except MediaError as exc:
        raise NonRetryableError(f"AI 生图失败：{exc}", code="IMAGE_GENERATION_FAILED") from exc

    vision = None
    if settings.vision_enabled:
        try:
            vision = await inspect_image(
                fetched.data,
                fetched.mime,
                brief=slot.visual_brief,
                caption_hint=slot.purpose,
            )
        except Exception as exc:  # noqa: BLE001 - 生成了但复核失败，仍可入库
            log.warning("illustrator.vision_generated_failed", error=str(exc)[:250])

    async with WorkerSession() as session:
        asset, _ = await media_service.save_fetched(
            session,
            workspace_id=task.workspace_id,
            user_id=task.created_by,
            fetched=fetched,
            provider="ai",
            external_id=None,
            source_type="AI",
            source_url=None,
            source_page_url=None,
            source_domain=None,
            source_title=None,
            author=None,
            license_type="OWNED",
            license_url=None,
            attribution_text="AI 生成插图",
            caption=slot.purpose,
            alt_text=slot.purpose,
            tags=[],
            ai_generated=True,
        )
        if vision is not None:
            _apply_vision(asset, vision)
        await session.commit()
    return asset, "AI", vision

async def _load_content(
    workspace_id: UUID, content_id: UUID, version_number: int | None
) -> tuple[Content, ContentVersion, list[segment_tools.Segment]]:
    async with WorkerSession() as session:
        content = await session.scalar(
            select(Content).where(
                Content.id == content_id,
                Content.workspace_id == workspace_id,
                Content.deleted_at.is_(None),
            )
        )
        if content is None:
            raise NonRetryableError("内容不存在", code="CONTENT_NOT_FOUND")
        number = version_number or content.current_version_number
        version = await session.scalar(
            select(ContentVersion).where(
                ContentVersion.content_id == content.id,
                ContentVersion.workspace_id == workspace_id,
                ContentVersion.version_number == number,
            )
        )
        if version is None:
            raise NonRetryableError("正文版本不存在", code="VERSION_NOT_FOUND")
        segments = _segments(version)
        return content, version, segments


async def _load_slot_context(workspace_id: UUID, slot_id: UUID) -> dict[str, Any]:
    async with WorkerSession() as session:
        slot = await session.scalar(
            select(IllustrationSlot).where(
                IllustrationSlot.id == slot_id,
                IllustrationSlot.workspace_id == workspace_id,
            )
        )
        if slot is None:
            raise NonRetryableError("配图槽位不存在", code="SLOT_NOT_FOUND")
        content = await session.get(Content, slot.content_id)
        version = await session.get(ContentVersion, slot.content_version_id)
        if content is None or version is None:
            raise NonRetryableError("槽位关联的内容或版本不存在", code="CONTENT_NOT_FOUND")
        return {"slot": slot, "content": content, "version": version}


def _fallback_plan(
    segments: list[segment_tools.Segment], max_inline: int
) -> IllustrationPlan:
    if not segments:
        raise NonRetryableError("正文没有可锚定的段落", code="NO_SEGMENTS")
    count = min(max_inline, max(2, len(segments) - 1), 4)
    indexes: list[int] = []
    if len(segments) >= 2:
        indexes.append(1)
    for index in (len(segments) // 2, len(segments) - 1):
        if index not in indexes and len(indexes) < count:
            indexes.append(index)
    for index in range(2, len(segments)):
        if len(indexes) >= count:
            break
        if all(abs(index - item) >= 2 for item in indexes):
            indexes.append(index)
    indexes = sorted(indexes[:count])

    slots: list[PlannedSlot] = [
        PlannedSlot(
            role="COVER",
            purpose="用文章开头最具体的物件/场景建立画面",
            search_brief=_query_from_text(segments[0].text),
            visual_brief=segments[0].text[:160],
            search_queries=[_query_from_text(segments[0].text)],
            aspect_ratio="16:9",
            alt_hint=segments[0].text[:120],
        )
    ]
    for index in indexes:
        text = segments[index].text
        slots.append(
            PlannedSlot(
                role="INLINE",
                anchor_segment_index=index,
                anchor_segment_hash=segments[index].hash,
                purpose="承接这一段的具体画面",
                search_brief=_query_from_text(text),
                visual_brief=text[:160],
                search_queries=[_query_from_text(text)],
                aspect_ratio="16:9",
                alt_hint=text[:120],
            )
        )
    return IllustrationPlan(slots=slots, why_cover="开头物件最具象", style_notes="fallback")


def _ensure_plan_shape(
    plan: IllustrationPlan, segments: list[segment_tools.Segment], max_inline: int
) -> IllustrationPlan:
    covers = [slot for slot in plan.slots if slot.role == "COVER"]
    inlines = [slot for slot in plan.slots if slot.role == "INLINE"]
    if len(covers) != 1:
        plan = _fallback_plan(segments, max_inline)
        covers = [slot for slot in plan.slots if slot.role == "COVER"]
        inlines = [slot for slot in plan.slots if slot.role == "INLINE"]
    if not 2 <= len(inlines) <= 4:
        plan = _fallback_plan(segments, max_inline)
    return plan


def _plan_prompt(
    content: Content,
    version: ContentVersion,
    segments: list[segment_tools.Segment],
    max_inline: int,
    style_key: str = "editorial_film",
) -> str:
    lines = [
        f"标题：{content.title}",
        f"版本：v{version.version_number}",
        f"内文槽位数量：{max_inline}",
        f"画面风格要求：{style_prompt(style_key)}",
        "段落（index / hash / 前 160 字）：",
    ]
    for segment in segments:
        lines.append(
            f"[{segment.index}] {segment.hash} | {segment.text[:160].replace(chr(10), ' ')}"
        )
    lines.append(
        "请按 JSON 输出 slots。封面 anchor_segment_index 和 anchor_segment_hash 必须是 null；"
        "内文必须抄写对应段的 index 与 hash。"
        "每个槽位都要有 search_brief（单主体）和 visual_brief（完整画面）；"
        "visual_brief 必须服从上面的统一画面风格。"
    )
    return "\n".join(lines)


def _decision_prompt(
    content: Content,
    slot: IllustrationSlot,
    version: ContentVersion,
    library: list[InspectedLibrary],
    web_results: list[InspectedWeb],
) -> str:
    lines = [
        f"文章：{content.title}（v{version.version_number}）",
        f"槽位：{slot.role} / {slot.aspect_ratio}",
        f"用途：{slot.purpose}",
        f"画面风格：{style_prompt(slot.style_key)}",
        f"搜图要求（视觉复核用）：{slot.search_brief or slot.visual_brief}",
        f"理想画面（AI 生图用）：{slot.visual_brief}",
        "素材库候选：",
    ]
    if library:
        for library_item in library:
            hit = library_item.hit
            library_vision = library_item.vision
            lines.append(
                f"- asset_id={hit.asset.id} | base={hit.score:.2f} | "
                f"vision={_vision_score(library_vision):.2f} | "
                "caption="
                f"{library_vision.caption if library_vision else (hit.asset.caption or '')} | "
                f"scene={library_vision.scene if library_vision else ''} | "
                f"safety={library_vision.safety if library_vision else 'UNCHECKED'} | "
                f"text={library_vision.text_in_image if library_vision else '?'} | "
                f"watermark={library_vision.watermark if library_vision else '?'} | "
                f"license={hit.asset.license_type} | "
                f"vision_reason={library_vision.reason if library_vision else hit.reason}"
            )
    else:
        lines.append("- 无")
    lines.append("网络候选（Pexels）：")
    if web_results:
        for index, web_item in enumerate(web_results):
            result = web_item.result
            web_vision = web_item.vision
            lines.append(
                f"- web_index={index} | provider={result.provider} | title={result.title or ''} | "
                f"author={result.author or ''} | license={result.license_type} | "
                f"size={result.width}x{result.height} | "
                f"vision={_vision_score(web_vision):.2f} | "
                f"scene={web_vision.scene if web_vision else ''} | "
                f"safety={web_vision.safety if web_vision else 'UNCHECKED'} | "
                f"text={web_vision.text_in_image if web_vision else '?'} | "
                f"watermark={web_vision.watermark if web_vision else '?'} | "
                f"vision_reason={web_vision.reason if web_vision else '未做视觉复核'}"
            )
    else:
        lines.append("- 无")
    lines.append(
        "请输出 SlotDecision：优先 USE_LIBRARY；其次 USE_WEB；都没有就 GENERATE 或 SKIP。"
        "vision 分数低于 0.45、watermark/text=true、safety=BLOCK 的不要选。"
        "最高 vision >= 0.45 时优先用现有图；只有都低于 0.45 才 GENERATE。"
        "不要编造 asset_id / web_index。"
    )
    return "\n".join(lines)

def _pick_inspected_library(
    library: list[InspectedLibrary], asset_id: str | None
) -> InspectedLibrary | None:
    if not asset_id:
        return library[0] if library else None
    try:
        wanted = UUID(str(asset_id))
    except ValueError:
        return None
    for item in library:
        if item.hit.asset.id == wanted:
            return item
    return None


def _pick_inspected_web(
    results: list[InspectedWeb], index: int | None
) -> InspectedWeb | None:
    if index is None:
        return results[0] if results else None
    if 0 <= index < len(results):
        return results[index]
    return None

def _license_allowed(asset: MediaAsset) -> bool:
    if asset.license_type == "ALL_RIGHTS_RESERVED":
        return False
    if asset.license_type == "UNKNOWN":
        return settings.illustration_allow_unknown_license
    return asset.license_type in {
        "OWNED",
        "PUBLIC_DOMAIN",
        "CC0",
        "CC_BY",
        "CC_BY_SA",
        "LICENSE_FREE",
    }


def _queries(slot: IllustrationSlot) -> list[str]:
    values: list[str] = []
    brief = " ".join((slot.search_brief or "").split())[:80]
    if brief:
        values.append(brief)
    for item in slot.search_queries or []:
        text = str(item).strip()
        if text and text not in values:
            values.append(text)
    fallback = " ".join(slot.visual_brief.split())[:80]
    if fallback and fallback not in values:
        values.append(fallback)
    return values or ["article illustration"]


def _orientation(aspect_ratio: str) -> str:
    if aspect_ratio == "1:1":
        return "square"
    return "landscape"


def _query_from_text(text: str) -> str:
    clean = " ".join(text.replace("\n", " ").split())
    return clean[:40] or "article illustration"


def _segments(version: ContentVersion) -> list[segment_tools.Segment]:
    metadata = version.extra_metadata or {}
    stored = metadata.get("segments")
    if isinstance(stored, list) and stored:
        return [
            segment_tools.Segment(
                index=int(item["index"]),
                kind=str(item["kind"]),
                text=str(item["text"]),
                start=0,
                end=len(str(item["text"])),
                hash=str(item["hash"]),
            )
            for item in stored
            if isinstance(item, dict) and "index" in item and "hash" in item and "text" in item
        ]
    return segment_tools.split(version.body)


def _uuid(value: Any, name: str) -> UUID:
    try:
        return UUID(str(value))
    except (TypeError, ValueError) as exc:
        raise NonRetryableError(f"{name} 缺失或非法", code="INVALID_INPUT") from exc


def _int(value: Any) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


__all__ = ["illustrate_content", "illustrate_slot"]

