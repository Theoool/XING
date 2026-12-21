"""Worker handler: run variant.post and persist the generated child asset."""

from __future__ import annotations

import re
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import select

from xing.creative import diversity
from xing.db.worker import WorkerSession
from xing.models.asset import AssetEvent
from xing.models.content import Content, ContentStatus, ContentVersion
from xing.models.taxonomy import ContentAssetTag
from xing.recipes.runtime import run_recipe
from xing.recipes.tool_gateway import call_tool
from xing.services import voice_service
from xing.style import shape
from xing.style.reuse import reuse_report
from xing.style.slop import scan as scan_slop
from xing.worker.context import TaskContext
from xing.worker.handlers import handler

log = structlog.get_logger(__name__)

#: 传给配方 input.voice 的长度上限（与 recipe input_schema 的 maxLength 一致）。
VOICE_MAX_CHARS = 6000

#: 同组同类型变体的结构相似度 ≥ 此值 → 视为同质化（拒收）。
SIBLING_SHAPE_LIMIT = 0.85
#: 进入 metadata 的 WARN 阈值。
SIBLING_SHAPE_WARN = 0.70
#: 结构签名最少要有这么多信息量（段落数 + 2×小标题数）；再短就不可靠。
SIBLING_SHAPE_MIN_SIGNAL = 3
#: 短文本兜底：8-gram 包含率阈值。
SIBLING_TEXT_COPY = 0.60
SIBLING_TEXT_WARN = 0.35


async def _voice_section(task: TaskContext, asset_type: str) -> str:
    """作者声音档案；取不到就空串，不挡变体生成。"""
    try:
        async with WorkerSession() as session:
            text = await voice_service.style_section(
                session, workspace_id=task.workspace_id, content_type=asset_type
            )
        return (text or "")[:VOICE_MAX_CHARS]
    except Exception as exc:  # noqa: BLE001 - 风格取不到不能挡住变体生成
        log.warning("variant.voice_unavailable", error=str(exc)[:200])
        return ""


def _shape_signal(signature: dict[str, Any]) -> int:
    """结构签名的信息量：段落数 + 2×小标题数。"""
    kinds = signature.get("paragraph_kinds") or []
    heads = signature.get("headings") or []
    return len(kinds) + 2 * len(heads)


async def _sibling_shape_report(
    session: Any,
    *,
    workspace_id: UUID,
    group_id: UUID,
    asset_type: str,
    body: str,
) -> dict[str, Any]:
    """新变体与同组同类型兄弟变体的结构相似度。

    只比同一 ``asset_type``：POST 与 NOTE 本来就是两种文体，互比段落节律
    只会误报。签名太短（两条 300 字短帖都是「一段」）时形状相似度不可靠，
    退回到 8-gram 包含率兜底。``level == COPY`` 时调用方拒收。
    """
    rows = (
        await session.execute(
            select(Content.id, Content.title, ContentVersion.body)
            .join(
                ContentVersion,
                (ContentVersion.content_id == Content.id)
                & (ContentVersion.version_number == Content.current_version_number),
            )
            .where(
                Content.workspace_id == workspace_id,
                Content.deleted_at.is_(None),
                Content.variant_group_id == group_id,
                Content.asset_type == asset_type,
            )
        )
    ).all()
    current = shape.signature(body)
    worst: dict[str, Any] | None = None
    for sibling_id, title, sibling_body in rows:
        text = str(sibling_body or "")
        candidate = shape.signature(text)
        score = shape.similarity(current, candidate)
        overlap = diversity.similarity(body, text)
        signal = min(_shape_signal(current), _shape_signal(candidate))
        rank = max(score if signal >= SIBLING_SHAPE_MIN_SIGNAL else 0.0, overlap)
        if worst is None or rank > worst["rank"]:
            worst = {
                "rank": rank,
                "score": score,
                "text_overlap": overlap,
                "signal": signal,
                "sibling_id": str(sibling_id),
                "sibling_title": str(title or ""),
            }
    if worst is None:
        return {
            "level": "OK",
            "compared": 0,
            "score": 0.0,
            "text_overlap": 0.0,
            "signal": 0,
            "sibling_id": "",
            "sibling_title": "",
            "threshold": SIBLING_SHAPE_LIMIT,
        }
    enough = worst["signal"] >= SIBLING_SHAPE_MIN_SIGNAL
    copy = (enough and worst["score"] >= SIBLING_SHAPE_LIMIT) or (
        worst["text_overlap"] >= SIBLING_TEXT_COPY
    )
    warn = (enough and worst["score"] >= SIBLING_SHAPE_WARN) or (
        worst["text_overlap"] >= SIBLING_TEXT_WARN
    )
    if copy:
        level = "COPY"
    elif warn:
        level = "WARN"
    elif not enough:
        level = "LOW_SIGNAL"
    else:
        level = "OK"
    return {
        "level": level,
        "compared": len(rows),
        "score": worst["score"],
        "text_overlap": worst["text_overlap"],
        "signal": worst["signal"],
        "sibling_id": worst["sibling_id"],
        "sibling_title": worst["sibling_title"],
        "threshold": SIBLING_SHAPE_LIMIT,
    }


def _content_type_for(asset_type: str) -> str:
    return {"SCRIPT": "VIDEO_SCRIPT", "AUDIO": "AUDIO", "POST": "POST"}.get(asset_type, "ARTICLE")


def _collect_quotes(value: Any, path: str = "$") -> list[tuple[str, str]]:
    """Return every value stored under a field literally named ``quote``."""
    found: list[tuple[str, str]] = []
    if isinstance(value, dict):
        for key, item in value.items():
            child_path = f"{path}.{key}"
            if key == "quote":
                found.append((child_path, str(item)))
            else:
                found.extend(_collect_quotes(item, child_path))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            found.extend(_collect_quotes(item, f"{path}[{index}]"))
    return found


def _compact(text: str) -> str:
    return re.sub(r"\s+", "", text or "")


@handler("write_variant")
async def write_variant(task: TaskContext) -> dict[str, Any]:
    raw_parent = task.input.get("source_asset_id")
    raw_user = task.input.get("user_id")
    if not raw_parent or not raw_user:
        raise ValueError("write_variant 需要 source_asset_id 和 user_id")
    parent_id = UUID(str(raw_parent))
    user_id = UUID(str(raw_user))
    recipe_key = str(task.input.get("recipe_key") or "variant.post")
    asset_type = str(task.input.get("asset_type") or "POST")

    async with WorkerSession() as session:
        existing = (
            await session.execute(
                select(Content, ContentVersion)
                .join(
                    ContentVersion,
                    (ContentVersion.content_id == Content.id)
                    & (ContentVersion.version_number == Content.current_version_number),
                )
                .where(
                    Content.workspace_id == task.workspace_id,
                    Content.source_task_id == task.id,
                    Content.deleted_at.is_(None),
                )
                .limit(1)
            )
        ).first()
        if existing is not None:
            content, version = existing
            return {
                "content_id": str(content.id),
                "parent_asset_id": (
                    str(content.parent_asset_id) if content.parent_asset_id else ""
                ),
                "variant_group_id": (
                    str(content.variant_group_id) if content.variant_group_id else ""
                ),
                "recipe_run_id": str((version.extra_metadata or {}).get("recipe_run_id") or ""),
                "reused": True,
            }

    raw_params = task.input.get("params")
    params = dict(raw_params) if isinstance(raw_params, dict) else {}
    params.pop("source_asset_id", None)
    params.setdefault("target_format", asset_type)
    recipe_input: dict[str, Any] = {"source_asset_id": str(parent_id), **params}
    voice = await _voice_section(task, asset_type)
    if voice:
        recipe_input["voice"] = voice
    result = await run_recipe(
        workspace_id=task.workspace_id,
        task_type=task.task_type,
        created_by=task.created_by,
        recipe_key=recipe_key,
        input_data=recipe_input,
        task_id=task.id,
        goal=f"生成 {asset_type} 变体: {parent_id}",
        attempt=task.attempt,
    )

    output = result.output
    title = str(output["title"])[:300]
    body = str(output["body"])
    facts_used = output.get("facts_used", [])
    if not isinstance(facts_used, list) or not facts_used:
        raise ValueError("变体没有引用任何母文事实")
    async with WorkerSession() as session:
        parent = await session.scalar(
            select(Content).where(
                Content.id == parent_id,
                Content.workspace_id == task.workspace_id,
                Content.deleted_at.is_(None),
            )
        )
        if parent is None:
            raise ValueError("母资产不存在或不属于当前工作区")
        parent_version = await session.scalar(
            select(ContentVersion)
            .where(
                ContentVersion.content_id == parent.id,
                ContentVersion.workspace_id == task.workspace_id,
            )
            .order_by(ContentVersion.version_number.desc())
            .limit(1)
        )
        if parent_version is None:
            raise ValueError("母资产没有正文版本")
        source_text = _compact(parent_version.body)
        bad_quotes = [
            str(item.get("quote", ""))
            for item in facts_used
            if not isinstance(item, dict)
            or not str(item.get("quote", "")).strip()
            or _compact(str(item.get("quote", ""))) not in source_text
        ]
        if bad_quotes:
            raise ValueError(f"变体引文不能回指母文: {bad_quotes[:3]}")

        fact_quotes = {
            _compact(str(item.get("quote", "")))
            for item in facts_used
            if isinstance(item, dict) and str(item.get("quote", "")).strip()
        }
        nested_quotes = _collect_quotes(output)
        unknown_quotes = [
            f"{path}={quote!r}"
            for path, quote in nested_quotes
            if not quote.strip() or _compact(quote) not in fact_quotes
        ]
        if unknown_quotes:
            raise ValueError(f"变体引文不在 facts_used 中: {unknown_quotes[:3]}")

        # 引用能回指只证明「没编」，不证明「不是缩写」。整块照搬母文（连续
        # 24 字以上同文，引号里的直接引语除外）的变体直接拒收，让模型重来。
        reuse = reuse_report(source=parent_version.body, variant=body)
        if reuse["level"] == "COPY":
            raise ValueError(
                f"变体大面积复用母文（连续 {reuse['longest_common_run']} 字相同）: "
                f"{reuse['longest_common_text'][:30]}"
            )
        slop = scan_slop(body)

        # 跨变体同质化：同一 variant_group 里已有同类变体时，结构不能是同一个模子。
        group_id = parent.variant_group_id or parent.id
        sibling_shape = await _sibling_shape_report(
            session,
            workspace_id=task.workspace_id,
            group_id=group_id,
            asset_type=asset_type,
            body=body,
        )
        if sibling_shape["level"] == "COPY":
            raise ValueError(
                f"同组变体结构过于相似（{sibling_shape['score']:.2f}）: "
                f"{sibling_shape['sibling_title']}"
            )

        # Fact check is a system-owned guard. It is recorded as a Tool call, but
        # it is not left to the model to choose; a technical failure is marked
        # unchecked and never blocks saving the variant.
        try:
            fact_check = await call_tool(
                workspace_id=task.workspace_id,
                run_id=result.run_id,
                recipe_run_id=result.id,
                tool_key="fact.check",
                payload={"source_asset_id": str(parent.id), "output": output},
                allowlist=("fact.check",),
            )
        except Exception as exc:
            fact_check = {
                "checked": False,
                "error": {"code": type(exc).__name__, "message": str(exc)[:1000]},
            }

        child = Content(
            workspace_id=task.workspace_id,
            source_task_id=task.id,
            title=title,
            asset_type=asset_type,
            asset_kind="DERIVED",
            summary=parent.summary,
            content_type=_content_type_for(asset_type),
            status=ContentStatus.DRAFT,
            visibility=parent.visibility,
            language=parent.language,
            source_type="GENERATED",
            source_ref=f"variant_of:{parent.id}",
            parent_asset_id=parent.id,
            variant_group_id=group_id,
            collection_id=(
                UUID(str(task.input["collection_id"]))
                if task.input.get("collection_id")
                else parent.collection_id
            ),
            current_version_number=1,
            lock_version=0,
            created_by=user_id,
        )
        session.add(child)
        await session.flush()
        session.add(
            ContentVersion(
                workspace_id=task.workspace_id,
                content_id=child.id,
                source_task_id=task.id,
                version_number=1,
                title=title,
                body=body,
                change_summary=f"配方变体 {recipe_key}",
                extra_metadata={
                    "variant_of": str(parent.id),
                    "recipe_key": recipe_key,
                    "recipe_run_id": str(result.id),
                    "facts_used": output.get("facts_used", []),
                    "self_check": output.get("self_check", {}),
                    "platform_fields": output.get("platform_fields", {}),
                    "fact_check": fact_check,
                    "reuse": reuse,
                    "sibling_shape": sibling_shape,
                    "slop": {
                        "score": int(slop["score"]),
                        "risk": str(slop["risk"]),
                        "hits": len(slop["hits"]),
                    },
                    "form_payload": {
                        key: value
                        for key, value in output.items()
                        if key
                        not in {"title", "body", "facts_used", "self_check", "platform_fields"}
                    },
                },
                created_by=user_id,
            )
        )
        parent_tags = (
            (
                await session.execute(
                    select(ContentAssetTag).where(
                        ContentAssetTag.workspace_id == task.workspace_id,
                        ContentAssetTag.content_id == parent.id,
                    )
                )
            )
            .scalars()
            .all()
        )
        session.add_all(
            [
                ContentAssetTag(
                    workspace_id=task.workspace_id,
                    content_id=child.id,
                    tag_id=tag.tag_id,
                    confidence=tag.confidence,
                    source=tag.source,
                )
                for tag in parent_tags
            ]
        )
        session.add(
            AssetEvent(
                workspace_id=task.workspace_id,
                content_id=child.id,
                event_type="VARIANT_CREATED",
                payload={
                    "parent_asset_id": str(parent.id),
                    "variant_group_id": str(group_id),
                    "asset_type": asset_type,
                    "recipe_key": recipe_key,
                    "recipe_run_id": str(result.id),
                },
            )
        )
        await session.commit()
        child_id = child.id

    log.info(
        "variant.created",
        parent_id=str(parent_id),
        child_id=str(child_id),
        recipe=recipe_key,
        recipe_run_id=str(result.id),
    )
    return {
        "content_id": str(child_id),
        "parent_asset_id": str(parent_id),
        "variant_group_id": str(group_id),
        "recipe_run_id": str(result.id),
    }
