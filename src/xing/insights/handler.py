"""Worker handlers for profile evidence and opinion-map analysis."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import select

from xing.core.errors import NonRetryableError
from xing.db.worker import WorkerSession
from xing.models.content import Content, ContentVersion
from xing.models.insight import IpInsightSnapshot
from xing.models.profile import IpProfile
from xing.recipes.runtime import run_recipe
from xing.recipes.tool_handlers import measure_style
from xing.schemas.insight import (
    OpinionAnalysisOut,
    OpinionChangeOut,
    OpinionClusterOut,
    OpinionPointRef,
    RawOpinionOutput,
    RawOpinionPoint,
)
from xing.schemas.profile import ProfileCreate, ProfileFields, ProfilePatch
from xing.services import insight_service, ip_profile_service
from xing.worker.context import TaskContext
from xing.worker.handlers import handler

log = structlog.get_logger(__name__)

_WS = re.compile(r"\s+")
_PROFILE_EVIDENCE_FIELDS = (
    "headline",
    "bio",
    "domain",
    "positioning",
    "differentiation",
    "target_audience",
    "audience_pain",
    "business_goal",
    "voice",
)


def _compact(value: object) -> str:
    return _WS.sub("", str(value or ""))


async def _resolve_asset_ids(task: TaskContext) -> list[UUID]:
    raw = task.input.get("asset_ids")
    ids: list[UUID] = []
    if isinstance(raw, list) and raw:
        try:
            ids = [UUID(str(item)) for item in raw][:20]
        except (TypeError, ValueError) as exc:
            raise NonRetryableError("asset_ids 有非法 UUID", code="INVALID_INPUT") from exc
    async with WorkerSession() as session:
        if ids:
            found = set(
                (
                    await session.execute(
                        select(Content.id).where(
                            Content.workspace_id == task.workspace_id,
                            Content.id.in_(ids),
                            Content.deleted_at.is_(None),
                        )
                    )
                )
                .scalars()
                .all()
            )
            ids = [item for item in ids if item in found]
        else:
            ids = list(
                (
                    await session.execute(
                        select(Content.id)
                        .where(
                            Content.workspace_id == task.workspace_id,
                            Content.deleted_at.is_(None),
                            Content.status != "ARCHIVED",
                        )
                        .order_by(Content.updated_at.desc())
                        .limit(20)
                    )
                )
                .scalars()
                .all()
            )
    if not ids:
        raise NonRetryableError("至少需要一篇可用资产", code="NO_ASSETS")
    return ids


async def _asset_sources(workspace_id: UUID, asset_ids: list[UUID]) -> dict[UUID, dict[str, Any]]:
    async with WorkerSession() as session:
        rows = (
            await session.execute(
                select(
                    Content.id,
                    Content.title,
                    Content.created_at,
                    ContentVersion.body,
                    ContentVersion.created_at,
                )
                .join(
                    ContentVersion,
                    (ContentVersion.content_id == Content.id)
                    & (ContentVersion.version_number == Content.current_version_number),
                )
                .where(
                    Content.workspace_id == workspace_id,
                    Content.id.in_(asset_ids),
                    Content.deleted_at.is_(None),
                )
            )
        ).all()
    return {
        row[0]: {
            "title": row[1] or "未命名资产",
            "observed_at": row[2],
            "body": row[3] or "",
            "version_created_at": row[4],
        }
        for row in rows
    }


def _valid_quote(*, asset_id: UUID, quote: str, sources: dict[UUID, dict[str, Any]]) -> bool:
    source = sources.get(asset_id)
    if source is None:
        return False
    needle = _compact(quote)
    return bool(needle) and needle in _compact(source["body"])


async def _validated_profile_evidence(
    *,
    raw: Any,
    asset_ids: list[UUID],
    sources: dict[UUID, dict[str, Any]],
) -> tuple[dict[str, Any], list[str]]:
    evidence: dict[str, list[dict[str, Any]]] = {}
    warnings: list[str] = []
    if not isinstance(raw, dict):
        raw = {}
    for field in _PROFILE_EVIDENCE_FIELDS:
        refs = raw.get(field)
        if not isinstance(refs, list):
            refs = []
        valid: list[dict[str, Any]] = []
        for item in refs:
            if not isinstance(item, dict):
                continue
            try:
                asset_id = UUID(str(item.get("asset_id")))
            except (TypeError, ValueError):
                continue
            quote = str(item.get("quote") or "")
            if asset_id not in asset_ids or not _valid_quote(
                asset_id=asset_id, quote=quote, sources=sources
            ):
                warnings.append(f"{field}: 丢弃无法回指原文的引文")
                continue
            source = sources[asset_id]
            valid.append(
                {
                    "asset_id": str(asset_id),
                    "asset_title": source["title"],
                    "quote": quote,
                    "note": item.get("note"),
                    "observed_at": source["observed_at"].isoformat(),
                }
            )
        evidence[field] = valid
    gaps = [field for field in _PROFILE_EVIDENCE_FIELDS if len(evidence[field]) < 2]
    return evidence, gaps


@handler(insight_service.PROFILE_TASK)
async def derive_profile_evidence(task: TaskContext) -> dict[str, Any]:
    raw_user = task.input.get("user_id")
    if not raw_user:
        raise NonRetryableError("缺少 user_id", code="INVALID_INPUT")
    user_id = UUID(str(raw_user))
    asset_ids = await _resolve_asset_ids(task)
    result = await run_recipe(
        workspace_id=task.workspace_id,
        task_type=task.task_type,
        created_by=task.created_by,
        recipe_key="ip.profile",
        input_data={
            "asset_ids": [str(item) for item in asset_ids],
            **({"instruction": task.input["instruction"]} if task.input.get("instruction") else {}),
        },
        task_id=task.id,
        goal=f"从 {len(asset_ids)} 篇资产反推 IP 画像证据",
        attempt=task.attempt,
    )
    raw = result.output
    fields = ProfileFields.model_validate(
        {key: raw.get(key) for key in ProfileFields.model_fields if key != "voice"}
        | {"voice": raw.get("voice") or {}}
    )
    sources = await _asset_sources(task.workspace_id, asset_ids)
    evidence, gaps = await _validated_profile_evidence(
        raw=raw.get("evidence"), asset_ids=asset_ids, sources=sources
    )
    style = await measure_style(task.workspace_id, {"asset_ids": [str(item) for item in asset_ids]})
    fields.voice = {
        **(raw.get("voice") or {}),
        "metrics": style.get("metrics", {}),
        "traits": style.get("traits", []),
        "top_terms": style.get("top_terms", []),
        "sample_count": style.get("sample_count", len(asset_ids)),
        "confidence": style.get("confidence", 0),
    }
    change_summary = str(task.input.get("change_summary") or "从资产反推带证据的画像草案")
    identity_preserved = False
    derived_name = fields.display_name.strip()
    async with WorkerSession() as session:
        existing_profile = await session.scalar(
            select(IpProfile).where(IpProfile.workspace_id == task.workspace_id)
        )
        existing = existing_profile.id if existing_profile is not None else None
        if (
            existing_profile is not None
            and bool(task.input.get("preserve_identity", True))
            and existing_profile.display_name.strip()
            and derived_name != existing_profile.display_name.strip()
        ):
            # 资产反推经常把研究/模仿对象当成作者本人；已有档案默认保留账号名。
            fields = fields.model_copy(update={"display_name": existing_profile.display_name})
            identity_preserved = True
            log.info(
                "insights.profile_identity_preserved",
                workspace_id=str(task.workspace_id),
                existing=existing_profile.display_name,
                derived=derived_name,
            )
        if existing is None:
            profile = await ip_profile_service.create_profile(
                session,
                workspace_id=task.workspace_id,
                user_id=user_id,
                payload=ProfileCreate(**fields.model_dump(), change_summary=change_summary),
                evidence=evidence,
                evidence_gaps=gaps,
            )
        else:
            profile = await ip_profile_service.patch_profile(
                session,
                workspace_id=task.workspace_id,
                profile_id=existing,
                user_id=user_id,
                payload=ProfilePatch(**fields.model_dump(), change_summary=change_summary),
                evidence=evidence,
                evidence_gaps=gaps,
            )
    log.info(
        "insights.profile_derived",
        profile_id=str(profile.id),
        version=profile.current_version_number,
        gaps=len(gaps),
        recipe_run_id=str(result.id),
    )
    return {
        "profile_id": str(profile.id),
        "version": profile.current_version_number,
        "evidence_gaps": gaps,
        "identity_preserved": identity_preserved,
        "derived_display_name": derived_name,
        "recipe_run_id": str(result.id) if result.id else None,
    }


def _point(
    raw: RawOpinionPoint, sources: dict[UUID, dict[str, Any]], warnings: list[str]
) -> OpinionPointRef | None:
    try:
        asset_id = UUID(raw.asset_id)
    except ValueError:
        warnings.append("观点引用了非法 asset_id")
        return None
    source = sources.get(asset_id)
    if source is None or not _valid_quote(asset_id=asset_id, quote=raw.quote, sources=sources):
        warnings.append("观点引文无法回指原文，已丢弃")
        return None
    return OpinionPointRef(
        content_id=asset_id,
        title=source["title"],
        observed_at=source["observed_at"],
        statement=raw.statement,
        quote=raw.quote,
    )


@handler(insight_service.OPINION_TASK)
async def analyze_opinion_map(task: TaskContext) -> dict[str, Any]:
    asset_ids = await _resolve_asset_ids(task)
    result = await run_recipe(
        workspace_id=task.workspace_id,
        task_type=task.task_type,
        created_by=task.created_by,
        recipe_key="ip.opinion_map",
        input_data={"asset_ids": [str(item) for item in asset_ids]},
        task_id=task.id,
        goal=f"分析 {len(asset_ids)} 篇资产的观点聚类与变化",
        attempt=task.attempt,
    )
    raw = RawOpinionOutput.model_validate(result.output)
    sources = await _asset_sources(task.workspace_id, asset_ids)
    warnings: list[str] = []
    cluster_points: dict[str, list[OpinionPointRef]] = {}
    cluster_labels: dict[str, tuple[str, str]] = {}
    for cluster in raw.clusters:
        points = [
            point
            for item in cluster.points
            if (point := _point(item, sources, warnings)) is not None
        ]
        if not points:
            continue
        points.sort(key=lambda item: item.observed_at)
        cluster_points[cluster.cluster_key] = points
        cluster_labels[cluster.cluster_key] = (cluster.label, cluster.summary)

    changes: list[OpinionChangeOut] = []
    change_types: dict[str, str] = {}
    for change in raw.changes:
        if change.cluster_key not in cluster_points:
            continue
        before = _point(change.before, sources, warnings)
        after = _point(change.after, sources, warnings)
        if before is None or after is None or before.observed_at > after.observed_at:
            warnings.append("变化两侧时间顺序无效，已丢弃")
            continue
        change_types[change.cluster_key] = change.change_type
        changes.append(
            OpinionChangeOut(
                cluster_key=change.cluster_key,
                change_type=change.change_type,
                reason=change.reason,
                before=before,
                after=after,
            )
        )

    clusters: list[OpinionClusterOut] = []
    all_points: dict[tuple[UUID, str], OpinionPointRef] = {}
    for key, points in cluster_points.items():
        label, summary = cluster_labels[key]
        for point in points:
            all_points[(point.content_id, point.quote)] = point
        clusters.append(
            OpinionClusterOut(
                cluster_key=key,
                label=label,
                summary=summary,
                point_count=len(points),
                first_seen_at=points[0].observed_at,
                last_seen_at=points[-1].observed_at,
                current_statement=points[-1].statement,
                trend=change_types.get(key, "STABLE"),  # type: ignore[arg-type]
            )
        )
    now = datetime.now(UTC)
    payload = OpinionAnalysisOut(
        asset_ids=asset_ids,
        clusters=clusters,
        changes=changes,
        points=list(all_points.values()),
        warnings=warnings,
        recipe_run_id=result.id,
        created_at=now,
    )
    async with WorkerSession() as session:
        row = IpInsightSnapshot(
            workspace_id=task.workspace_id,
            kind="OPINION_MAP",
            data=payload.model_dump(mode="json"),
            recipe_run_id=result.id,
        )
        session.add(row)
        await session.commit()
        await session.refresh(row)
    log.info(
        "insights.opinion_map",
        snapshot_id=str(row.id),
        clusters=len(clusters),
        changes=len(changes),
        warnings=len(warnings),
    )
    return {
        "snapshot_id": str(row.id),
        "clusters": len(clusters),
        "changes": len(changes),
        "warnings": len(warnings),
        "recipe_run_id": str(result.id) if result.id else None,
    }
