
from __future__ import annotations

import time
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.errors import ApiError
from xing.models.content import Content, ContentVersion
from xing.models.profile import IpProfile
from xing.models.voice import (
    CreatorVoice,
    CreatorVoiceVersion,
    StyleExemplar,
    StyleFeedbackEvent,
)
from xing.schemas.task import TaskCreate
from xing.services import task_service
from xing.services.voice_exemplars import pick_exemplars as _pick_exemplars
from xing.services.voice_samples import MAX_SAMPLES
from xing.services.voice_samples import exemplars_of as _exemplars_of
from xing.services.voice_samples import sample_bodies as _samples
from xing.services.voice_samples import sample_documents as _sample_documents
from xing.services.voice_samples import title_samples as _title_samples
from xing.style import context as style_context
from xing.style import evaluate as style_evaluate
from xing.style import measure
from xing.style import title as style_title
from xing.style.diff import EditSignal

log = structlog.get_logger(__name__)

#: 每档至少多少篇才允许从 GENERAL 分裂出来。
VARIANT_MIN_SAMPLES = 8

#: 标题档案至少需要多少个历史标题。标题样本天然比正文多，5 个即可。
TITLE_MIN_SAMPLES = 5

#: 默认档位。样本不够时所有内容都用它。
GENERAL = "GENERAL"

#: 重算任务类型。只有这一个使用者，放在这里而不是常量模块。
DERIVE_TASK = "derive_voice"

#: 自动重算的合并窗口。批量导入 50 篇不该产生 50 个版本；10 分钟内的
#: 导入/定稿共享一个任务，窗口结束后再来一次，把这一批一起学进去。
AUTO_REBUILD_BUCKET_SECONDS = 600

#: 只有人给出的修改才直接进规则归纳。
#:
#: ``SELECTION`` 是「用户要求模型改、并且保留了结果」的弱信号：它先入库，
#: 但不在自动重算时消费。把它和亲手改稿混在一起，模型会逐步学成自己的口吻。
LEARNABLE_ORIGINS = ("USER_REVISION", "EXPLICIT")

async def get_voice(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    kind: str = "BODY",
    content_type: str = GENERAL,
) -> CreatorVoice | None:
    return await session.scalar(
        select(CreatorVoice).where(
            CreatorVoice.workspace_id == workspace_id,
            CreatorVoice.kind == kind,
            CreatorVoice.content_type == content_type,
            CreatorVoice.status == "ACTIVE",
        )
    )


async def ensure_voice(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    kind: str = "BODY",
    content_type: str = GENERAL,
) -> CreatorVoice:
    """取或建。非 GENERAL 档位要求该类型样本已够，否则拒绝分裂。"""
    voice = await get_voice(
        session, workspace_id=workspace_id, kind=kind, content_type=content_type
    )
    if voice is not None:
        return voice

    if content_type != GENERAL:
        samples = (
            await _title_samples(session, workspace_id=workspace_id, content_type=content_type)
            if kind == "TITLE"
            else await _sample_bodies(
                session, workspace_id=workspace_id, content_type=content_type
            )
        )
        if len(samples) < VARIANT_MIN_SAMPLES:
            raise ApiError(
                409,
                "VOICE_VARIANT_TOO_FEW_SAMPLES",
                f"「{content_type}」只有 {len(samples)} 篇正文，"
                f"够 {VARIANT_MIN_SAMPLES} 篇再单独立档；现在会并入 {GENERAL}",
            )

    voice = CreatorVoice(
        workspace_id=workspace_id,
        kind=kind,
        content_type=content_type,
        status="ACTIVE",
        sample_count=0,
        current_version_number=0,
        locked_fields=[],
        lock_version=0,
    )
    session.add(voice)
    await session.flush()
    return voice


async def rebuild(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    kind: str = "BODY",
    content_type: str = GENERAL,
    rules: dict[str, Any] | None = None,
    consumed_event_ids: list[UUID] | None = None,
) -> dict[str, Any]:
    """重算一档档案，产出一个新版本。幂等：样本没变时指纹相同，但仍发版本 ——
    版本号是「谁在什么时候认为他是什么样的」，不是内容哈希。
    """
    voice = await ensure_voice(
        session, workspace_id=workspace_id, kind=kind, content_type=content_type
    )
    # 指针推进必须在行锁内：两个并发重算各自读到 v3、各自写 v4，唯一约束
    # 会让后到的那个失败；更糟的是「谁先提交谁赢」而调用方看不出来。
    locked_voice = await session.scalar(
        select(CreatorVoice)
        .where(CreatorVoice.id == voice.id)
        .with_for_update()
    )
    if locked_voice is not None:
        voice = locked_voice
    exemplar_samples: list[tuple[UUID, str]] = []
    if kind == "TITLE":
        samples = await _title_samples(
            session, workspace_id=workspace_id, content_type=content_type
        )
        if len(samples) < TITLE_MIN_SAMPLES:
            raise ApiError(
                422,
                "VOICE_NO_TITLE_SAMPLES",
                f"至少需要 {TITLE_MIN_SAMPLES} 个历史标题才能建立标题档案",
            )
        fingerprints = [style_title.analyze_title(text) for _, text in samples]
        merged = style_title.aggregate(fingerprints)
        confidence = min(1.0, len(samples) / 5.0)
    else:
        samples = await _samples(
            session, workspace_id=workspace_id, content_type=content_type
        )
        if not samples:
            raise ApiError(
                422, "VOICE_NO_SAMPLES", "还没有可用来学习风格的正文（导入或定稿后会自动学习）"
            )
        # 范文只从人工写/导入的存量文章里取。生成稿即使已定稿，也不能成为下一篇
        # 的范文 —— 否则会出现「第一篇抄进第二篇、第二篇再抄进第三篇」的回灌。
        exemplar_samples = await _samples(
            session, workspace_id=workspace_id, content_type=content_type, imported_only=True
        )
        fingerprints = [measure.analyze(text) for _, text in samples]
        merged = measure.aggregate(fingerprints)
        confidence = min(1.0, len(samples) / 5.0)
    bodies = [text for _, text in samples]

    base_rules = await _base_rules(session, workspace_id=workspace_id, kind=kind)
    merged_rules = {**base_rules, **(rules or {})}
    if voice.locked_fields:
        # 用户锁定的字段不许被自动学习覆盖。锁的含义是「我说过的话比统计更权威」。
        # 保留值优先取上一版（它可能是用户或上一轮学习写进去的），其次取旧
        # ``ip_profiles.voice`` 的底座；两边都没有就不凭空造一个字段。
        current = await session.scalar(
            select(CreatorVoiceVersion).where(
                CreatorVoiceVersion.voice_id == voice.id,
                CreatorVoiceVersion.version_number == voice.current_version_number,
            )
        )
        previous_rules = dict(current.rules or {}) if current is not None else {}
        locked = set(voice.locked_fields)
        frozen = {
            key: previous_rules[key]
            for key in locked
            if key in previous_rules
        }
        frozen |= {
            key: base_rules[key]
            for key in locked
            if key in base_rules and key not in previous_rules
        }
        merged_rules = {k: v for k, v in merged_rules.items() if k not in locked} | frozen

    next_version = voice.current_version_number + 1
    session.add(
        CreatorVoiceVersion(
            workspace_id=workspace_id,
            voice_id=voice.id,
            version_number=next_version,
            fingerprint=merged,
            rules=merged_rules,
            confidence=Decimal(str(round(confidence, 2))),
            sample_count=len(bodies),
            derived_from={
                "samples": len(bodies),
                "content_ids": [str(cid) for cid, _ in samples],
                "consumed_events": len(consumed_event_ids or []),
                "builder": "style.measure.aggregate",
            },
        )
    )
    await session.flush()

    version_row = await session.scalar(
        select(CreatorVoiceVersion).where(
            CreatorVoiceVersion.voice_id == voice.id,
            CreatorVoiceVersion.version_number == next_version,
        )
    )
    if version_row is not None and kind == "BODY":
        for role, text, content_id in _pick_exemplars(exemplar_samples):
            session.add(
                StyleExemplar(
                    workspace_id=workspace_id,
                    version_id=version_row.id,
                    content_id=content_id,
                    role=role,
                    text=text,
                    char_count=len(text),
                )
            )

    voice.sample_count = len(bodies)
    voice.current_version_number = next_version
    voice.updated_at = datetime.now(UTC)
    voice.lock_version = CreatorVoice.lock_version + 1

    if consumed_event_ids:
        await session.execute(_consume_events(consumed_event_ids))

    await session.flush()
    log.info(
        "voice.rebuilt",
        workspace_id=str(workspace_id),
        kind=kind,
        content_type=content_type,
        version=next_version,
        samples=len(bodies),
        confidence=confidence,
    )
    return {
        "version_number": next_version,
        "sample_count": len(bodies),
        "confidence": round(confidence, 2),
        "fingerprint": merged,
        "rules": merged_rules,
    }


async def record_feedback(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    signal: EditSignal,
    origin: str,
    content_id: UUID | None = None,
    voice_id: UUID | None = None,
) -> StyleFeedbackEvent:
    """落一条反馈事件。**不碰档案**：学习只在 ``rebuild`` 里发生。"""
    event = StyleFeedbackEvent(
        workspace_id=workspace_id,
        voice_id=voice_id,
        content_id=content_id,
        origin=origin,
        edit_type=signal.edit_type,
        scope=signal.scope,
        signal=signal.signal,
        before_text=signal.before_text[:4000],
        after_text=signal.after_text[:4000],
        confidence=Decimal(str(round(signal.confidence, 2))),
        status="PENDING",
    )
    session.add(event)
    return event


async def pending_events(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    limit: int = 40,
    origins: tuple[str, ...] | None = None,
    edit_types: tuple[str, ...] | None = None,
) -> list[StyleFeedbackEvent]:
    """待消费事件。``origins`` / ``edit_types`` 为 ``None`` 时不过滤（审计用）。

    重算必须同时过滤：只取人给的、且属于 VOICE/TONE 的事件。否则积压的
    FACT / PLATFORM 事件会占满 ``limit``，把新来的语气修改挤出窗口 ——
    表现是「我改了很多，档案却没动」。
    """
    query = select(StyleFeedbackEvent).where(
        StyleFeedbackEvent.workspace_id == workspace_id,
        StyleFeedbackEvent.status == "PENDING",
    )
    if origins is not None:
        query = query.where(StyleFeedbackEvent.origin.in_(origins))
    if edit_types is not None:
        query = query.where(StyleFeedbackEvent.edit_type.in_(edit_types))
    rows = await session.execute(
        query.order_by(StyleFeedbackEvent.created_at.desc(), StyleFeedbackEvent.id).limit(limit)
    )
    return list(rows.scalars())


async def list_feedback(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    status: str | None = "PENDING",
    limit: int = 50,
) -> list[StyleFeedbackEvent]:
    query = select(StyleFeedbackEvent).where(
        StyleFeedbackEvent.workspace_id == workspace_id
    )
    if status:
        query = query.where(StyleFeedbackEvent.status == status)
    rows = await session.execute(
        query.order_by(StyleFeedbackEvent.created_at.desc(), StyleFeedbackEvent.id).limit(
            max(1, min(limit, 200))
        )
    )
    return list(rows.scalars())


async def resolve_feedback(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    event_id: UUID,
    action: str,
) -> StyleFeedbackEvent:
    event = (
        await session.execute(
            select(StyleFeedbackEvent)
            .where(
                StyleFeedbackEvent.id == event_id,
                StyleFeedbackEvent.workspace_id == workspace_id,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if event is None:
        raise ApiError(404, "VOICE_FEEDBACK_NOT_FOUND", "反馈事件不存在")
    if event.status != "PENDING":
        raise ApiError(
            409,
            "VOICE_FEEDBACK_NOT_PENDING",
            f"这条反馈已经处理过（{event.status}）",
        )

    if action == "CONSUME":
        # 人确认了「模型按我的要求改出来的这一版」，弱信号升级为人工信号；
        # 否则 derive_voice 会继续按 SELECTION 把它挡在自动学习之外。
        if event.origin == "SELECTION":
            event.origin = "USER_REVISION"
        event.status = "CONSUMED"
        event.consumed_at = datetime.now(UTC)
    elif action == "REJECT":
        event.status = "REJECTED"
    else:
        raise ApiError(422, "BAD_FEEDBACK_ACTION", "action 只能是 CONSUME 或 REJECT")
    await session.flush()
    await session.refresh(event)
    return event


async def style_section(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    content_type: str = GENERAL,
    include_exemplars: bool = True,
) -> str | None:
    """给写作提示词的那一段。没有档案时退回旧 ``ip_profiles.voice``。

    退回旧数据不是兼容摆设：老工作区的 ``voice`` 里存着用户手写的语气与禁用词，
    那是明确的偏好，比统计量更权威。以前它被压成
    ``tone=克制；metrics={'char_count': 5200}`` 塞给模型，现在只取其中
    **可执行**的部分。

    ``include_exemplars``：写稿主链路（``context.builder``）传 ``False`` —— 审计
    发现固定取同一篇《货拉拉》三段范文会把社会悲剧的哀悼节奏带进消费稿，且与
    旧稿标题同源；预览接口仍默认 ``True``，供人看「机器读到的语感」。
    """
    voice = None
    # 先找这一档（如 ARTICLE），没有再退 GENERAL。退档不是降级容错，是设计：
    # 一个账号的「通用语感」比「文体语感」更早存在，也更可靠。
    for candidate in _candidates(content_type):
        voice = await get_voice(
            session, workspace_id=workspace_id, kind="BODY", content_type=candidate
        )
        if voice is not None:
            break
    if voice is not None:
        version = await session.scalar(
            select(CreatorVoiceVersion).where(
                CreatorVoiceVersion.voice_id == voice.id,
                CreatorVoiceVersion.version_number == voice.current_version_number,
            )
        )
        if version is not None:
            exemplars = await _exemplars_of(session, version.id) if include_exemplars else []
            rendered = style_context.render(
                fingerprint=version.fingerprint,
                rules=version.rules,
                exemplars=exemplars,
                confidence=float(version.confidence),
            )
            if rendered:
                return rendered

    legacy = await _legacy_voice(session, workspace_id=workspace_id)
    if not legacy:
        return None
    return style_context.render(rules=_legacy_rules(legacy), confidence=0.0)


async def style_pack(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    content_type: str = GENERAL,
    budget: int = style_context.STYLE_PACK_TOKENS,
) -> str | None:
    """写作主链路的风格包：硬约束 + **整篇**作者原文，给模型照着写。

    这是「风格仿写」的入口。与 :func:`style_section` 的分工：

    - ``style_section``：统计习惯 + 禁令 + 3 段切片范文 —— 给预览/诊断、
      humanize/variant 这些小输入配方用，``STYLE_TOKENS`` 900 就够。
    - ``style_pack``：**不出现任何统计数字**，把作者自己写过的完整文章
      （当前版本不是机写的，见 ``voice_samples``）按同体裁优先、整篇不截断
      地装进 prompt，外加少量可执行禁令。900 token 装不下任何一篇完整文章，
      所以单开预算。

    没有风格档案时也能工作：只要导入过作者原文，就有范文可学。
    """
    rules: dict[str, Any] = {}
    for candidate in _candidates(content_type):
        voice = await get_voice(
            session, workspace_id=workspace_id, kind="BODY", content_type=candidate
        )
        if voice is None:
            continue
        version = await session.scalar(
            select(CreatorVoiceVersion).where(
                CreatorVoiceVersion.voice_id == voice.id,
                CreatorVoiceVersion.version_number == voice.current_version_number,
            )
        )
        if version is not None:
            rules = dict(version.rules or {})
            break
    # 旧画像里的禁用词/语气是用户亲手写的，档案没有覆盖时继续生效。
    legacy = _legacy_rules(await _legacy_voice(session, workspace_id=workspace_id))
    merged_rules = {**legacy, **rules}

    max_works = 3 if content_type == "ARTICLE" else 2
    works: list[tuple[str, str, str]] = []
    seen: set[UUID] = set()
    for candidate in _candidates(content_type):
        rows = await _sample_documents(
            session, workspace_id=workspace_id, content_type=candidate
        )
        for content_id, title, kind, body in rows:
            if content_id in seen:
                continue
            seen.add(content_id)
            works.append((title, kind, body))
            if len(works) >= max_works:
                break
        if len(works) >= max_works:
            break
    return style_context.render_pack(
        rules=merged_rules,
        works=works,
        budget=budget,
        max_works=max_works,
    )


async def voice_shape(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    content_type: str = GENERAL,
) -> style_context.VoiceShape | None:
    """这份档案的「形态指标」：段落多长、有没有小标题、句子多长。

    与 ``style_section`` 走同一套取档顺序（先该体裁档、再 GENERAL），但只返回
    几个数字 —— 给 ``prompts.formats`` 决定体裁模板里哪些形态条款该让位给
    作者档案，而不是让提示词里出现两段互相打架的段落长度要求。
    """
    for candidate in _candidates(content_type):
        voice = await get_voice(
            session, workspace_id=workspace_id, kind="BODY", content_type=candidate
        )
        if voice is None:
            continue
        version = await session.scalar(
            select(CreatorVoiceVersion).where(
                CreatorVoiceVersion.voice_id == voice.id,
                CreatorVoiceVersion.version_number == voice.current_version_number,
            )
        )
        if version is None:
            continue
        return style_context.shape_of(version.fingerprint, float(version.confidence))
    return None


async def title_section(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    content_type: str = GENERAL,
) -> str | None:
    """标题编辑用的一段偏好。没有标题档案时退回旧 voice 的禁用词。"""
    voice = None
    for candidate in _candidates(content_type):
        voice = await get_voice(
            session, workspace_id=workspace_id, kind="TITLE", content_type=candidate
        )
        if voice is not None:
            break
    if voice is not None:
        version = await session.scalar(
            select(CreatorVoiceVersion).where(
                CreatorVoiceVersion.voice_id == voice.id,
                CreatorVoiceVersion.version_number == voice.current_version_number,
            )
        )
        if version is not None:
            rendered = style_title.render(version.fingerprint, version.rules)
            if rendered:
                return rendered

    legacy = _legacy_rules(await _legacy_voice(session, workspace_id=workspace_id))
    banned = legacy.get("banned")
    if isinstance(banned, list) and banned:
        return "【标题偏好】\n标题禁用词：" + "、".join(str(word) for word in banned[:20]) + "。"
    return None


async def voice_detail(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    kind: str = "BODY",
    content_type: str = GENERAL,
) -> dict[str, Any]:
    """给接口用的完整档案：指纹 + 规则 + 范文 + 置信度 + 版本。"""
    voice = await get_voice(
        session, workspace_id=workspace_id, kind=kind, content_type=content_type
    )
    if voice is None:
        return {
            "exists": False,
            "kind": kind,
            "content_type": content_type,
            "version_number": 0,
            "confidence": 0.0,
            "sample_count": 0,
            "fingerprint": {},
            "rules": {},
            "exemplars": [],
            "locked_fields": [],
        }

    version = await session.scalar(
        select(CreatorVoiceVersion).where(
            CreatorVoiceVersion.voice_id == voice.id,
            CreatorVoiceVersion.version_number == voice.current_version_number,
        )
    )
    exemplars = await _exemplars_of(session, version.id) if version else []
    # 只数「会让下一次重算真的变化」的事件。SELECTION（模型改写）、FACT、
    # PLATFORM 也会留在 PENDING 等审计/后续使用，但它们不是用户等着被学的东西；
    # 把它们算进来，界面会永远显示「还有 N 条没学」。
    pending = await session.scalar(
        select(func.count())
        .select_from(StyleFeedbackEvent)
        .where(
            StyleFeedbackEvent.workspace_id == workspace_id,
            StyleFeedbackEvent.status == "PENDING",
            StyleFeedbackEvent.origin.in_(LEARNABLE_ORIGINS),
            StyleFeedbackEvent.edit_type.in_(("VOICE", "TONE")),
        )
    )
    return {
        "exists": True,
        "kind": voice.kind,
        "content_type": voice.content_type,
        "version_number": voice.current_version_number,
        "confidence": float(version.confidence) if version else 0.0,
        "sample_count": voice.sample_count,
        "fingerprint": version.fingerprint if version else {},
        "rules": version.rules if version else {},
        "exemplars": [
            {"role": role, "text": text, "char_count": len(text)} for role, text in exemplars
        ],
        "locked_fields": list(voice.locked_fields or []),
        "pending_feedback": int(pending or 0),
    }


VOICE_RULE_FIELDS = ("tone", "habits", "banned", "avoid_patterns")


def _clean_rule_value(key: str, value: Any) -> Any:
    if key == "tone":
        return str(value).strip() if isinstance(value, str) else ""
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    return []


async def update_rules(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    kind: str = "BODY",
    content_type: str = GENERAL,
    rule_changes: dict[str, Any] | None = None,
    locked_fields: list[str] | None = None,
) -> dict[str, Any]:
    """手动修正规则并更新锁定字段。

    规则改动会产生新版本；只改锁不制造一个内容完全相同的新版。自动重算仍会读取
    ``locked_fields``，把用户锁住的键从统计/LLM 归纳结果里冻结为当前值。
    """
    voice = await get_voice(
        session, workspace_id=workspace_id, kind=kind, content_type=content_type
    )
    if voice is None or voice.current_version_number <= 0:
        raise ApiError(409, "VOICE_NOT_READY", "还没有可编辑的风格档案，请先导入正文并重算")
    locked_voice = await session.scalar(
        select(CreatorVoice).where(CreatorVoice.id == voice.id).with_for_update()
    )
    if locked_voice is not None:
        voice = locked_voice
    version = await session.scalar(
        select(CreatorVoiceVersion).where(
            CreatorVoiceVersion.voice_id == voice.id,
            CreatorVoiceVersion.version_number == voice.current_version_number,
        )
    )
    if version is None:
        raise ApiError(409, "VOICE_NOT_READY", "当前风格版本不存在，请先重新学习")

    previous_rules = dict(version.rules or {})
    merged = dict(previous_rules)
    changed_fields: list[str] = []
    for key, raw in (rule_changes or {}).items():
        if key not in VOICE_RULE_FIELDS:
            continue
        cleaned = _clean_rule_value(key, raw)
        if cleaned:
            merged[key] = cleaned
        else:
            merged.pop(key, None)
        if merged.get(key) != previous_rules.get(key):
            changed_fields.append(key)

    locks_changed = False
    if locked_fields is not None:
        normalized_locks = [key for key in VOICE_RULE_FIELDS if key in set(locked_fields)]
        locks_changed = normalized_locks != list(voice.locked_fields or [])
        voice.locked_fields = normalized_locks

    if changed_fields:
        next_version = voice.current_version_number + 1
        session.add(
            CreatorVoiceVersion(
                workspace_id=workspace_id,
                voice_id=voice.id,
                version_number=next_version,
                fingerprint=dict(version.fingerprint or {}),
                rules=merged,
                confidence=version.confidence,
                sample_count=version.sample_count,
                derived_from={
                    "builder": "manual_rules",
                    "base_version": version.version_number,
                    "changed_fields": sorted(changed_fields),
                },
            )
        )
        voice.current_version_number = next_version

    if changed_fields or locks_changed:
        voice.lock_version = CreatorVoice.lock_version + 1
        await session.flush()
    return await voice_detail(
        session, workspace_id=workspace_id, kind=kind, content_type=content_type
    )


async def evaluation_body(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    content_id: UUID,
    version_number: int | None = None,
) -> tuple[str, int]:
    """取一篇已落库正文用于评测。返回 ``(body, version_number)``。"""
    content = (
        await session.execute(
            select(Content.current_version_number).where(
                Content.id == content_id,
                Content.workspace_id == workspace_id,
                Content.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if content is None:
        raise ApiError(404, "CONTENT_NOT_FOUND", "内容不存在")

    number = version_number or int(content)
    body = await session.scalar(
        select(ContentVersion.body).where(
            ContentVersion.content_id == content_id,
            ContentVersion.workspace_id == workspace_id,
            ContentVersion.version_number == number,
        )
    )
    if body is None:
        raise ApiError(404, "VERSION_NOT_FOUND", f"版本不存在: v{number}")
    return body, number


async def enqueue_capture(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    content_id: UUID,
    created_by: UUID,
    previous: int,
    current: int,
    machine_authored: bool = False,
    origin: str = "USER_REVISION",
):
    """排一次「两版正文差异」分析。失败只记日志，不阻断保存。

    放在 service 层而不是调用方各写一份：``/contents`` 与 ``/assets`` 是两条
    保存路径，漏掉任何一条都会让「作者改了自己的导入稿」变成无信号。
    """
    if machine_authored or previous < 1 or current <= previous:
        return None
    try:
        return await task_service.create_task(
            session,
            workspace_id=workspace_id,
            created_by=created_by,
            payload=TaskCreate(
                task_type="capture_style_feedback",
                priority=20,
                input={
                    "content_id": str(content_id),
                    "base_version": previous,
                    "new_version": current,
                    "origin": origin,
                },
                dedup_key=f"{content_id}:v{current}:style",
            ),
        )
    except Exception as exc:  # noqa: BLE001 —— 学习失败不能挡住保存
        log.warning(
            "voice.capture_skipped",
            workspace_id=str(workspace_id),
            content_id=str(content_id),
            error=str(exc)[:200],
        )
        return None


async def enqueue_rebuild(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    created_by: UUID,
    kind: str = "BODY",
    content_type: str = GENERAL,
    strict: bool = False,
    source: str = "manual",
):
    """排一次重算。

    - ``source=manual``：幂等键跟当前版本号走，同一版本连点去重，版本推进后
      下一次才是新任务。
    - ``source=auto``：按 10 分钟窗口合并。批量导入会连续触发几十次，按版本
      编号会让 worker 每篇都重算一遍，产出几十个只差一篇样本的版本。

    为什么不用固定键：``dedup_key`` 是全生命周期唯一的。固定成
    ``voice:BODY:GENERAL`` 时，第一次成功之后所有请求都会命中那条已完成的任务，
    档案永远停在 v1。把版本号放进键里，同一版本的连点被去重，版本推进后
    下一次重算才是新任务；失败/取消则交给 ``retry_aware_key`` 换键重试。
    """
    # 没有样本时不要在队列里造一个注定失败的任务。自动触发（导入/定稿）
    # 静默跳过；手动触发要立刻告诉用户「先导入或定稿几篇」。
    if kind == "TITLE":
        titles = await _title_samples(
            session, workspace_id=workspace_id, content_type=content_type
        )
        if len(titles) < TITLE_MIN_SAMPLES:
            if strict:
                raise ApiError(
                    422,
                    "VOICE_NO_TITLE_SAMPLES",
                    f"至少需要 {TITLE_MIN_SAMPLES} 个历史标题才能建立标题档案",
                )
            return None
    elif kind == "BODY":
        samples = await _samples(
            session, workspace_id=workspace_id, content_type=content_type
        )
        if not samples:
            if strict:
                raise ApiError(
                    422,
                    "VOICE_NO_SAMPLES",
                    "还没有可用来学习风格的正文（导入或定稿后会自动学习）",
                )
            return None
        if content_type != GENERAL and len(samples) < VARIANT_MIN_SAMPLES:
            if strict:
                raise ApiError(
                    409,
                    "VOICE_VARIANT_TOO_FEW_SAMPLES",
                    f"「{content_type}」只有 {len(samples)} 篇正文，"
                    f"够 {VARIANT_MIN_SAMPLES} 篇再单独立档；现在会并入 {GENERAL}",
                )
            return None

    voice = await get_voice(
        session, workspace_id=workspace_id, kind=kind, content_type=content_type
    )
    if source == "auto":
        bucket = int(time.time() // AUTO_REBUILD_BUCKET_SECONDS)
        base = f"voice:auto:{kind}:{content_type}:b{bucket}"
    else:
        version = voice.current_version_number if voice else 0
        base = f"voice:{kind}:{content_type}:v{version}"
    dedup_key = await task_service.retry_aware_key(
        session, workspace_id=workspace_id, base=base
    )
    return await task_service.create_task(
        session,
        workspace_id=workspace_id,
        created_by=created_by,
        payload=TaskCreate(
            task_type=DERIVE_TASK,
            priority=10,
            input={
                "kind": kind,
                "content_type": content_type,
                "actor_id": str(created_by),
            },
            dedup_key=dedup_key,
        ),
    )


async def evaluate_text(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    text: str,
    content_type: str = GENERAL,
) -> dict[str, Any]:
    """拿一篇正文跟作者自己的分布比。

    参照系有两条：当前档案的指纹（指针）与该作者所有样本两两距离的包络。
    只有前者时只能报距离、给不出分位数；只有后者时不知道该跟谁比。两条都在，
    才输出 ``IN_ENVELOPE`` / ``DRIFTED``；缺一条就老实返回 ``UNKNOWN``。
    """
    version = None
    for candidate in _candidates(content_type):
        voice = await get_voice(
            session, workspace_id=workspace_id, kind="BODY", content_type=candidate
        )
        if voice is not None:
            version = await session.scalar(
                select(CreatorVoiceVersion).where(
                    CreatorVoiceVersion.voice_id == voice.id,
                    CreatorVoiceVersion.version_number == voice.current_version_number,
                )
            )
            if version is not None:
                break

    samples: list[tuple[UUID, str]] = []
    for candidate in _candidates(content_type):
        samples = await _samples(session, workspace_id=workspace_id, content_type=candidate)
        if samples:
            break
    fingerprints = [measure.analyze(body) for _, body in samples]
    envelope = style_evaluate.envelope(fingerprints)
    result = style_evaluate.evaluate(
        text,
        reference=version.fingerprint if version is not None else None,
        env=envelope,
        references=fingerprints,
    )
    return {
        **result,
        "content_type": content_type,
        "version_number": int(version.version_number) if version is not None else 0,
        "reference_docs": len(samples),
    }


async def sample_texts(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    content_type: str = GENERAL,
) -> list[str]:
    """公开的样本读取：给离线校准/评测脚本用，避免脚本依赖私有函数。"""
    return [
        text
        for _, text in await _samples(
            session, workspace_id=workspace_id, content_type=content_type
        )
    ]


async def _sample_bodies(
    session: AsyncSession, *, workspace_id: UUID, content_type: str
) -> list[str]:
    return [
        text
        for _, text in await _samples(session, workspace_id=workspace_id, content_type=content_type)
    ]


def _candidates(content_type: str) -> tuple[str, ...]:
    return (content_type,) if content_type == GENERAL else (content_type, GENERAL)


async def _legacy_voice(session: AsyncSession, *, workspace_id: UUID) -> dict[str, Any]:
    raw = await session.scalar(
        select(IpProfile.voice).where(IpProfile.workspace_id == workspace_id)
    )
    return raw if isinstance(raw, dict) else {}


def _legacy_rules(voice: dict[str, Any]) -> dict[str, Any]:
    """旧 ``voice`` → 可执行规则。只搬能落地的字段，统计量一律丢掉。"""
    rules: dict[str, Any] = {}
    banned = voice.get("banned")
    if isinstance(banned, list):
        rules["banned"] = [str(w).strip() for w in banned if str(w).strip()]
    tone = voice.get("tone")
    if isinstance(tone, str) and tone.strip():
        rules["tone"] = tone.strip()
    # ``preferred`` / ``rhythm`` 是形容词（「克制」「偏短」），没法机检，
    # 也不该伪装成约束。它们由指纹算出的人话代替，这里只搬能落地的字段。
    return rules


async def _base_rules(session: AsyncSession, *, workspace_id: UUID, kind: str) -> dict[str, Any]:
    """规则底座：用户手写的偏好优先，其余留空由指纹渲染时补。"""
    return _legacy_rules(await _legacy_voice(session, workspace_id=workspace_id))


def _consume_events(event_ids: list[UUID]) -> Any:
    return (
        update(StyleFeedbackEvent)
        .where(StyleFeedbackEvent.id.in_(event_ids))
        .values(status="CONSUMED", consumed_at=datetime.now(UTC))
    )


__all__ = [
    "AUTO_REBUILD_BUCKET_SECONDS",
    "DERIVE_TASK",
    "GENERAL",
    "LEARNABLE_ORIGINS",
    "MAX_SAMPLES",
    "TITLE_MIN_SAMPLES",
    "VARIANT_MIN_SAMPLES",
    "ensure_voice",
    "enqueue_capture",
    "enqueue_rebuild",
    "evaluate_text",
    "update_rules",
    "evaluation_body",
    "get_voice",
    "list_feedback",
    "pending_events",
    "rebuild",
    "record_feedback",
    "resolve_feedback",
    "sample_texts",
    "style_pack",
    "style_section",
    "title_section",
    "voice_detail",
]
