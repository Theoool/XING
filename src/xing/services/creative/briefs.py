"""Cohesive slice of creative_service: briefs."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.errors import ApiError
from xing.creative.handoff import TitleRule, title_rule_of
from xing.models.conversation import ConversationMessage
from xing.models.creative import (
    CreativeBrief,
    CreativeFeedback,
    CreativeIdea,
    CreativeSession,
    IdeaStatus,
    SessionStatus,
)
from xing.models.task import Task, TaskStatus
from xing.models.topic import Topic
from xing.schemas.brief import BriefDoc, BriefSection
from xing.schemas.conversation import BriefEdit, ConversationCreate, DraftRequest
from xing.schemas.creative import (
    CreativeBriefOut,
    CreativeBriefUpdate,
    CreativeFeedbackOut,
)
from xing.services import conversation_service
from xing.services.creative.ideas import _ensure_topic_for_idea, _get_idea_row, _link_idea_evidence
from xing.services.creative.scope import _strategy_config
from xing.services.creative.sessions import _get_row
from xing.services.creative.shared import _BRIEF_CTA_FALLBACK, _BRIEF_STYLE_FALLBACK


def _style_from_strategy(config: dict[str, Any]) -> str:
    """从战略里取一句语气描述，取不到返回空串。

    顺序是「喂给模型的那份 tone → 完整版 voice 的句法/用词规则」。这两处都是
    用户亲手写的，比模板里写死一句「冷静、具体、以判断为主」更接近这个号本身。
    """
    compact = config.get("strategy_config_for_system")
    if isinstance(compact, dict):
        tone = compact.get("tone")
        if isinstance(tone, str) and tone.strip():
            return tone.strip()
    voice = config.get("voice")
    if isinstance(voice, dict):
        parts = [
            voice[key].strip()
            for key in ("syntax", "diction")
            if isinstance(voice.get(key), str) and voice[key].strip()
        ]
        if parts:
            return "；".join(parts)
    return ""


def _cta_from_strategy(config: dict[str, Any]) -> str:
    compact = config.get("strategy_config_for_system")
    if isinstance(compact, dict):
        cta = compact.get("cta")
        if isinstance(cta, str) and cta.strip():
            return cta.strip()
    return ""


def _split_head(text: str, cap: int) -> str:
    """取标题的第一个短句，并压到 cap 字以内。"""
    clean = "".join(str(text or "").split())
    if not clean:
        return ""
    for sep in ("，", "。", "：", "；", "、", "！", "？", ",", "."):
        if sep not in clean:
            continue
        head = clean.split(sep, 1)[0]
        if head:
            clean = head
            break
    return clean[:cap]


def _title_options(idea: CreativeIdea, *, topic_title: str, rule: TitleRule) -> list[str]:
    """候选标题必须服从战略的硬规则，否则模型写 30 字标题会一路带到成稿。

    顺序：模型自己给的候选 → 选题标题 → 创意标题 → 从判断/角度里切出的短句。
    全部过一遍 ``rule.accepts``，重复的去掉；一条都不剩时退回创意标题本身，
    宁可只有一个选项，也不拿违反规则的模板句凑数。
    """
    cap = rule.max_chars or 24
    basis = idea.basis if isinstance(idea.basis, dict) else {}
    raw = basis.get("title_options")
    candidates: list[str] = [str(item).strip() for item in raw or [] if str(item).strip()]
    candidates.append(topic_title.strip())
    candidates.append(idea.title.strip())
    candidates.append(_split_head(idea.thesis, cap))
    candidates.append(_split_head(idea.angle, cap))
    candidates.append(_split_head(idea.one_liner, cap))

    kept: list[str] = []
    for item in candidates:
        text = "".join(item.split())
        if not text or text in kept:
            continue
        if len(text) > cap:
            text = _split_head(text, cap)
        if text and text not in kept and rule.accepts(text):
            kept.append(text)
        if len(kept) >= 12:
            break
    if not kept:
        fallback = _split_head(idea.title, cap) or "未命名"
        kept = [fallback]
    return kept


def _outline_from(
    idea: CreativeIdea,
    *,
    structure: list[str],
    topic_brief: dict[str, Any],
    refs: list[int],
) -> list[BriefSection]:
    """大纲的顺序：账号结构 > 选题提纲 > 创意三段式。

    以前无论哪条路径都是「为什么现在写 / 核心判断 / 怎么用」，模型会把它们
    原样写成三个小标题 —— 论证文骨架，与「场景 → 跑题 → 判断 → 落回」正好相反。
    """
    beats = structure or [str(item) for item in (topic_brief.get("outline") or []) if item]
    if len(beats) >= 3:
        total = 1500
        each = max(200, total // len(beats))
        hook = getattr(idea, "hook", "") or idea.one_liner or idea.title
        keys = [
            hook,
            idea.angle,
            idea.thesis,
            idea.first_step,
            idea.differentiation,
            idea.why_now,
        ]
        sections: list[BriefSection] = []
        for index, beat in enumerate(beats[:6]):
            focus = keys[index % len(keys)] if keys else ""
            heading = _split_head(focus or idea.title, 22) or f"第 {index + 1} 节"
            points = [item for item in (focus, idea.one_liner) if item]
            sections.append(
                BriefSection(
                    heading=heading,
                    purpose=(
                        f"按「{beat[:120]}」这个叙事节拍推进：{focus[:120] or idea.one_liner[:120]}"
                    ),
                    key_points=points[:5] or [idea.thesis[:120]],
                    evidence_refs=refs[index : index + 1] or refs,
                    est_chars=each,
                )
            )
        return sections

    why = _split_head(idea.why_now or idea.angle or "现在的位置", 22) or "现在的位置"
    thesis = _split_head(idea.thesis or "核心判断", 22) or "核心判断"
    action = _split_head(idea.first_step or "一个动作", 22) or "一个动作"
    return [
        BriefSection(
            heading=why,
            purpose="读者会问：这件事为什么现在值得看？",
            key_points=[idea.why_now, idea.one_liner][:5],
            evidence_refs=refs,
            est_chars=500,
        ),
        BriefSection(
            heading=thesis,
            purpose="读者会问：这个判断凭什么成立？",
            key_points=[idea.thesis, idea.differentiation][:5],
            evidence_refs=refs,
            est_chars=900,
        ),
        BriefSection(
            heading=action,
            purpose="读者会问：我明天能做什么？",
            key_points=[idea.first_step, f"注意：{idea.risk}"][:5],
            evidence_refs=[],
            est_chars=500,
        ),
    ]


def _brief_from_idea(
    idea: CreativeIdea,
    *,
    evidence_indices: list[int] | None = None,
    style: str = "",
    cta: str = "",
    topic_brief: dict[str, Any] | None = None,
    structure: list[str] | None = None,
    rule: TitleRule | None = None,
) -> BriefDoc:
    gap = (idea.asset_gap or {}).get("missing")
    # 编号来自 _link_idea_evidence：简报里的 [n] 与正文里的 [n] 指向同一条
    # topic_events。以前这里把原文抄进要点，看起来有依据、实际不可编号，
    # 写作阶段只能凭常识补完，成稿自然零锚点。
    refs = list(evidence_indices or [])
    brief = topic_brief or {}
    title_options = _title_options(
        idea,
        topic_title=str(brief.get("topic_title") or ""),
        rule=rule or TitleRule(),
    )
    return BriefDoc(
        working_title=idea.title,
        goal=idea.one_liner,
        audience=idea.audience,
        #: 读者状态要用这条创意自己的切面来说，不能是一句对谁都成立的模板。
        #: 原来写的是「他们可能已经听过常见说法，但还没看到这个判断」——
        #: 这句话换成任何一篇都读得通，等于没有告诉写手任何信息。
        audience_state=(
            f"{idea.audience}。他们已经听过常见说法，但还没看到「{idea.angle[:120]}」这个切面。"
        ),
        angle=idea.angle,
        thesis=idea.thesis,
        keywords=[],
        title_options=title_options,
        hook=idea.one_liner,
        outline=_outline_from(
            idea,
            structure=structure or [],
            topic_brief=brief,
            refs=refs,
        ),
        story_beats=[],
        style=style or _BRIEF_STYLE_FALLBACK,
        cta=cta or _BRIEF_CTA_FALLBACK,
        risks=[idea.risk],
        evidence_gaps=[gap] if gap else [],
    )


def _brief_out(row: CreativeBrief, *, version: int = 1) -> CreativeBriefOut:
    return CreativeBriefOut(
        id=row.id,
        idea_id=row.idea_id,
        content_id=row.content_id,
        conversation_id=row.conversation_id,
        brief_message_id=row.brief_message_id,
        brief=BriefDoc.model_validate(row.brief),
        status=row.status,
        created_at=row.created_at,
        updated_at=row.updated_at,
        version=version,
    )


async def _brief_version(session: AsyncSession, row: CreativeBrief) -> int:
    """这份简报产生过几个版本。

    数会话里的 BRIEF 消息而不是在简报行上加计数器：消息本来就是留痕的载体，
    再加一个自增列就有两个真相，迟早对不上（比如某次编辑的消息写入失败）。
    """
    if row.conversation_id is None:
        return 1
    count = await session.scalar(
        select(func.count())
        .select_from(ConversationMessage)
        .where(
            ConversationMessage.conversation_id == row.conversation_id,
            ConversationMessage.kind == "BRIEF",
        )
    )
    return max(int(count or 0), 1)


async def _draft_is_stale(session: AsyncSession, row: CreativeBrief) -> bool:
    """已有的初稿是不是按这份简报的**旧版本**写的。

    ``write_content`` 把整份简报快照进任务入参（见 ``enqueue_draft``），这是
    对的：worker 不该在开写时再读一次库，把「用户确认的是哪一版」变成一个
    可能被并发改写的读。代价是改了简报之后，排队中或已完成的稿子仍然基于
    旧版 —— 不提示的话，用户会以为改简报就等于改稿子。
    """
    if row.conversation_id is None or row.brief_message_id is None:
        return False
    count = await session.scalar(
        select(func.count())
        .select_from(Task)
        .where(
            Task.workspace_id == row.workspace_id,
            Task.task_type == "write_content",
            Task.status.in_(
                (
                    TaskStatus.PENDING,
                    TaskStatus.READY,
                    TaskStatus.RUNNING,
                    TaskStatus.RETRYING,
                    TaskStatus.SUCCEEDED,
                )
            ),
            Task.input["conversation_id"].astext == str(row.conversation_id),
            Task.input["brief_message_id"].astext != str(row.brief_message_id),
        )
    )
    return bool(count)


async def _brief_view(session: AsyncSession, row: CreativeBrief) -> CreativeBriefOut:
    """读一份简报要顺带算的两件事：版本数、稿子是否过期。"""
    out = _brief_out(row, version=await _brief_version(session, row))
    out.draft_is_stale = await _draft_is_stale(session, row)
    return out


async def get_brief(
    session: AsyncSession, *, workspace_id: UUID, idea_id: UUID
) -> CreativeBriefOut:
    row = await session.scalar(
        select(CreativeBrief).where(
            CreativeBrief.idea_id == idea_id,
            CreativeBrief.workspace_id == workspace_id,
        )
    )
    if row is None:
        raise ApiError(404, "BRIEF_NOT_FOUND", "这个创意还没有简报")
    return await _brief_view(session, row)


async def update_brief(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    idea_id: UUID,
    user_id: UUID,
    payload: CreativeBriefUpdate,
) -> CreativeBriefOut:
    """人工改简报：合并字段 → 整体校验 → 插一条新版本 → 移动指针。

    先合并再整体校验，而不是逐字段校验后直接写：只有整体校验才能发现
    「每节都合法、但少了两节」这种结构性缺口。``BriefDoc`` 的约束
    （3~6 节、8~12 个标题）本来就是为了拦住「模型偷懒」，人工编辑同样
    没有豁免权。
    """
    row = await session.scalar(
        select(CreativeBrief).where(
            CreativeBrief.idea_id == idea_id,
            CreativeBrief.workspace_id == workspace_id,
        )
    )
    if row is None:
        raise ApiError(404, "BRIEF_NOT_FOUND", "这个创意还没有简报")

    patch = payload.model_dump(exclude_unset=True, exclude={"change_summary"}, mode="json")
    if not patch:
        raise ApiError(422, "BRIEF_PATCH_EMPTY", "没有提交任何要改的字段")

    merged = {**row.brief, **patch}
    try:
        brief = BriefDoc.model_validate(merged)
    except ValidationError as exc:
        raise ApiError(
            422,
            "BRIEF_INVALID",
            _describe_validation_error(exc),
            details={"errors": exc.errors(include_url=False)[:5]},
        ) from exc

    try:
        current = BriefDoc.model_validate(row.brief)
    except ValidationError:
        # 存量简报形状不合当前契约时不拦人：允许这次编辑把它改回合法形状。
        current = None
    if current is not None and brief == current:
        return await _brief_view(session, row)

    if row.conversation_id is not None:
        message = await conversation_service.edit_brief(
            session,
            workspace_id=workspace_id,
            user_id=user_id,
            conversation_id=row.conversation_id,
            payload=BriefEdit(
                brief=brief,
                change_summary=payload.change_summary or "人工修改简报",
            ),
        )
        row.brief_message_id = message.id

    row.brief = brief.model_dump(mode="json")
    # 用数据库时钟，不用进程时钟：created_at 是 DB 的 now()，两边机器有几秒
    # 偏差时，Python 写出的 updated_at 会比 created_at 还早，接口上看起来像
    # 「改完时间倒流」。
    row.updated_at = func.now()
    await session.commit()
    await session.refresh(row)
    return await _brief_view(session, row)


def _describe_validation_error(exc: ValidationError) -> str:
    """把 pydantic 的报错翻成一句人话。

    直接抛 ``str(exc)`` 会让界面弹出一大段带 URL 和 type 的英文，
    用户看完还是不知道自己该改哪一格。
    """
    parts: list[str] = []
    for err in exc.errors(include_url=False)[:3]:
        loc = ".".join(str(x) for x in err.get("loc", ()) if not isinstance(x, int))
        msg = err.get("msg", "")
        parts.append(f"{loc or '简报'}：{msg}")
    return "；".join(parts) or "简报不完整"


async def create_brief(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    idea_id: UUID,
    user_id: UUID,
    content_type: str = "ARTICLE",
) -> CreativeBriefOut:
    idea = await _get_idea_row(session, workspace_id=workspace_id, idea_id=idea_id)
    if idea.status != IdeaStatus.SELECTED:
        raise ApiError(409, "IDEA_NOT_SELECTED", "先采纳这个创意，再生成简报")

    existing = await session.scalar(
        select(CreativeBrief).where(
            CreativeBrief.idea_id == idea_id,
            CreativeBrief.workspace_id == workspace_id,
        )
    )
    if existing is not None:
        # 已有简报但初稿还没落库时，允许再次「采纳」补排一次写稿任务。
        # 否则用户会卡在一个永远没有 content_id 的简报上，前端只能等到超时。
        if (
            existing.content_id is None
            and existing.conversation_id is not None
            and existing.brief_message_id is not None
        ):
            await conversation_service.enqueue_draft(
                session,
                workspace_id=workspace_id,
                user_id=user_id,
                conversation_id=existing.conversation_id,
                payload=DraftRequest(
                    brief_message_id=existing.brief_message_id,
                    content_type=content_type,
                    title=idea.title,
                ),
                origin="CREATIVE",
            )
            await session.commit()
        return await _brief_view(session, existing)

    topic_id = await _ensure_topic_for_idea(session, workspace_id=workspace_id, idea=idea)
    evidence_indices = await _link_idea_evidence(
        session, workspace_id=workspace_id, topic_id=topic_id, idea=idea
    )
    # 简报的语气、结构和标题规则属于这个号，不属于这段模板代码。
    strategy_config = await _strategy_config(session, workspace_id)
    topic = await session.get(Topic, topic_id)
    topic_brief = dict(topic.brief or {}) if topic is not None else {}
    topic_brief["topic_title"] = topic.title if topic is not None else idea.title
    brief = _brief_from_idea(
        idea,
        evidence_indices=evidence_indices,
        style=_style_from_strategy(strategy_config),
        cta=_cta_from_strategy(strategy_config),
        topic_brief=topic_brief,
        rule=title_rule_of(strategy_config),
    )
    conversation = await conversation_service.create(
        session,
        workspace_id=workspace_id,
        user_id=user_id,
        payload=ConversationCreate(kind="DRAFT", title=idea.title, topic_id=topic_id),
    )
    message = await conversation_service.edit_brief(
        session,
        workspace_id=workspace_id,
        user_id=user_id,
        conversation_id=conversation.id,
        payload=BriefEdit(
            brief=brief,
            change_summary=f"来自创意 {idea.id}",
        ),
    )
    await conversation_service.enqueue_draft(
        session,
        workspace_id=workspace_id,
        user_id=user_id,
        conversation_id=conversation.id,
        payload=DraftRequest(
            brief_message_id=message.id,
            content_type=content_type,
            title=idea.title,
        ),
        origin="CREATIVE",
    )
    row = CreativeBrief(
        workspace_id=workspace_id,
        idea_id=idea_id,
        conversation_id=conversation.id,
        brief_message_id=message.id,
        brief=brief.model_dump(mode="json"),
        status="READY",
    )
    session.add(row)
    session_row = await session.get(CreativeSession, idea.session_id)
    if session_row is not None:
        session_row.status = SessionStatus.DRAFTED
        session_row.updated_at = datetime.now(UTC)
    await session.commit()
    await session.refresh(row)
    return await _brief_view(session, row)


async def list_feedback(
    session: AsyncSession, *, workspace_id: UUID, idea_id: UUID
) -> list[CreativeFeedbackOut]:
    """一条创意的完整评价历史，按时间正序。

    采纳率 = ACCEPT / (ACCEPT + REJECT)；编辑不进分母，但保留在历史里，
    因为「改过之后才采纳」和「原样采纳」对出题质量的含义不同。
    """
    await _get_idea_row(session, workspace_id=workspace_id, idea_id=idea_id)
    rows = (
        await session.scalars(
            select(CreativeFeedback)
            .where(
                CreativeFeedback.workspace_id == workspace_id,
                CreativeFeedback.idea_id == idea_id,
            )
            # created_at 是事务时间，同一请求里的两条反馈可能同一微秒；
            # 再用 uuidv7 兜底，否则历史顺序在并发/批量下不稳定。
            .order_by(CreativeFeedback.created_at.asc(), CreativeFeedback.id.asc())
        )
    ).all()
    return [CreativeFeedbackOut.model_validate(row) for row in rows]


async def delete_session(session: AsyncSession, *, workspace_id: UUID, session_id: UUID) -> None:
    """删掉一个创作会话。

    只删会话自己这一棵树（信号、创意、简报、反馈都靠 CASCADE 跟着走），
    不碰产出的资产：初稿是独立资产，用户在资产库里可能已经继续用了它。
    ``creative_*`` 到 ``contents`` 的外键是 SET NULL，所以删除后资产仍在，
    只是失去「从哪个会话来的」这条线索 —— 这是可接受的损失，反过来
    「删会话顺手删掉一篇已发布的稿子」是不可接受的。
    """
    row = await _get_row(session, workspace_id, session_id)
    await session.delete(row)
    await session.commit()
