"""周复盘：本周表现 → 未闭环 → 候选原子 → 一条建议。

第一版**只输出候选**，不输出「哪个模板更好」。样本量按栏目 × 结构分桶后
常常每格一篇，那是噪声，不是结论。可复用段落也只写进 ``INBOX`` 且
``origin='RETRO'``、``confirmed_by_user=false``，等人确认。
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from math import ceil
from statistics import median
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.config import settings
from xing.db.worker import WorkerSession
from xing.models.content import Approval, Content, ContentVersion
from xing.models.digest import DailyDigest
from xing.models.knowledge import KnowledgeItem, TopicKnowledge
from xing.models.metrics import PerformanceSnapshot
from xing.models.production import Production, Publication
from xing.schemas.digest import DigestHighlightOut, DigestOut

MAX_CANDIDATE_ATOMS = 6
MIN_PARAGRAPH_CHARS = 60


def _week_start(day: date | None, tz_name: str) -> date:
    base = day or datetime.now(ZoneInfo(tz_name)).date()
    return base - timedelta(days=base.weekday())


def _median(values: list[float]) -> float | None:
    return median(values) if values else None


async def _publication_rows(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    start: datetime,
    end: datetime,
) -> list[tuple[Publication, Production, Content, ContentVersion]]:
    rows = (
        await session.execute(
            select(Publication, Production, Content, ContentVersion)
            .join(Production, Production.id == Publication.production_id)
            .join(Content, Content.id == Production.content_id)
            .join(
                ContentVersion,
                (ContentVersion.content_id == Content.id)
                & (ContentVersion.version_number == Production.content_version_number),
            )
            .where(
                Publication.workspace_id == workspace_id,
                Publication.status == "PUBLISHED",
                Publication.published_at >= start,
                Publication.published_at < end,
            )
            .order_by(Publication.published_at.desc())
        )
    ).all()
    return [(row[0], row[1], row[2], row[3]) for row in rows]


async def _latest_snapshots(
    session: AsyncSession, publication_ids: list[UUID]
) -> dict[UUID, PerformanceSnapshot]:
    if not publication_ids:
        return {}
    rows = (
        await session.execute(
            select(PerformanceSnapshot)
            .where(PerformanceSnapshot.publication_id.in_(publication_ids))
            .order_by(PerformanceSnapshot.captured_at.asc())
        )
    ).scalars()
    latest: dict[UUID, PerformanceSnapshot] = {}
    for row in rows:
        latest[row.publication_id] = row
    return latest


async def _candidate_atoms(
    *,
    workspace_id: UUID,
    rows: list[tuple[Publication, Production, Content, ContentVersion]],
    snapshots: dict[UUID, PerformanceSnapshot],
) -> int:
    rated = [
        (row, snapshots.get(row[0].id))
        for row in rows
        if snapshots.get(row[0].id) is not None
        and snapshots[row[0].id].completion_rate is not None
    ]
    if not rated:
        return 0
    rated.sort(key=lambda item: float(item[1].completion_rate or 0), reverse=True)
    top_n = max(1, ceil(len(rated) * 0.1))
    added = 0

    # 写入走 worker 连接：knowledge_items 的 ACL policy 不允许应用角色凭空
    # 插入一条没有 ACL 行的新原子，而「这个 workspace 的 RETRO 候选」是系统
    # 派生事实，workspace_id 已由已鉴权调用方传入。
    async with WorkerSession() as write:
        for (_publication, production, content, version), _snap in rated[:top_n]:
            body = version.body
            if not body:
                continue
            paragraphs = [
                " ".join(part.split())
                for part in str(body).split("\n\n")
                if len(" ".join(part.split())) >= MIN_PARAGRAPH_CHARS
            ]
            if len(paragraphs) <= 1:
                paragraphs = [
                    " ".join(part.split())
                    for part in str(body).splitlines()
                    if len(" ".join(part.split())) >= MIN_PARAGRAPH_CHARS
                ]
            existing = set(
                (
                    await write.execute(
                        select(KnowledgeItem.evidence_quote).where(
                            KnowledgeItem.workspace_id == workspace_id,
                            KnowledgeItem.source_asset_id == content.id,
                            KnowledgeItem.origin == "RETRO",
                        )
                    )
                )
                .scalars()
                .all()
            )
            for paragraph in paragraphs[:2]:
                if added >= MAX_CANDIDATE_ATOMS:
                    break
                quote = paragraph[:1000]
                if quote in existing:
                    continue
                write.add(
                    KnowledgeItem(
                        workspace_id=workspace_id,
                        source_asset_id=content.id,
                        source_version_number=production.content_version_number,
                        kind="KNOWLEDGE",
                        title=None,
                        body=paragraph[:1000],
                        evidence_quote=quote,
                        confidence=Decimal("0.6"),
                        library="INBOX",
                        granularity="ATOM",
                        origin="RETRO",
                        confirmed_by_user=False,
                    )
                )
                existing.add(quote)
                added += 1
        await write.commit()
    return added


async def build_weekly_review(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    week_start: date | None = None,
    tz_name: str | None = None,
) -> DigestOut:
    tz_name = tz_name or settings.digest_timezone
    monday = _week_start(week_start, tz_name)
    tz = ZoneInfo(tz_name)
    start = datetime.combine(monday, time.min, tzinfo=tz)
    end = start + timedelta(days=7)

    rows = await _publication_rows(session, workspace_id=workspace_id, start=start, end=end)
    snapshots = await _latest_snapshots(session, [row[0].id for row in rows])

    groups: dict[tuple[str, str], list[float]] = defaultdict(list)
    for publication, _production, _content, version in rows:
        snap = snapshots.get(publication.id)
        if snap is None or snap.completion_rate is None:
            continue
        meta = version.extra_metadata or {}
        pillar = str(meta.get("pillar_name") or meta.get("pillar_id") or "未分类")
        template_kind = str(meta.get("template_kind") or "未分类")
        groups[(pillar, template_kind)].append(float(snap.completion_rate))

    performance_lines: list[str] = []
    for (pillar, template_kind), values in sorted(groups.items()):
        med = _median(values)
        performance_lines.append(
            f"- {pillar} / {template_kind}：中位完读率 "
            f"{med:.0%}（样本 {len(values)} 篇）"
        )
    if not performance_lines:
        performance_lines.append("- 本周没有带完读率数据的发布。")

    inbox = int(
        await session.scalar(
            select(func.count())
            .select_from(KnowledgeItem)
            .where(
                KnowledgeItem.workspace_id == workspace_id,
                KnowledgeItem.library == "INBOX",
            )
        )
        or 0
    )
    unconfirmed = int(
        await session.scalar(
            select(func.count())
            .select_from(KnowledgeItem)
            .where(
                KnowledgeItem.workspace_id == workspace_id,
                KnowledgeItem.granularity == "ATOM",
                KnowledgeItem.confirmed_by_user.is_(False),
            )
        )
        or 0
    )
    unlinked = int(
        await session.scalar(
            select(func.count())
            .select_from(KnowledgeItem)
            .where(
                KnowledgeItem.workspace_id == workspace_id,
                KnowledgeItem.library == "MATERIAL",
                ~select(TopicKnowledge.topic_id)
                .where(TopicKnowledge.item_id == KnowledgeItem.id)
                .exists(),
            )
        )
        or 0
    )
    pending_approvals = int(
        await session.scalar(
            select(func.count())
            .select_from(Approval)
            .where(Approval.workspace_id == workspace_id, Approval.status == "PENDING")
        )
        or 0
    )
    open_loops = [
        f"INBOX 还有 {inbox} 条待归类",
        f"{unconfirmed} 条原子尚未确认",
        f"{unlinked} 条素材还没有挂到任何选题",
    ]
    if pending_approvals:
        open_loops.append(f"{pending_approvals} 条内容待审批")

    added_atoms = await _candidate_atoms(
        workspace_id=workspace_id, rows=rows, snapshots=snapshots
    )

    suggestion = "样本量不足，本周不输出栏目结论；先把候选原子确认或删掉。"
    if len(groups) >= 2:
        ranked = sorted(
            ((key, _median(values) or 0.0) for key, values in groups.items()),
            key=lambda item: item[1],
            reverse=True,
        )
        best, worst = ranked[0], ranked[-1]
        gap = (best[1] - worst[1]) * 100
        if gap > 0:
            suggestion = (
                f"「{best[0][0]}」的中位完读率比「{worst[0][0]}」高 {gap:.0f} 个百分点；"
                "下一周优先复盘前者的开头与结构。"
            )

    highlights = [
        DigestHighlightOut(
            event_id=None,
            source="WEEKLY_REVIEW",
            importance=3,
            text=f"{publication.platform}：{publication.publish_url or publication.id}",
        )
        for publication, _production, _content, _version in rows[:12]
    ]
    summary = "\n".join(
        [
            f"# 周复盘（{monday.isoformat()} 起）",
            "",
            "## 本周发布与表现",
            *performance_lines,
            "",
            "## 未闭环",
            *[f"- {item}" for item in open_loops],
            "",
            "## 可复用段落候选",
            f"- 新增 {added_atoms} 条候选原子（INBOX，待人工确认）",
            "",
            "## 一条建议",
            f"- {suggestion}",
        ]
    )

    payload = {
        "summary_md": summary,
        "highlights": [item.model_dump(mode="json") for item in highlights],
        "open_loops": open_loops,
        "event_count": len(rows),
        "first_event_id": None,
        "last_event_id": None,
        "model": "rule",
        "status": "READY",
        "period": "WEEK",
    }
    async with WorkerSession() as write:
        digest_id = await write.scalar(
            pg_insert(DailyDigest)
            .values(
                workspace_id=workspace_id,
                user_id=user_id,
                digest_date=monday,
                timezone=tz_name,
                **payload,
            )
            .on_conflict_do_update(
                index_elements=["workspace_id", "user_id", "digest_date", "period"],
                set_=payload,
            )
            .returning(DailyDigest.id)
        )
        await write.commit()
        row = await write.get(DailyDigest, digest_id)
    assert row is not None
    return DigestOut.model_validate(row)


__all__ = ["build_weekly_review"]
