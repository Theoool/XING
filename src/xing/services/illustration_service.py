"""成稿配图：槽位、候选、选择与重跑。"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID, uuid4

import structlog
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.agents.illustration_schemas import IllustrationPlan, PlannedSlot
from xing.content import segments as segment_tools
from xing.core.errors import ApiError
from xing.models.content import Content, ContentVersion
from xing.models.media import IllustrationCandidate, IllustrationSlot, MediaAsset
from xing.schemas.conversation import TaskRef
from xing.schemas.media import (
    IllustrationCandidateOut,
    IllustrationListOut,
    IllustrationRunIn,
    IllustrationSelectOut,
    IllustrationSlotOut,
    IllustrationSlotPatch,
)
from xing.schemas.task import TaskCreate
from xing.services import media_service, task_service

log = structlog.get_logger(__name__)


async def enqueue_run(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    content_id: UUID,
    payload: IllustrationRunIn,
) -> TaskRef:
    content, version = await _load_version(
        session,
        workspace_id=workspace_id,
        content_id=content_id,
        version_number=payload.version_number,
    )
    task = await task_service.create_task(
        session,
        workspace_id=workspace_id,
        created_by=user_id,
        payload=TaskCreate(
            task_type="illustrate_content",
            input={
                "content_id": str(content.id),
                "version_number": version.version_number,
                "max_inline": payload.max_inline,
                "style_key": payload.style_key,
                "source_preference": payload.source_preference,
                "auto_attach": payload.auto_attach,
            },
            dedup_key=(
                None
                if payload.force
                else f"content:{content.id}:illustrations:v{version.version_number}"
            ),
            assigned_agent="illustrator",
        ),
    )
    return TaskRef(task_id=task.id, dedup_key=task.dedup_key)


async def enqueue_slot_rerun(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    slot_id: UUID,
    instruction: str | None = None,
) -> TaskRef:
    slot = await session.scalar(
        select(IllustrationSlot).where(
            IllustrationSlot.id == slot_id,
            IllustrationSlot.workspace_id == workspace_id,
        )
    )
    if slot is None:
        raise ApiError(404, "SLOT_NOT_FOUND", "配图槽位不存在")
    task = await task_service.create_task(
        session,
        workspace_id=workspace_id,
        created_by=user_id,
        payload=TaskCreate(
            task_type="illustrate_slot",
            input={
                "slot_id": str(slot.id),
                "auto_attach": True,
                "instruction": instruction,
            },
            dedup_key=None,
            assigned_agent="illustrator",
        ),
    )
    return TaskRef(task_id=task.id)


async def plan_slots(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    content_id: UUID,
    version: ContentVersion,
    plan: IllustrationPlan,
    style_key: str,
    source_preference: str,
    user_id: UUID | None,
) -> tuple[UUID, list[IllustrationSlot]]:
    segments = _segments(version)
    normalized = _normalize_plan(plan, segments)

    await session.execute(
        delete(IllustrationSlot).where(
            IllustrationSlot.workspace_id == workspace_id,
            IllustrationSlot.content_id == content_id,
            IllustrationSlot.content_version_id == version.id,
        )
    )

    plan_id = uuid4()
    slots: list[IllustrationSlot] = []
    for order, item in enumerate(normalized):
        slot = IllustrationSlot(
            workspace_id=workspace_id,
            content_id=content_id,
            content_version_id=version.id,
            plan_id=plan_id,
            slot_key="cover" if item.role == "COVER" else f"inline_{order:02d}",
            role=item.role,
            anchor_segment_index=item.anchor_segment_index,
            anchor_segment_hash=item.anchor_segment_hash,
            sort_order=order,
            purpose=item.purpose,
            search_brief=item.search_brief,
            visual_brief=item.visual_brief,
            search_queries=item.search_queries,
            source_preference=source_preference,
            style_key=style_key,
            aspect_ratio=item.aspect_ratio,
            status="PLANNED",
            created_by=user_id,
        )
        session.add(slot)
        slots.append(slot)
    await session.flush()
    return plan_id, slots


def _normalize_plan(
    plan: IllustrationPlan, segments: list[segment_tools.Segment]
) -> list[PlannedSlot]:
    covers = [slot for slot in plan.slots if slot.role == "COVER"]
    inlines = [slot for slot in plan.slots if slot.role == "INLINE"]
    if len(covers) != 1:
        raise ApiError(422, "INVALID_PLAN", "配图方案必须且只能有一个封面")
    if not 2 <= len(inlines) <= 4:
        raise ApiError(422, "INVALID_PLAN", "内文配图需要 2~4 个槽位")

    used: set[int] = set()
    normalized_inlines: list[PlannedSlot] = []
    for slot in inlines:
        index = slot.anchor_segment_index
        if index is None or not 0 <= index < len(segments):
            raise ApiError(422, "INVALID_ANCHOR", f"锚点越界：{index}")
        if index in used:
            raise ApiError(422, "INVALID_ANCHOR", f"同一段不能放两张内文图：{index}")
        used.add(index)
        actual = segments[index]
        normalized_inlines.append(
            slot.model_copy(
                update={
                    "anchor_segment_index": index,
                    "anchor_segment_hash": actual.hash,
                    "search_brief": (slot.search_brief or slot.visual_brief).strip()[:300],
                }
            )
        )
    indexes = sorted(used)
    for left, right in zip(indexes, indexes[1:], strict=False):
        if right - left < 2:
            raise ApiError(422, "INVALID_ANCHOR", "内文配图不能落在相邻段落")

    cover = covers[0].model_copy(
        update={
            "anchor_segment_index": None,
            "anchor_segment_hash": None,
            "search_brief": (covers[0].search_brief or covers[0].visual_brief).strip()[:300],
        }
    )
    normalized_inlines.sort(key=lambda item: int(item.anchor_segment_index or 0))
    return [cover, *normalized_inlines]


async def list_illustrations(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    content_id: UUID,
    version_number: int | None = None,
) -> IllustrationListOut:
    content, version = await _load_version(
        session,
        workspace_id=workspace_id,
        content_id=content_id,
        version_number=version_number,
    )
    segments = _segments(version)
    slots = list(
        (
            await session.execute(
                select(IllustrationSlot)
                .where(
                    IllustrationSlot.workspace_id == workspace_id,
                    IllustrationSlot.content_id == content.id,
                    IllustrationSlot.content_version_id == version.id,
                )
                .order_by(IllustrationSlot.sort_order.asc())
            )
        )
        .scalars()
        .all()
    )
    slot_ids = [slot.id for slot in slots]
    candidates = (
        list(
            (
                await session.execute(
                    select(IllustrationCandidate, MediaAsset)
                    .join(MediaAsset, MediaAsset.id == IllustrationCandidate.media_asset_id)
                    .where(
                        IllustrationCandidate.workspace_id == workspace_id,
                        IllustrationCandidate.slot_id.in_(slot_ids),
                    )
                    .order_by(
                        IllustrationCandidate.rank.asc(),
                        IllustrationCandidate.created_at.asc(),
                    )
                )
            ).all()
        )
        if slot_ids
        else []
    )
    grouped: dict[UUID, list[IllustrationCandidateOut]] = {}
    for candidate, asset in candidates:
        grouped.setdefault(candidate.slot_id, []).append(
            IllustrationCandidateOut(
                id=candidate.id,
                media_asset_id=candidate.media_asset_id,
                source_type=candidate.source_type,
                score=float(candidate.score),
                reason=candidate.reason,
                rank=candidate.rank,
                status=candidate.status,
                vision_score=(
                    float(candidate.vision_score)
                    if candidate.vision_score is not None
                    else None
                ),
                vision_reason=candidate.vision_reason,
                media=await media_service.to_out(asset),
            )
        )

    return IllustrationListOut(
        content_id=content.id,
        version_number=version.version_number,
        version_id=version.id,
        plan_id=slots[0].plan_id if slots else None,
        slots=[
            IllustrationSlotOut(
                id=slot.id,
                content_id=slot.content_id,
                content_version_id=slot.content_version_id,
                slot_key=slot.slot_key,
                role=slot.role,
                anchor_segment_index=slot.anchor_segment_index,
                anchor_segment_hash=slot.anchor_segment_hash,
                anchor_text=(
                    segments[slot.anchor_segment_index].text
                    if slot.anchor_segment_index is not None
                    and 0 <= slot.anchor_segment_index < len(segments)
                    else None
                ),
                purpose=slot.purpose,
                search_brief=slot.search_brief,
                visual_brief=slot.visual_brief,
                search_queries=list(slot.search_queries or []),
                source_preference=slot.source_preference,
                style_key=slot.style_key,
                aspect_ratio=slot.aspect_ratio,
                status=slot.status,
                selected_candidate_id=slot.selected_candidate_id,
                candidates=grouped.get(slot.id, []),
            )
            for slot in slots
        ],
    )


async def attach_candidate(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    slot_id: UUID,
    asset: MediaAsset,
    source_type: str,
    score: float,
    reason: str,
    rank: int = 0,
    auto_select: bool = False,
    vision_score: float | None = None,
    vision_reason: str | None = None,
    vision_checked: bool = False,
) -> IllustrationCandidate:
    candidate = await session.scalar(
        select(IllustrationCandidate).where(
            IllustrationCandidate.workspace_id == workspace_id,
            IllustrationCandidate.slot_id == slot_id,
            IllustrationCandidate.media_asset_id == asset.id,
        )
    )
    if candidate is None:
        candidate = IllustrationCandidate(
            workspace_id=workspace_id,
            slot_id=slot_id,
            media_asset_id=asset.id,
            source_type=source_type,
            score=Decimal(str(round(score, 4))),
            reason=reason,
            rank=rank,
            status="CANDIDATE",
            vision_score=(
                Decimal(str(round(vision_score, 4)))
                if vision_score is not None
                else None
            ),
            vision_reason=vision_reason,
            vision_checked_at=datetime.now(UTC) if vision_checked else None,
        )
        session.add(candidate)
        await session.flush()
    else:
        candidate.score = Decimal(str(round(score, 4)))
        candidate.reason = reason
        candidate.rank = rank
        candidate.status = "CANDIDATE"
        candidate.vision_score = (
            Decimal(str(round(vision_score, 4))) if vision_score is not None else None
        )
        candidate.vision_reason = vision_reason
        if vision_checked:
            candidate.vision_checked_at = datetime.now(UTC)

    slot = await session.get(IllustrationSlot, slot_id)
    if slot is not None:
        slot.status = "CANDIDATES_READY"
        if auto_select and slot.selected_candidate_id is None:
            slot.selected_candidate_id = candidate.id
            slot.status = "SELECTED"
            candidate.status = "SELECTED"
        slot.updated_at = datetime.now(UTC)
    await session.flush()
    return candidate


async def select_candidate(
    session: AsyncSession, *, workspace_id: UUID, candidate_id: UUID
) -> IllustrationSelectOut:
    candidate = await session.scalar(
        select(IllustrationCandidate).where(
            IllustrationCandidate.id == candidate_id,
            IllustrationCandidate.workspace_id == workspace_id,
        )
    )
    if candidate is None:
        raise ApiError(404, "CANDIDATE_NOT_FOUND", "候选图不存在")
    slot = await session.get(IllustrationSlot, candidate.slot_id)
    if slot is None or slot.workspace_id != workspace_id:
        raise ApiError(404, "SLOT_NOT_FOUND", "配图槽位不存在")
    if candidate.status == "FAILED":
        raise ApiError(409, "CANDIDATE_FAILED", "这张候选图不可用")

    await session.execute(
        IllustrationCandidate.__table__.update()
        .where(
            IllustrationCandidate.slot_id == slot.id,
            IllustrationCandidate.status == "SELECTED",
        )
        .values(status="CANDIDATE")
    )
    candidate.status = "SELECTED"
    slot.selected_candidate_id = candidate.id
    slot.status = "SELECTED"
    slot.updated_at = datetime.now(UTC)
    await session.flush()
    return IllustrationSelectOut(
        slot_id=slot.id, candidate_id=candidate.id, status=slot.status
    )


async def reject_candidate(
    session: AsyncSession, *, workspace_id: UUID, candidate_id: UUID
) -> IllustrationSelectOut:
    candidate = await session.scalar(
        select(IllustrationCandidate).where(
            IllustrationCandidate.id == candidate_id,
            IllustrationCandidate.workspace_id == workspace_id,
        )
    )
    if candidate is None:
        raise ApiError(404, "CANDIDATE_NOT_FOUND", "候选图不存在")
    slot = await session.get(IllustrationSlot, candidate.slot_id)
    if slot is None or slot.workspace_id != workspace_id:
        raise ApiError(404, "SLOT_NOT_FOUND", "配图槽位不存在")
    candidate.status = "REJECTED"
    if slot.selected_candidate_id == candidate.id:
        slot.selected_candidate_id = None
        slot.status = "CANDIDATES_READY"
    slot.updated_at = datetime.now(UTC)
    await session.flush()
    return IllustrationSelectOut(
        slot_id=slot.id, candidate_id=candidate.id, status=slot.status
    )


async def patch_slot(
    session: AsyncSession, *, workspace_id: UUID, slot_id: UUID, payload: IllustrationSlotPatch
) -> IllustrationSlotOut:
    slot = await session.scalar(
        select(IllustrationSlot).where(
            IllustrationSlot.id == slot_id,
            IllustrationSlot.workspace_id == workspace_id,
        )
    )
    if slot is None:
        raise ApiError(404, "SLOT_NOT_FOUND", "配图槽位不存在")

    data = payload.model_dump(exclude_unset=True)
    version = await session.get(ContentVersion, slot.content_version_id)
    if version is None:
        raise ApiError(404, "VERSION_NOT_FOUND", "正文版本不存在")
    if "anchor_segment_index" in data or "anchor_segment_hash" in data:
        segments = _segments(version)
        index = data.get("anchor_segment_index", slot.anchor_segment_index)
        if slot.role == "INLINE":
            if index is None or not 0 <= int(index) < len(segments):
                raise ApiError(422, "INVALID_ANCHOR", "锚点越界")
            slot.anchor_segment_index = int(index)
            slot.anchor_segment_hash = segments[int(index)].hash

    if "purpose" in data and data["purpose"] is not None:
        slot.purpose = str(data["purpose"])
    if "search_brief" in data and data["search_brief"] is not None:
        slot.search_brief = str(data["search_brief"])
    if "visual_brief" in data and data["visual_brief"] is not None:
        slot.visual_brief = str(data["visual_brief"])
    if "search_queries" in data and data["search_queries"] is not None:
        slot.search_queries = list(data["search_queries"])
    if "source_preference" in data and data["source_preference"] is not None:
        slot.source_preference = str(data["source_preference"])
    if "aspect_ratio" in data and data["aspect_ratio"] is not None:
        slot.aspect_ratio = str(data["aspect_ratio"])
    if "sort_order" in data and data["sort_order"] is not None:
        slot.sort_order = int(data["sort_order"])
    if data.get("status") in {"SKIPPED", "PLANNED"}:
        slot.status = str(data["status"])
    slot.updated_at = datetime.now(UTC)
    await session.flush()
    result = await list_illustrations(
        session,
        workspace_id=workspace_id,
        content_id=slot.content_id,
        version_number=version.version_number,
    )
    return next(item for item in result.slots if item.id == slot.id)


async def _load_version(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    content_id: UUID,
    version_number: int | None,
) -> tuple[Content, ContentVersion]:
    content = await session.scalar(
        select(Content).where(
            Content.id == content_id,
            Content.workspace_id == workspace_id,
            Content.deleted_at.is_(None),
        )
    )
    if content is None:
        raise ApiError(404, "CONTENT_NOT_FOUND", "内容不存在")
    number = version_number or content.current_version_number
    version = await session.scalar(
        select(ContentVersion).where(
            ContentVersion.content_id == content.id,
            ContentVersion.workspace_id == workspace_id,
            ContentVersion.version_number == number,
        )
    )
    if version is None:
        raise ApiError(404, "VERSION_NOT_FOUND", "正文版本不存在")
    return content, version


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


__all__ = [
    "attach_candidate",
    "enqueue_run",
    "enqueue_slot_rerun",
    "list_illustrations",
    "patch_slot",
    "plan_slots",
    "reject_candidate",
    "select_candidate",
]
