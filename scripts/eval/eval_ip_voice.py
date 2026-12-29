"""IP 风格评测：按 ``evals/ip_cards`` 的人格卡，跑「这个题、这个人格会怎么写」。

这不是 CI：真跑会调模型、检索、花钱（需要 ``XING_ALLOW_PAID_EVALS=1``）。
默认是 dry-run —— 只校验卡片、打印会进入写作提示词的风格段，不连库、不调模型。

    python scripts/eval/eval_ip_voice.py                  # 校验 + 打印风格段
    python scripts/eval/eval_ip_voice.py --only banfo
    XING_ALLOW_PAID_EVALS=1 python scripts/eval/eval_ip_voice.py --run-live

真跑时每张卡建一个独立 workspace（ip_profiles + creator_voices 由卡片落库），
每个 topic 走一遍 editorial 流程：deepen_topic → write_content → review_content。
产物写 ``evals/.runs-ip/<ts>/``，每个 topic 存 ``summary.json`` 与 ``body.md``。
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import sys
import time
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine

from xing.content.length import VALID_CONTENT_TYPES, guide_for
from xing.core.config import settings
from xing.db.worker import dispose, privileged_worker_session
from xing.knowledge.chunker import estimate_tokens
from xing.models.content import Content, ContentVersion
from xing.models.editorial import EditorialRun
from xing.models.topic import Topic, TopicStatus
from xing.models.voice import CreatorVoice, CreatorVoiceVersion, StyleExemplar
from xing.schemas.profile import ProfileCreate
from xing.services import editorial_service, ip_profile_service
from xing.style import context as style_context
from xing.style import measure, slop
from xing.worker import runner

ROOT = Path(__file__).resolve().parents[2]
CARDS = ROOT / "evals" / "ip_cards"
RUNS = ROOT / "evals" / ".runs-ip"

MAX_LOOPS = 120
LOOP_SLEEP = 2.0
MAX_TOPIC_SECONDS = 900.0
TERMINAL = {"PASSED", "WAITING_HUMAN", "FAILED"}
ROLES = ("OPENING", "TRANSITION", "CLOSING", "TITLE_SET")

#: 测试卡是「规格」，不是统计出来的指纹：给一个固定的中等置信度，
#: 让 style.context 把 habits 也渲染出来（< 0.4 时它只给范文）。
CARD_CONFIDENCE = Decimal("0.50")


# ------------------------------------------------------------------ 卡片


def load_cards(only: set[str] | None) -> list[dict[str, Any]]:
    cards: list[dict[str, Any]] = []
    for path in sorted(CARDS.glob("*.json")):
        card = json.loads(path.read_text(encoding="utf-8"))
        if only and card.get("id") not in only:
            continue
        cards.append(card)
    return cards


def validate_card(card: dict[str, Any]) -> list[str]:
    issues: list[str] = []
    for key in ("id", "display_name", "content_type", "positioning", "domain", "target_audience"):
        if not str(card.get(key) or "").strip():
            issues.append(f"缺少字段 {key}")
    if card.get("content_type") not in VALID_CONTENT_TYPES:
        issues.append(f"content_type 非法: {card.get('content_type')}")
    voice = card.get("voice") or {}
    if not str(voice.get("tone") or "").strip():
        issues.append("voice.tone 为空")
    if not voice.get("habits"):
        issues.append("voice.habits 为空")
    exemplars = card.get("exemplars") or []
    if not exemplars:
        issues.append("exemplars 为空")
    for item in exemplars:
        if item.get("role") not in ROLES:
            issues.append(f"exemplars role 非法: {item.get('role')}")
        size = len(str(item.get("text") or ""))
        if not 40 <= size <= 400:
            issues.append(f"exemplar 长度 {size} 不在 40..400（style_exemplars 有 CHECK）")
    topics = card.get("topics") or []
    if not topics:
        issues.append("topics 为空")
    for item in topics:
        for key in ("slug", "title", "angle", "audience", "source_hint"):
            if not str(item.get(key) or "").strip():
                issues.append(f"topic 缺少 {key}: {item.get('slug')}")
        if len(item.get("must_cover") or []) < 3:
            issues.append(f"topic must_cover 至少 3 项: {item.get('slug')}")
    return issues


def style_section(card: dict[str, Any]) -> str:
    """与 writer 拿到的那段完全相同：硬约束 + 整篇/整段原文范文（不再拼统计）。"""
    works = [
        (f"{e['role']}", str(card.get("content_type") or "ARTICLE"), str(e["text"]))
        for e in card.get("exemplars") or []
    ]
    text_value = style_context.render_pack(
        rules=dict(card.get("voice") or {}),
        works=works,
        max_works=len(works) or 3,
    )
    return text_value or ""


def dry_run(cards: list[dict[str, Any]]) -> int:
    failed = 0
    for card in cards:
        issues = validate_card(card)
        section = style_section(card)
        tokens = estimate_tokens(section)
        markers = ("【硬约束（必须遵守）】", "【作者原文范文（学写法，不抄内容）】")
        blocks = [name for name in markers if name in section]
        print(
            f"[{card.get('id')}] {card.get('display_name')} · {card.get('content_type')} · "
            f"topics={len(card.get('topics') or [])} · style_tokens={tokens} · "
            f"blocks={len(blocks)}/2"
        )
        if tokens > style_context.STYLE_PACK_TOKENS:
            issues.append(
                f"风格包 {tokens} token 超过预算 {style_context.STYLE_PACK_TOKENS}"
            )
        if len(blocks) < 1:
            issues.append(f"风格包缺块：{blocks}")
        for issue in issues:
            failed += 1
            print(f"    ! {issue}")
        if not issues:
            print(section)
    return 1 if failed else 0


# ------------------------------------------------------------------ 落库


async def _bootstrap_workspace(card: dict[str, Any]) -> tuple[UUID, UUID]:
    admin = create_async_engine(settings.migration_database_url)
    async with admin.begin() as conn:
        user_id = (
            await conn.execute(
                text(
                    "insert into users (email, display_name) "
                    "values (:email, :name) returning id"
                ),
                {"email": f"eval-ip-{card['id']}-{uuid4().hex[:8]}@x.test", "name": "eval-ip"},
            )
        ).scalar_one()
        workspace_id = (
            await conn.execute(
                text("insert into workspaces (name, created_by) values (:name, :uid) returning id"),
                {"name": f"eval-ip-{card['id']}", "uid": user_id},
            )
        ).scalar_one()
        await conn.execute(
            text(
                "insert into workspace_members (workspace_id, user_id, role) "
                "values (:ws, :uid, 'OWNER')"
            ),
            {"ws": workspace_id, "uid": user_id},
        )
    await admin.dispose()
    return workspace_id, user_id


async def _seed_card(workspace_id: UUID, user_id: UUID, card: dict[str, Any]) -> None:
    """把卡片写成这个 workspace 的 IP 档案 + 风格档案（rules + 语感参照）。

    ``voice_samples.exemplars_of`` 只认「有 content_id 且是人工导入」的范文，
    所以每条 exemplar 先落一条 Content + ContentVersion（source_type=IMPORT，
    metadata 不带 ``agent``）——否则范文读不出来，风格段只剩习惯和禁令。
    """
    exemplars = card.get("exemplars") or []
    async with privileged_worker_session() as session:
        # 走 service：它同时写 ip_profiles 主表和 ip_profile_versions v1
        # （主表的 current_version 是 inner join，只插主表会「查不到这个人」）。
        await ip_profile_service.create_profile(
            session,
            workspace_id=workspace_id,
            user_id=user_id,
            payload=ProfileCreate(
                display_name=str(card["display_name"]),
                headline=card.get("headline"),
                bio=card.get("bio"),
                domain=card.get("domain"),
                positioning=card.get("positioning"),
                differentiation=card.get("differentiation"),
                target_audience=card.get("target_audience"),
                audience_pain=card.get("audience_pain"),
                business_goal=card.get("business_goal"),
                change_summary="eval ip card",
            ),
        )
        voice = CreatorVoice(
            workspace_id=workspace_id,
            kind="BODY",
            content_type="GENERAL",
            status="ACTIVE",
            sample_count=len(exemplars),
            current_version_number=1,
            locked_fields=[],
            lock_version=0,
        )
        session.add(voice)
        await session.flush()
        version = CreatorVoiceVersion(
            workspace_id=workspace_id,
            voice_id=voice.id,
            version_number=1,
            fingerprint={},
            rules=dict(card.get("voice") or {}),
            confidence=CARD_CONFIDENCE,
            sample_count=len(exemplars),
            derived_from={"source": "eval_ip_card", "card_id": card["id"]},
        )
        session.add(version)
        await session.flush()
        for item in exemplars:
            body = str(item["text"])
            role = str(item["role"])
            title = f"IP测试卡·语感参照·{card['id']}·{role}"
            content = Content(
                workspace_id=workspace_id,
                title=title,
                content_type=str(card["content_type"]),
                asset_type="ARTICLE",
                asset_kind="SOURCE",
                source_type="IMPORT",
                status="DRAFT",
                created_by=user_id,
                current_version_number=1,
                lock_version=0,
            )
            session.add(content)
            await session.flush()
            session.add(
                ContentVersion(
                    workspace_id=workspace_id,
                    content_id=content.id,
                    version_number=1,
                    title=title,
                    body=body,
                    extra_metadata={},
                    created_by=user_id,
                )
            )
            session.add(
                StyleExemplar(
                    workspace_id=workspace_id,
                    version_id=version.id,
                    content_id=content.id,
                    role=role,
                    text=body,
                    char_count=len(body),
                )
            )
        await session.commit()


async def _create_topic(
    workspace_id: UUID, card: dict[str, Any], item: dict[str, Any]
) -> UUID:
    async with privileged_worker_session() as session:
        topic = Topic(
            workspace_id=workspace_id,
            title=str(item["title"]),
            description=str(item.get("angle") or ""),
            status=TopicStatus.CANDIDATE,
            brief={
                "angle": item.get("angle") or "",
                "audience": item.get("audience") or "",
                "must_cover": item.get("must_cover") or [],
                "source_hint": item.get("source_hint") or "",
                "content_type": card.get("content_type"),
                "eval_slug": str(item["slug"]),
                "ip_card": card.get("id"),
            },
        )
        session.add(topic)
        await session.commit()
        return topic.id


# ------------------------------------------------------------------ 驱动 / 采集


async def _drive(run_id: UUID, *, workspace_id: UUID, user_id: UUID) -> str:
    """推进到终态：通过、等人、或失败。返回最后看到的 status。"""
    started = time.monotonic()
    status = "RUNNING"
    for _ in range(MAX_LOOPS):
        async with privileged_worker_session() as session:
            run = await session.get(EditorialRun, run_id)
            if run is None:
                return "MISSING"
            status = run.status
        if status in TERMINAL:
            return status
        if time.monotonic() - started > MAX_TOPIC_SECONDS:
            return "TIMEOUT"

        outcome = await runner.claim_and_run(worker_id="eval-ip", workspace_id=workspace_id)
        if outcome is not None:
            continue

        async with privileged_worker_session() as session:
            _, decision, _ = await editorial_service.advance(
                session, workspace_id=workspace_id, user_id=user_id, run_id=run_id
            )
        if decision.action in {"finish", "ask_human"}:
            return "PASSED" if decision.action == "finish" else "WAITING_HUMAN"
        await asyncio.sleep(LOOP_SLEEP)
    return "LOOP_LIMIT"


def _band_check(vector: dict[str, float], card: dict[str, Any]) -> dict[str, Any]:
    ranges = (card.get("metrics_target") or {}).get("ranges") or {}
    out: dict[str, Any] = {}
    for key, band in ranges.items():
        value = vector.get(key)
        low, high = float(band[0]), float(band[1])
        out[key] = {
            "value": None if value is None else round(value, 4),
            "band": [low, high],
            "in_band": value is not None and low <= value <= high,
        }
    return out


async def _collect(*, workspace_id: UUID, topic_id: UUID, run_id: UUID) -> dict[str, Any]:
    async with privileged_worker_session() as session:
        run = await session.get(EditorialRun, run_id)
        tasks = await editorial_service.run_tasks(session, run) if run else []
        content = await session.scalar(
            select(Content)
            .where(
                Content.workspace_id == workspace_id,
                Content.topic_id == topic_id,
                Content.deleted_at.is_(None),
            )
            .order_by(Content.created_at.desc())
            .limit(1)
        )
        body = ""
        content_type = None
        if content is not None:
            content_type = content.content_type
            version = await session.scalar(
                select(ContentVersion).where(
                    ContentVersion.content_id == content.id,
                    ContentVersion.workspace_id == workspace_id,
                    ContentVersion.version_number == content.current_version_number,
                )
            )
            if version is not None:
                body = version.body or ""
        review = next(
            (
                task
                for task in reversed(tasks)
                if task.task_type == "review_content" and task.status == "SUCCEEDED"
            ),
            None,
        )
        output = dict(review.output or {}) if review and review.output else {}
        return {
            "run_status": run.status if run else "MISSING",
            "stage": run.stage if run else "MISSING",
            "verdict": output.get("verdict"),
            "score": output.get("score"),
            "issues": output.get("issues") or [],
            "content_type": content_type,
            "chars": len("".join(body.split())),
            "body": body,
            "tasks": [{"type": t.task_type, "status": t.status} for t in tasks],
        }


async def run_one(
    card: dict[str, Any],
    item: dict[str, Any],
    *,
    workspace_id: UUID,
    user_id: UUID,
    out_dir: Path,
) -> dict[str, Any]:
    slug = str(item["slug"])
    started = time.monotonic()
    topic_id = await _create_topic(workspace_id, card, item)

    async with privileged_worker_session() as session:
        run, _, _ = await editorial_service.create_run(
            session,
            workspace_id=workspace_id,
            user_id=user_id,
            topic_id=topic_id,
            content_id=None,
            content_type=str(card["content_type"]),
        )
        run_id = run.id

    drive_status = await _drive(run_id, workspace_id=workspace_id, user_id=user_id)
    data = await _collect(workspace_id=workspace_id, topic_id=topic_id, run_id=run_id)
    body = data.pop("body")
    guide = guide_for(str(card["content_type"]))
    fp = measure.analyze(body)
    summary: dict[str, Any] = {
        "ip": card["id"],
        "slug": slug,
        "title": item["title"],
        "content_type": card["content_type"],
        "drive_status": drive_status,
        "run_status": data["run_status"],
        "stage": data["stage"],
        "verdict": data["verdict"],
        "score": data["score"],
        "issues": data["issues"],
        "chars": data["chars"],
        "guide": {"floor": guide.floor, "target": guide.target, "ceiling": guide.ceiling},
        "in_length_band": guide.floor <= data["chars"] <= guide.ceiling,
        "slop": {k: slop.scan(body).get(k) for k in ("score", "risk")},
        "style_band": _band_check(measure.vector(fp), card),
        "tasks": data["tasks"],
        "duration_s": round(time.monotonic() - started, 1),
    }

    folder = out_dir / str(card["id"]) / slug
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (folder / "body.md").write_text(body, encoding="utf-8")
    return summary


# ------------------------------------------------------------------ 入口


async def _amain_live(cards: list[dict[str, Any]]) -> int:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out_dir = RUNS / stamp
    out_dir.mkdir(parents=True, exist_ok=True)
    summaries: list[dict[str, Any]] = []

    for card in cards:
        workspace_id, user_id = await _bootstrap_workspace(card)
        await _seed_card(workspace_id, user_id, card)
        print(f"[{card['id']}] workspace={workspace_id}", flush=True)
        for item in card.get("topics") or []:
            print(f"    {item['slug']} …", flush=True)
            try:
                summary = await run_one(
                    card, item, workspace_id=workspace_id, user_id=user_id, out_dir=out_dir
                )
            except Exception as exc:  # noqa: BLE001 —— 一篇失败不该终止整批
                summary = {
                    "ip": card["id"],
                    "slug": item["slug"],
                    "error": f"{type(exc).__name__}: {exc}",
                }
            summaries.append(summary)
            print(
                f"    {summary.get('drive_status') or 'ERROR'} verdict={summary.get('verdict')} "
                f"chars={summary.get('chars')} slop={summary.get('slop')}",
                flush=True,
            )

    index = {
        "started_at": stamp,
        "llm_provider": settings.llm_provider,
        "search_provider": settings.search_provider,
        "count": len(summaries),
        "summaries": summaries,
    }
    (out_dir / "index.json").write_text(
        json.dumps(index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"done: {out_dir}")
    return 0


async def _amain(args: argparse.Namespace) -> int:
    only = {part.strip() for part in args.only.split(",") if part.strip()} or None
    cards = load_cards(only)
    if not cards:
        print("没有匹配的 IP 卡。", file=sys.stderr)
        return 2
    if not args.run_live:
        return dry_run(cards)
    if os.environ.get("XING_ALLOW_PAID_EVALS") != "1":
        print("--run-live 需要显式设置 XING_ALLOW_PAID_EVALS=1（真实调用会花钱）", file=sys.stderr)
        return 2
    if settings.llm_provider == "stub" or settings.search_provider == "stub":
        print("拒绝执行：LLM_PROVIDER / SEARCH_PROVIDER 仍是 stub。", file=sys.stderr)
        return 2
    return await _amain_live(cards)


def _ensure_utf8_stdout() -> None:
    """Windows 控制台默认 cp936：不换编码的话中文段落全是乱码。"""
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(Exception):
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]


def main(argv: list[str] | None = None) -> int:
    _ensure_utf8_stdout()
    parser = argparse.ArgumentParser(description="IP 风格评测（默认 dry-run）")
    parser.add_argument("--only", default="", help="逗号分隔的卡片 id（banfo,xiaolinshuo,xushiyu）")
    parser.add_argument(
        "--run-live", action="store_true", help="真实跑（花钱，需要 XING_ALLOW_PAID_EVALS=1）"
    )
    args = parser.parse_args(argv)

    async def _run() -> int:
        try:
            return await _amain(args)
        finally:
            await dispose()

    return asyncio.run(_run())


if __name__ == "__main__":
    raise SystemExit(main())
