"""创作者风格档案接口。

六个端点各管一件事，职责不重叠：

    GET  /voice            现在学到的样子（指纹 + 规则 + 范文 + 置信度）
    PATCH /voice           手动修正规则 / 锁定字段（自动学习不覆盖）
    GET  /voice/preview    它会以什么形式进提示词（这是用户唯一能审的东西）
    POST /voice/rebuild    重新学一遍（异步：要算指纹、要问模型）
    POST /voice/evaluate   拿一篇正文跟作者自己的分布比（自包络）
    POST /voice/feedback   显式反馈（同步：只落一条事件）

``preview`` 单独存在的理由：``fingerprint`` 里的 30 个数字对用户没有意义，
但渲染后的三段话他能判断「像不像我」。没有这个端点，风格就是黑箱。
"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Query, status

from xing.api.deps import ContentWrite, CurrentUserId, ProfileWrite, WorkspaceDb
from xing.core.errors import ApiError
from xing.schemas.conversation import TaskRef
from xing.schemas.voice import (
    VoiceEvaluateIn,
    VoiceEvaluateOut,
    VoiceFeedbackEventOut,
    VoiceFeedbackIn,
    VoiceFeedbackOut,
    VoiceFeedbackResolveIn,
    VoiceOut,
    VoicePreviewOut,
    VoiceRebuildIn,
    VoiceRulesPatch,
)
from xing.services import voice_service
from xing.style import diff as style_diff

router = APIRouter(prefix="/workspaces/{workspace_id}/voice", tags=["voice"])


@router.get("", response_model=VoiceOut, summary="风格档案")
async def get_voice(
    workspace_id: UUID,
    session: WorkspaceDb,
    _perm: ContentWrite,
    content_type: str = "GENERAL",
    kind: str = "BODY",
) -> VoiceOut:
    detail = await voice_service.voice_detail(
        session, workspace_id=workspace_id, kind=kind, content_type=content_type
    )
    return VoiceOut.model_validate(detail)


@router.patch("", response_model=VoiceOut, summary="手动修正风格规则")
async def patch_voice(
    workspace_id: UUID,
    payload: VoiceRulesPatch,
    session: WorkspaceDb,
    _perm: ProfileWrite,
) -> VoiceOut:
    """手动编辑可执行规则，并显式锁定不想被自动学习覆盖的字段。"""
    if not payload.has_changes():
        raise ApiError(422, "VOICE_PATCH_EMPTY", "至少提交一个规则字段或 locked_fields")
    changes = payload.model_dump(exclude_unset=True)
    kind = str(changes.pop("kind", "BODY"))
    content_type = str(changes.pop("content_type", "GENERAL"))
    locked_fields = (
        changes.pop("locked_fields", None)
        if "locked_fields" in payload.model_fields_set
        else None
    )
    detail = await voice_service.update_rules(
        session,
        workspace_id=workspace_id,
        kind=kind,
        content_type=content_type,
        rule_changes=changes,
        locked_fields=locked_fields,
    )
    return VoiceOut.model_validate(detail)


@router.get("/preview", response_model=VoicePreviewOut, summary="渲染后的风格提示词")
async def preview_voice(
    workspace_id: UUID,
    session: WorkspaceDb,
    _perm: ContentWrite,
    content_type: str = "GENERAL",
    kind: str = "BODY",
) -> VoicePreviewOut:
    if kind == "TITLE":
        text = await voice_service.title_section(
            session, workspace_id=workspace_id, content_type=content_type
        )
    else:
        # 预览要展示「真正进写作 prompt 的那一段」：整篇原文范文 + 硬约束，
        # 而不是旧的统计三件套。没有范文时才退回旧渲染。
        text = await voice_service.style_pack(
            session, workspace_id=workspace_id, content_type=content_type
        ) or await voice_service.style_section(
            session, workspace_id=workspace_id, content_type=content_type
        )
    detail = await voice_service.voice_detail(
        session, workspace_id=workspace_id, kind=kind, content_type=content_type
    )
    return VoicePreviewOut(
        text=text,
        version_number=int(detail.get("version_number") or 0),
        confidence=float(detail.get("confidence") or 0.0),
    )


@router.post(
    "/rebuild",
    response_model=TaskRef,
    status_code=status.HTTP_202_ACCEPTED,
    summary="重算风格档案",
)
async def rebuild_voice(
    workspace_id: UUID,
    payload: VoiceRebuildIn,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _perm: ProfileWrite,
) -> TaskRef:
    """异步：算指纹要分词、归纳规则要问模型，都不该压在请求里。

    ``dedup_key`` 按档位生成 —— 连点两次「重新学习」不该跑两遍同样的活。
    """
    task = await voice_service.enqueue_rebuild(
        session,
        workspace_id=workspace_id,
        created_by=user_id,
        kind=payload.kind,
        content_type=payload.content_type,
        strict=True,
    )
    return TaskRef(task_id=task.id, dedup_key=task.dedup_key)


@router.post("/evaluate", response_model=VoiceEvaluateOut, summary="自包络评测")
async def evaluate_voice(
    workspace_id: UUID,
    payload: VoiceEvaluateIn,
    session: WorkspaceDb,
    _perm: ContentWrite,
) -> VoiceEvaluateOut:
    """拿一段正文跟作者自己的分布比。

    输入二选一：直接给 ``text``（还没保存的草稿），或给 ``content_id``
    （``version_number`` 缺省取当前版本）。输出只有分位数与可执行的差异项，
    没有总分 —— 没有校准集的「风格 82 分」是假精度。
    """
    if payload.text and payload.text.strip():
        text = payload.text
    elif payload.content_id:
        try:
            content_id = UUID(payload.content_id)
        except ValueError as exc:
            raise ApiError(422, "BAD_CONTENT_ID", "content_id 不是合法 UUID") from exc
        text, _ = await voice_service.evaluation_body(
            session,
            workspace_id=workspace_id,
            content_id=content_id,
            version_number=payload.version_number,
        )
    else:
        raise ApiError(422, "EVALUATE_INPUT_REQUIRED", "text 与 content_id 至少要给一个")

    result = await voice_service.evaluate_text(
        session,
        workspace_id=workspace_id,
        text=text,
        content_type=payload.content_type,
    )
    return VoiceEvaluateOut.model_validate(result)


@router.get(
    "/feedback",
    response_model=list[VoiceFeedbackEventOut],
    summary="反馈事件列表",
)
async def list_feedback(
    workspace_id: UUID,
    session: WorkspaceDb,
    _perm: ContentWrite,
    status_filter: str = Query("PENDING", alias="status"),
    limit: int = Query(50, ge=1, le=200),
) -> list[VoiceFeedbackEventOut]:
    events = await voice_service.list_feedback(
        session,
        workspace_id=workspace_id,
        status=status_filter,
        limit=limit,
    )
    return [
        VoiceFeedbackEventOut(
            id=str(event.id),
            origin=event.origin,
            edit_type=event.edit_type,
            scope=event.scope,
            signal=event.signal,
            before_text=event.before_text,
            after_text=event.after_text,
            confidence=float(event.confidence),
            status=event.status,
            created_at=event.created_at,
        )
        for event in events
    ]


@router.post(
    "/feedback/{event_id}/resolve",
    response_model=VoiceFeedbackEventOut,
    summary="确认或忽略一条反馈",
)
async def resolve_feedback(
    workspace_id: UUID,
    event_id: UUID,
    payload: VoiceFeedbackResolveIn,
    session: WorkspaceDb,
    _perm: ContentWrite,
) -> VoiceFeedbackEventOut:
    event = await voice_service.resolve_feedback(
        session,
        workspace_id=workspace_id,
        event_id=event_id,
        action=payload.action,
    )
    return VoiceFeedbackEventOut(
        id=str(event.id),
        origin=event.origin,
        edit_type=event.edit_type,
        scope=event.scope,
        signal=event.signal,
        before_text=event.before_text,
        after_text=event.after_text,
        confidence=float(event.confidence),
        status=event.status,
        created_at=event.created_at,
    )


@router.post("/feedback", response_model=VoiceFeedbackOut, summary="显式反馈")
async def submit_feedback(
    workspace_id: UUID,
    payload: VoiceFeedbackIn,
    session: WorkspaceDb,
    _perm: ContentWrite,
) -> VoiceFeedbackOut:
    """同步落一条事件，不重算档案。

    为什么不立刻学：一次「这句不像我」可能只是不喜欢这个观点。信号要攒成批次，
    由 ``derive_voice`` 统一消费 —— 这是防止一次偶然修改污染整个模型的那道闸。
    """
    signal = style_diff.classify(payload.before, payload.after)
    if signal is None:
        return VoiceFeedbackOut(recorded=False)

    content_id = None
    if payload.content_id:
        try:
            content_id = UUID(payload.content_id)
        except ValueError as exc:
            raise ApiError(422, "BAD_CONTENT_ID", "content_id 不是合法 UUID") from exc
    event = await voice_service.record_feedback(
        session,
        workspace_id=workspace_id,
        signal=signal,
        origin=payload.origin,
        content_id=content_id,
    )
    await session.flush()
    return VoiceFeedbackOut(
        recorded=True,
        edit_type=event.edit_type,
        signal=event.signal,
        confidence=float(event.confidence),
    )


__all__ = ["router"]
