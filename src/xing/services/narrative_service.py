"""叙事规划（v3）：写稿前先定「怎么讲」—— 2–3 个叙事骨架 + 选一个。

存储沿用 ``topics.brief["narrative"]``（JSONB，不新建表）：

    {"skeletons": [NarrativeSkeleton…], "chosen_id": "s1",
     "generated_at": "...", "source": "llm"}

调用方：``worker/graph_writer_support._load_narrative``（写稿前读骨架；没有就现规划）
与 topic 的 narrative API（查看 / 重新规划 / 选骨架）。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.errors import ApiError
from xing.creative.strategy_config import strategy_contract
from xing.editorial.brief_render import render_brief
from xing.llm import direct
from xing.models.editorial import EditorialRun
from xing.models.runtime import LlmPurpose
from xing.models.strategy import Strategy, StrategyStatus, StrategyVersion
from xing.models.topic import Topic
from xing.prompts.narrative import SYSTEM_PROMPT
from xing.schemas.narrative import (
    FUNCTION_LABELS,
    OPENING_LABELS,
    PERSPECTIVE_LABELS,
    NarrativeDraft,
    NarrativePlan,
    NarrativeSkeleton,
)
from xing.services import ip_narrative_service

log = structlog.get_logger(__name__)

MAX_COST = Decimal("0.2")
#: 2–3 个骨架（每个 3–8 节）+ rationale，实测 1600 会被截断成 LengthFinishReasonError。
MAX_OUTPUT_TOKENS = 3200
#: 至少要有几个骨架才算「有得选」。
MIN_SKELETONS = 2

_OPENING_MENU = "、".join(f"{k}（{v}）" for k, v in OPENING_LABELS.items())
_FUNCTION_MENU = "、".join(f"{k}（{v}）" for k, v in FUNCTION_LABELS.items())
_PERSPECTIVE_MENU = "、".join(f"{k}（{v}）" for k, v in PERSPECTIVE_LABELS.items())


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def read_plan(topic: Topic) -> NarrativePlan | None:
    """读 ``topics.brief["narrative"]``；没有或坏了都当没有。"""
    brief = topic.brief if isinstance(topic.brief, dict) else {}
    raw = brief.get("narrative")
    if not isinstance(raw, dict):
        return None
    try:
        plan = NarrativePlan.model_validate(raw)
    except Exception:  # noqa: BLE001 - 坏了的骨架当没有，写作照常
        return None
    return plan if plan.skeletons else None


def _write_plan(topic: Topic, plan: NarrativePlan) -> None:
    """写回 ``topic.brief``（整块重新赋值，JSONB 才会被 ORM 标记为改动）。"""
    brief = dict(topic.brief or {})
    brief["narrative"] = plan.model_dump(mode="json")
    topic.brief = brief


def build_prompt_text(
    topic: Topic,
    *,
    recent_openings: Sequence[str] = (),
    ip_card: Mapping[str, object] | None = None,
    content_type: str = "",
    strategy: Mapping[str, object] | None = None,
) -> str:
    """给叙事规划模型看的材料：简报 + 词表 + 最近用过的开场类型 + IP 叙事卡 + 战略。"""
    brief = topic.brief if isinstance(topic.brief, dict) else {}
    parts = [render_brief(topic.title, brief)]
    if content_type:
        # 「视角按这篇的体裁选」—— 不告诉它是哪种体裁，这句话就是空话。
        parts.append(f"体裁：{content_type}（perspective 按体裁选）")

    if strategy:
        contract = strategy_contract(dict(strategy))
        hint_lines: list[str] = []
        if contract.pillars:
            hint_lines.append(
                "内容线：" + "、".join(p.name for p in contract.pillars)
            )
        if contract.structure_beats:
            hint_lines.append("常用结构：" + " → ".join(contract.structure_beats))
        if contract.ending:
            hint_lines.append("收尾（closing 按它写）：" + contract.ending)
        if contract.voice_dont:
            hint_lines.append("禁止：" + "；".join(contract.voice_dont[:4]))
        if hint_lines:
            parts.append("这个号的写作纪律（骨架要服从）：\n" + "\n".join(
                f"- {line}" for line in hint_lines
            ))

    if recent_openings:
        labels = "、".join(
            f"{OPENING_LABELS.get(t, t)}" for t in recent_openings if str(t).strip()
        )
        if labels:
            parts.append(f"最近几篇用过的开场类型（尽量不要再选）：{labels}")

    if ip_card:
        card_lines: list[str] = []
        for key, label in (
            ("motifs", "母题"),
            ("positions", "立场"),
            ("evaluation_posture", "评价姿态"),
            ("conflict_types", "常打的冲突"),
            ("forbidden", "禁用"),
        ):
            value = ip_card.get(key)
            if isinstance(value, list) and value:
                card_lines.append(f"- {label}：{'、'.join(str(v) for v in value)}")
            elif isinstance(value, str) and value.strip():
                card_lines.append(f"- {label}：{value.strip()}")
        if card_lines:
            parts.append("IP 叙事卡（骨架要贴它）：\n" + "\n".join(card_lines))

    parts.append(
        "可用词表：\n"
        f"- opening_type：{_OPENING_MENU}\n"
        f"- section.function：{_FUNCTION_MENU}\n"
        f"- perspective：{_PERSPECTIVE_MENU}"
    )
    return "\n\n".join(parts)


def normalize_plan(draft: NarrativeDraft) -> NarrativePlan:
    """把模型输出整理成可存的 ``NarrativePlan``：opening_type 去重、编号、默认选第一个。"""
    seen: set[str] = set()
    skeletons: list[NarrativeSkeleton] = []
    for item in draft.skeletons:
        if item.opening_type in seen:
            continue
        seen.add(item.opening_type)
        skeletons.append(NarrativeSkeleton(id=f"s{len(skeletons) + 1}", **item.model_dump()))
        if len(skeletons) >= 3:
            break
    chosen = skeletons[0].id if skeletons else None
    return NarrativePlan(
        skeletons=skeletons,
        chosen_id=chosen,
        generated_at=_now_iso(),
        source="llm",
    )


async def _call_model(*, workspace_id: UUID, prompt: str) -> NarrativeDraft | None:
    run_id = await direct.start_run(
        direct.RunSpec(
            workspace_id=workspace_id,
            agent_name="narrative_planner",
            goal="为选题生成叙事骨架",
            max_steps=2,
            max_cost=MAX_COST,
        )
    )
    try:
        step_no = await direct.begin_step(run_id)
        draft = await direct.call_structured(
            run_id,
            purpose=LlmPurpose.PLAN,
            step_no=step_no,
            system=SYSTEM_PROMPT,
            prompt=prompt,
            schema=NarrativeDraft,
            max_output_tokens=MAX_OUTPUT_TOKENS,
        )
        await direct.finish_run(run_id, output=draft.model_dump(mode="json"))
        return draft
    except Exception as exc:  # noqa: BLE001 - 规划失败不阻断写稿（退回原 brief）
        log.warning("narrative.plan_failed", error=str(exc)[:200])
        await direct.close_run_safely(run_id, exc)
        return None


async def _active_strategy_config(
    session: AsyncSession, *, workspace_id: UUID
) -> dict[str, object] | None:
    """当前生效战略的配置；没有就 None（叙事规划不因缺战略而失败）。"""
    row = (
        await session.execute(
            select(StrategyVersion.strategy_config)
            .join(Strategy, Strategy.id == StrategyVersion.strategy_id)
            .where(
                Strategy.workspace_id == workspace_id,
                Strategy.status == StrategyStatus.ACTIVE,
                StrategyVersion.version_number == Strategy.current_version_number,
            )
            .limit(1)
        )
    ).first()
    if row is None or not isinstance(row[0], dict):
        return None
    return dict(row[0])


async def plan_narrative(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    topic_id: UUID,
    recent_openings: Sequence[str] = (),
    ip_card: Mapping[str, object] | None = None,
) -> NarrativePlan | None:
    """为选题生成 2–3 个叙事骨架并写进 ``topics.brief["narrative"]``。"""
    topic = await session.scalar(
        select(Topic).where(Topic.id == topic_id, Topic.workspace_id == workspace_id)
    )
    if topic is None:
        raise ApiError(404, "TOPIC_NOT_FOUND", "选题不存在")
    if ip_card is None:
        narrative_row = await ip_narrative_service.get_current(
            session, workspace_id=workspace_id
        )
        if narrative_row is not None and isinstance(narrative_row.card, dict):
            ip_card = narrative_row.card
    content_type = str((topic.brief or {}).get("content_type") or "").strip()
    if not content_type:
        run = await session.scalar(
            select(EditorialRun)
            .where(
                EditorialRun.workspace_id == workspace_id,
                EditorialRun.topic_id == topic_id,
            )
            .order_by(EditorialRun.created_at.desc())
            .limit(1)
        )
        if run is not None:
            content_type = str((run.state or {}).get("content_type") or "")
    strategy = await _active_strategy_config(session, workspace_id=workspace_id)
    prompt = build_prompt_text(
        topic,
        recent_openings=recent_openings,
        ip_card=ip_card,
        content_type=content_type,
        strategy=strategy,
    )
    draft = await _call_model(workspace_id=workspace_id, prompt=prompt)
    if draft is None:
        return None
    plan = normalize_plan(draft)
    if not plan.skeletons:
        return None
    _write_plan(topic, plan)
    await session.flush()
    return plan


async def choose_skeleton(
    session: AsyncSession, *, workspace_id: UUID, topic_id: UUID, skeleton_id: str
) -> NarrativePlan:
    """选定某个骨架为「写作时要遵守的那个」。"""
    topic = await session.scalar(
        select(Topic).where(Topic.id == topic_id, Topic.workspace_id == workspace_id)
    )
    if topic is None:
        raise ApiError(404, "TOPIC_NOT_FOUND", "选题不存在")
    plan = read_plan(topic)
    if plan is None:
        raise ApiError(409, "NARRATIVE_NOT_PLANNED", "这条选题还没有叙事骨架，先生成")
    if all(item.id != skeleton_id for item in plan.skeletons):
        raise ApiError(404, "NARRATIVE_SKELETON_NOT_FOUND", "没有这个骨架")
    plan.chosen_id = skeleton_id
    _write_plan(topic, plan)
    await session.flush()
    return plan


async def get_plan(session: AsyncSession, *, workspace_id: UUID, topic_id: UUID) -> NarrativePlan:
    """读一条选题的叙事计划；没有骨架时返回空的 ``NarrativePlan``。"""
    topic = await session.scalar(
        select(Topic).where(Topic.id == topic_id, Topic.workspace_id == workspace_id)
    )
    if topic is None:
        raise ApiError(404, "TOPIC_NOT_FOUND", "选题不存在")
    return read_plan(topic) or NarrativePlan()


async def ensure_plan(
    session: AsyncSession, *, workspace_id: UUID, topic_id: UUID
) -> NarrativePlan | None:
    """读骨架；没有就现规划一次（写稿前的兜底）。"""
    topic = await session.scalar(
        select(Topic).where(Topic.id == topic_id, Topic.workspace_id == workspace_id)
    )
    if topic is None:
        return None
    plan = read_plan(topic)
    if plan is not None:
        return plan
    return await plan_narrative(session, workspace_id=workspace_id, topic_id=topic_id)


def render_skeleton_text(plan: NarrativePlan | None) -> str:
    """把选中的骨架渲染成给写作者的「叙事骨架」段（空计划 → 空串）。"""
    if plan is None or not plan.skeletons:
        return ""
    chosen = next((s for s in plan.skeletons if s.id == plan.chosen_id), plan.skeletons[0])
    lines = [
        "叙事骨架（按这个结构写，别写成调研报告体；结构可微调，事实与证据不能改）：",
        f"- 骨架：{chosen.name}（{OPENING_LABELS.get(chosen.opening_type, chosen.opening_type)}）",
        f"- 视角：{PERSPECTIVE_LABELS.get(chosen.perspective, chosen.perspective)}",
        "- 段落功能顺序：",
    ]
    for index, section in enumerate(chosen.sections, start=1):
        lines.append(
            f"  {index}. {FUNCTION_LABELS.get(section.function, section.function)}："
            f"{section.purpose}"
        )
    lines.append(f"- 收尾：{chosen.closing}")
    return "\n".join(lines)


__all__ = [
    "MIN_SKELETONS",
    "build_prompt_text",
    "choose_skeleton",
    "ensure_plan",
    "get_plan",
    "normalize_plan",
    "plan_narrative",
    "read_plan",
    "render_skeleton_text",
]
