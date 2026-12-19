"""第一个真实 Agent：把一条任务变成一篇待审内容。

刻意做小。这里不含规划、不含多步推理、不含工具调用 —— Phase 1b 的目标不是
「智能」，而是让 **一次真实执行** 在数据库里留下完整痕迹：
``agent_runs`` 一行、``llm_calls`` 一行、``contents`` + ``content_versions``
各一行，金额与 token 能对得上。

三件必须有的事：

1. **幂等**。任务因租约丢失被接管后会重跑，重跑不能产出第二篇内容。
   判据是 ``contents.source_task_id``（唯一索引），不是内存状态。
2. **失败留痕**。预算耗尽、模型空响应都必须让 run 进 FAILED 并带上 code，
   而不是抛个字符串了事。
3. **越权检查**。worker 是 BYPASSRLS，``topic_id``/``decision_id`` 指向别的
   租户不会被数据库挡住，所以这里显式校验归属。

上游调研结论通过 ``agents.upstream`` 读取，只取摘要文本，不取整条外部事件 ——
引用关系靠 ``content_versions.metadata.event_id`` 记，正文里不塞 URL。
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any
from uuid import UUID

import structlog
from pydantic import ValidationError
from sqlalchemy import select

from xing.agents import runtime, upstream
from xing.content import segments as segment_tools
from xing.content.evidence import (  # noqa: F401  （EvidenceLine 从这里再导出）
    EvidenceLine,
    load_citable_evidence,
)
from xing.content.length import (  # noqa: F401  （篇幅表已搬到 xing.content.length）
    _FALLBACK_GUIDE,
    LENGTH_GUIDES,
    VALID_CONTENT_TYPES,
    LengthGuide,
    guide_for,
    length_guide,
)
from xing.context import builder as context_builder
from xing.core.config import settings
from xing.core.errors import NonRetryableError
from xing.creative import diversity
from xing.db.worker import WorkerSession
from xing.editorial.gates import check_grounding
from xing.knowledge import usage
from xing.models.content import Content, ContentStatus, ContentType, ContentVersion
from xing.models.conversation import Conversation
from xing.models.core import WorkspaceMember, WorkspaceRole
from xing.models.creative import CreativeBrief
from xing.models.decision import Decision
from xing.models.runtime import LlmPurpose
from xing.models.topic import Topic
from xing.prompts import compose, render
from xing.schemas.brief import BriefDoc
from xing.services import activity_service
from xing.worker.context import TaskContext
from xing.worker.handlers import handler

if TYPE_CHECKING:
    # 只在注解里用到（模块已开 ``from __future__ import annotations``），
    # 放运行时导入没有收益：``context.builder`` 会拖进检索服务，而 writer
    # 已经在 worker 那条链上，多一个运行时依赖就多一处循环导入的机会。
    from xing.context.builder import WritingContext

log = structlog.get_logger(__name__)

AGENT_NAME = "writer"

#: 正文里的引文锚点。只用来统计，不做校验 —— 「编号是否越界」由
#: ``metadata.grounding`` 暴露给审核，不在写作阶段拦截（拦截会让整篇失败，
#: 而用户更想要一篇可读的稿子 + 一条明确的告警）。
_ANCHOR = re.compile(r"\[\d{1,2}\]")


#: 写整篇文章的 system prompt。内容与引入 ``prompts`` 包之前逐段相同，
#: 只是从「一段 391 行的长文」变成 ``prompts.blocks`` 里可挑选的块 ——
#: 简报与段落改写要用同一批约束，却不能带「六种文章结构」（那会让模型
#: 把一段写成一篇）。拼装顺序见 ``prompts.compose.article_system``。
SYSTEM_PROMPT = compose.article_system()


@handler("write_content")
async def write_content(task: TaskContext) -> dict[str, Any]:
    brief = str(task.input.get("brief") or "").strip()
    if not brief:
        raise NonRetryableError("write_content 需要 input.brief", code="MISSING_BRIEF")

    title = str(task.input.get("title") or _fallback_title(brief)).strip()
    # 默认写成「文章」而不是「口播稿」：这个 Agent 的 system prompt 就是
    # 公众号写作，产出也一直被当成文章读。之前的默认值 VIDEO_SCRIPT 会让
    # 篇幅档按口播稿算（700 字），文章因此普遍偏短。
    content_type = str(task.input.get("content_type") or ContentType.ARTICLE)
    if content_type not in VALID_CONTENT_TYPES:
        raise NonRetryableError(f"未知 content_type: {content_type}", code="BAD_CONTENT_TYPE")
    raw_lead = task.input.get("source_lead")
    source_lead = raw_lead if isinstance(raw_lead, dict) and raw_lead else None

    # 重跑幂等：这个任务已经产出过内容就直接复用，不再调模型、不再计费。
    reused = await _find_existing(task)
    if reused is not None:
        content_id, version_number = reused
        log.info(
            "agent.write_reused",
            task_id=str(task.id),
            content_id=str(content_id),
            version=version_number,
        )
        # 重跑复用既有稿件时也要补一次挂接：上一次可能死在「已落库、未回挂」
        # 之间，那条会话就会永远停在「正在写」。
        await _link_conversation(task, content_id)
        return {
            "content_id": str(content_id),
            "version_number": version_number,
            "reused": True,
        }

    actor_id = await _resolve_actor(task)
    await _assert_owned(task)
    research = await _read_research(task)
    evidence = await _load_evidence(task)
    brief_doc = _read_brief_doc(task)
    context = await _load_context(
        task,
        brief_doc=brief_doc,
        title=title,
        cited_event_ids=[item.event_id for item in evidence],
    )

    run_id = await runtime.start_run(
        runtime.RunSpec(
            workspace_id=task.workspace_id,
            agent_name=AGENT_NAME,
            goal=brief,
            task_id=task.id,
            attempt=task.attempt,
            parent_run_id=_uuid_or_none(task.input.get("parent_run_id")),
            max_cost=_max_cost(task),
        )
    )

    try:
        step_no = await runtime.begin_step(run_id)
        response = await runtime.call_model(
            run_id,
            purpose=LlmPurpose.GENERATE,
            step_no=step_no,
            system=SYSTEM_PROMPT,
            prompt=_build_prompt(
                title=title,
                content_type=content_type,
                brief=brief,
                source_lead=source_lead,
                research=research,
                evidence=evidence,
                brief_doc=brief_doc,
                context=context,
                max_chars=_max_chars(task),
            ),
            max_output_tokens=_max_output_tokens(task, content_type),
        )

        body = response.text.strip()
        if not body:
            raise NonRetryableError("模型返回空正文", code="EMPTY_COMPLETION")

        body, diversity_info = await _reduce_repetition(run_id=run_id, body=body, context=context)

        attribution = await _attribute_paragraphs(run_id=run_id, body=body, evidence=evidence)
        content_id, version_number, grounding = await _write_draft(
            task=task,
            actor_id=actor_id,
            title=title,
            content_type=content_type,
            body=body,
            run_id=run_id,
            research=research,
            evidence=evidence,
            brief_doc=brief_doc,
            context=context,
            unsupported_ratio=attribution,
            diversity_info=diversity_info,
        )
        await runtime.finish_run(
            run_id,
            output={"content_id": str(content_id), "version_number": version_number},
        )
        await _link_conversation(task, content_id)
        await _flag_grounding(
            task,
            content_id=content_id,
            version_number=version_number,
            grounding=grounding,
        )
    except BaseException as exc:
        # 预算耗尽 / 取消 / 任何异常：run 必须收尾，否则永远 RUNNING。
        await runtime.close_run_safely(run_id, exc)
        raise

    return {
        "content_id": str(content_id),
        "version_number": version_number,
        "run_id": str(run_id),
    }


def _fallback_title(brief: str) -> str:
    """没有显式标题时的兜底。

    取第一个句子而不是硬截 30 字：``brief[:30]`` 会把
    「面向CTO…，撰写60秒短视频脚本。结构采」这种半句话当标题写进内容库。
    真正的标题来自 Planner 的 ``content_title``；这里只服务手工建的任务。
    """
    head = brief.strip().split("。", 1)[0].split("\n", 1)[0]
    return (head or brief).strip()[:40]


def _build_prompt(
    *,
    title: str,
    content_type: str,
    brief: str,
    research: dict[str, Any] | None,
    evidence: list[EvidenceLine],
    brief_doc: BriefDoc | None = None,
    context: WritingContext | None = None,
    max_chars: int | None = None,
    source_lead: dict[str, Any] | None = None,
) -> str:
    """拼装写作提示词。

    前五个参数是原有契约，顺序与名字都不能动 —— ``tests/test_deepen.py`` 直接
    按关键字调它。``brief_doc`` / ``context`` 是**追加的、有默认值**的两个入口：

    - ``brief_doc`` 给定后，``brief`` 那段纯文本被结构化简报取代。为什么不是
      「两者都给」：结构化简报里的 ``outline`` 已经写明每节要解决什么疑问、
      引用哪几条证据，再叠一段散文要求，模型会把两套结构都写一遍。
    - ``context`` 给定后，作者档案、知识库切片、背景材料才进得来。在这之前
      ``context/builder.py`` 与 ``retrieval/service.py`` 建好了却没人调用，
      知识库里的内容一个字都进不了正文。

    两个新参数都为 ``None`` 时，返回值与改造前**逐字节相同**。
    """
    material = ""
    if research:
        summary = str(research.get("summary") or "").strip()
        keywords = "、".join(str(k) for k in research.get("keywords") or [])
        if summary:
            # 这里曾经写作「调研结论（可引用的事实）」—— 而 ``research.summary``
            # 是 ``researcher`` **不做检索**、让模型凭 brief 写出来的 3-6 句话。
            # 把它标成事实，等于给模型的先验发了一张「有来源」的证书：写作阶段
            # 会据此写出具体数字与结论，而整条链上没有任何一环能追溯它。
            # 现在只当背景，且明说不许编号、不许写具体事实。
            material = (
                "\n上游调研摘要（模型生成，仅用于理解背景；"
                "不得作为 [n] 引用，不得据此写具体数字、机构名、日期或研究结论）：\n"
                f"{summary}\n"
            )
            if keywords:
                material += f"关键词：{keywords}\n"

    if evidence:
        material += "\n" + render.numbered_evidence(evidence) + "\n"
        if brief_doc is not None:
            sectioned = render.sectioned_evidence(brief_doc.outline, evidence)
            if sectioned:
                material += "\n" + sectioned + "\n"

    # 背景材料只走 context 这条路，且必须排在编号证据**之后** —— 放在前面，
    # 模型会先读一堆没有编号的材料，再看到「只能引用这些编号」，容易混淆。
    if context is not None:
        backdrop = render.background(context.evidence)
        if backdrop:
            material += "\n" + backdrop + "\n"

    preface = ""
    if context is not None:
        profile = render.profile_block(context)
        if profile:
            preface = profile + "\n\n"

    lead_part = ""
    if source_lead:
        lead_parts = [
            "原始线索（这篇内容必须回应的外部事件；不要求逐句引用，但正文至少涉及事件主体、时间或具体事实之一，不能写成与它无关的泛论）：",
            f"标题：{source_lead.get('title') or ''}",
        ]
        if source_lead.get("summary"):
            lead_parts.append(f"摘要：{source_lead.get('summary')}")
        if source_lead.get("source_published_at"):
            lead_parts.append(f"发布时间：{source_lead.get('source_published_at')}")
        if source_lead.get("url"):
            lead_parts.append(f"原文：{source_lead.get('url')}")
        lead_part = "\n".join(lead_parts) + "\n\n"

    if brief_doc is not None:
        brief_part = render.brief_block(brief_text=brief, brief_doc=brief_doc) + "\n"
    else:
        brief_part = f"要求：\n{brief}\n"

    guide = guide_for(content_type, max_chars)
    return (
        f"标题：{title}\n"
        f"类型：{content_type}（{guide.label}）\n"
        f"篇幅：正文 {guide.target} 字左右，不得少于 {guide.floor} 字，"
        f"超过 {guide.ceiling} 字就该收尾。少于 {guide.floor} 字视为没写完。\n"
        f"{preface}"
        f"{lead_part}"
        f"{brief_part}"
        f"{material}\n"
        "请直接输出正文。"
    )


async def _load_evidence(task: TaskContext) -> list[EvidenceLine]:
    """取这道选题的可引用证据。实现与简报阶段共用一份（见 ``content.evidence``）。"""
    return await load_citable_evidence(
        workspace_id=task.workspace_id, topic_id=task.input.get("topic_id")
    )


async def _read_research(task: TaskContext) -> dict[str, Any] | None:
    """有上游调研就用上，没有也不失败 —— 写作不强制依赖调研（Phase 1 的单任务路径）。"""
    if not task.depends_on:
        return None
    found = await upstream.load(task)
    for item in found:
        if item.task_type == "research_topic":
            return item.output
    return None


def _read_brief_doc(task: TaskContext) -> BriefDoc | None:
    """从任务入参取「用户确认过的简报」。

    只有对话成稿链路才有：用户先把简报改到满意、点确认，服务端才把
    ``BriefDoc`` 整个塞进 ``input["brief_doc"]`` 建任务。解析失败一律当没有 ——
    简报坏了应该退回纯文本 ``brief`` 继续写，而不是让整条链路失败。
    """
    raw = task.input.get("brief_doc")
    if not isinstance(raw, dict) or not raw:
        return None
    try:
        return BriefDoc.model_validate(raw)
    except ValidationError as exc:
        # 只接校验失败。之前这里写的是 ``except Exception``，结果 ``BriefDoc``
        # 忘了运行时导入时，NameError 被吞成一条 warning，正文照写 ——
        # 表现是「简报改了但模型没按它写」，查起来极慢。
        log.warning(
            "agent.brief_doc_unreadable",
            task_id=str(task.id),
            keys=sorted(raw),
            errors=exc.errors()[:3],
        )
        return None


async def _load_context(
    task: TaskContext,
    *,
    brief_doc: BriefDoc | None,
    title: str,
    cited_event_ids: Sequence[UUID] = (),
) -> WritingContext | None:
    """取「我是谁 + 我手上有什么」。

    两个条件才去取，缺一不可：

    - **有简报，或任务显式写了 ``use_context``，或带着 ``topic_id``**。旧的手工
      建任务没有简报，拿它的 ``brief`` 去检索，命中率极低 —— 而检索错了比不检索
      更糟：模型会认真地把一篇无关材料写进正文，读者看不出来，事后也查不出来。
      ``topic_id`` 这一条是后来补的：选题链路的写任务只传 ``topic_id``，在这之前
      它连作者档案都进不了 prompt —— 于是「从选题台生产」和「在对话里生产」出来
      的是两种东西，后者带人格，前者没有。
    - ``query`` 必须是**定位性**的：用简报的工作标题+核心论点，而不是整段
      brief。整段里一半是「要有洞察力」这类元指令，会把向量检索带偏。

    任何异常都降级为 ``None``：检索挂了不该让正文生不出来。降级会写 warning，
    因为「悄悄少一段材料」和「本来就没有这段材料」在成稿里长得一样。

    ``cited_event_ids`` 是已经作为编号证据进 prompt 的那批事件（``[n]`` 指向的）。
    builder 用它把同一条事件从背景段排除 —— 同一条材料以「可引用的 [3]」和
    「背景材料」两种身份各出现一遍时，模型会以为有两份证据。
    """
    if brief_doc is None and not task.input.get("use_context") and not task.input.get("topic_id"):
        return None

    if brief_doc is not None:
        query = " ".join(p for p in (brief_doc.working_title, brief_doc.thesis) if p).strip()
    else:
        query = title.strip()

    try:
        async with WorkerSession() as session:
            return await context_builder.build(
                session,
                workspace_id=task.workspace_id,
                query=query,
                purpose="draft",
                content_type=str(task.input.get("content_type") or "GENERAL"),
                topic_id=_uuid_or_none(task.input.get("topic_id")),
                exclude_event_ids=cited_event_ids,
            )
    except Exception as exc:  # noqa: BLE001  —— 检索失败不该让写作失败
        log.warning(
            "agent.context_unavailable",
            task_id=str(task.id),
            error=str(exc)[:200],
        )
        return None


def _max_cost(task: TaskContext) -> Decimal:
    raw = task.input.get("max_cost")
    return Decimal(str(raw)) if raw is not None else Decimal("2.0")


def _max_output_tokens(task: TaskContext, content_type: str) -> int:
    """输出预算按内容类型给。

    ``input.max_output_tokens`` 仍然最优先 —— 显式要求不该被默认档覆盖；
    但它不再意味着「给多少就是多少字」：档位里的 ``ceiling`` 才是长度上限。
    """
    raw = task.input.get("max_output_tokens")
    if raw is not None:
        return int(raw)
    return guide_for(content_type, _max_chars(task)).max_tokens


def _max_chars(task: TaskContext) -> int | None:
    raw = task.input.get("max_chars")
    if raw is None:
        return None
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return None
    return value if value >= 200 else None


async def _find_existing(task: TaskContext) -> tuple[UUID, int] | None:
    """按 ``contents.source_task_id`` 找这个任务已经产出的内容。

    这条查询走的是一列带部分唯一索引的 uuid，而不是 JSONB 里的文本匹配 ——
    后者在任务量上去之后是全表顺序扫描，而重跑恰好是最需要快的路径。
    """
    async with WorkerSession() as session:
        row = (
            await session.execute(
                select(Content.id, Content.current_version_number)
                .where(
                    Content.workspace_id == task.workspace_id,
                    Content.source_task_id == task.id,
                    Content.deleted_at.is_(None),
                )
                .limit(1)
            )
        ).first()
    return (row[0], int(row[1])) if row is not None else None


async def _resolve_actor(task: TaskContext) -> UUID:
    """内容的 ``created_by``。Agent 不是人，必须挂到一个真实用户上。

    优先级：``input.actor_id``（触发这次生产的人）> workspace OWNER。
    两者都没有就直接失败 —— 用系统账号糊弄会让审批链失去责任人。
    """
    raw = task.input.get("actor_id")
    if raw:
        return UUID(str(raw))

    async with WorkerSession() as session:
        owner = await session.scalar(
            select(WorkspaceMember.user_id)
            .where(
                WorkspaceMember.workspace_id == task.workspace_id,
                WorkspaceMember.role == WorkspaceRole.OWNER,
            )
            .limit(1)
        )
    if owner is None:
        raise NonRetryableError("workspace 没有 OWNER，无法确定内容责任人", code="NO_ACTOR")
    return owner


async def _assert_owned(task: TaskContext) -> None:
    """topic / decision 必须属于当前 workspace。

    数据库只保证「这个 id 存在」，不保证「属于同一租户」；而 worker 是
    BYPASSRLS，策略也挡不住。跨租户引用会静默泄漏内容之间的关联关系。
    """
    topic_id = task.input.get("topic_id")
    decision_id = task.input.get("decision_id")

    async with WorkerSession() as session:
        if topic_id is not None:
            ok = await session.scalar(
                select(Topic.id).where(
                    Topic.id == UUID(str(topic_id)),
                    Topic.workspace_id == task.workspace_id,
                )
            )
            if ok is None:
                raise NonRetryableError(
                    f"topic 不属于该 workspace: {topic_id}", code="CROSS_TENANT_REFERENCE"
                )
        if decision_id is not None:
            ok = await session.scalar(
                select(Decision.id).where(
                    Decision.id == UUID(str(decision_id)),
                    Decision.workspace_id == task.workspace_id,
                )
            )
            if ok is None:
                raise NonRetryableError(
                    f"decision 不属于该 workspace: {decision_id}",
                    code="CROSS_TENANT_REFERENCE",
                )


async def _write_draft(
    *,
    task: TaskContext,
    actor_id: UUID,
    title: str,
    content_type: str,
    body: str,
    run_id: UUID,
    research: dict[str, Any] | None,
    evidence: list[EvidenceLine],
    brief_doc: BriefDoc | None = None,
    context: WritingContext | None = None,
    unsupported_ratio: float | None = None,
    diversity_info: dict[str, Any] | None = None,
) -> tuple[UUID, int, dict[str, Any]]:
    """内容与 v1 在同一个事务里落库，不留「有内容没正文」的中间态。"""
    guide = guide_for(content_type, _max_chars(task))
    chars = _body_chars(body)
    grounding = _grounding(
        body=body, evidence=evidence, chars=chars, unsupported_ratio=unsupported_ratio
    )

    async with WorkerSession() as session:
        content = Content(
            workspace_id=task.workspace_id,
            topic_id=_uuid_or_none(task.input.get("topic_id")),
            decision_id=_uuid_or_none(task.input.get("decision_id")),
            source_task_id=task.id,
            title=title,
            content_type=content_type,
            status=ContentStatus.DRAFT,
            current_version_number=1,
            lock_version=0,
            created_by=actor_id,
        )
        session.add(content)
        await session.flush()

        session.add(
            ContentVersion(
                workspace_id=task.workspace_id,
                content_id=content.id,
                version_number=1,
                title=title,
                body=body,
                extra_metadata={
                    "task_id": str(task.id),
                    "run_id": str(run_id),
                    "agent": AGENT_NAME,
                    "generated_at": datetime.now(UTC).isoformat(),
                    # 证据指针：审核要能回答「这段结论来自哪条外部信息」。
                    "event_id": (research or {}).get("event_id"),
                    # 深入链路下写作看到的不是一条摘要，而是一组带编号的证据。
                    # 全部记下来：只记第一条会让「正文引了 [3]」无法回溯。
                    "evidence_event_ids": [str(item.event_id) for item in evidence],
                    "parent_run_id": task.input.get("parent_run_id"),
                    # 篇幅：审核要据此判「是不是没写够」，界面要能显示，
                    # 事后也要能回答「这篇为什么这么短」。
                    "char_count": chars,
                    "length_floor": guide.floor,
                    "length_target": guide.target,
                    "length_ceiling": guide.ceiling,
                    "max_chars": _max_chars(task),
                    "short": chars < guide.floor,
                    # 这一版是照着哪份简报写的。存整份而不是指针：brief 是可以
                    # 被继续改的，改过之后再回头看「当时照的是哪一版」就找不到了。
                    "brief_doc": brief_doc.model_dump(mode="json") if brief_doc else None,
                    # 语义保真度：审核要能一眼看到「这篇有多少句能回溯」。
                    # 不拦截、只记录 —— 拦截会让用户拿不到稿子，而告警已经足够。
                    "grounding": grounding,
                    # 用了哪些知识库切片。只记 chunk_id + 分数，正文不冗余存一遍。
                    "context": _context_provenance(context),
                    "diversity": diversity_info,
                    # 段落快照：界面上「每段的铅笔」和漂移检测都靠它。
                    # 首版就要有 —— 否则用户第一次看到文章时改不了任何一段，
                    # 得先「无意义地存一版」才能拿到坐标。
                    "segments": _segment_snapshot(body),
                },
                change_summary=f"{AGENT_NAME} 生成",
                created_by=actor_id,
            )
        )
        content_id = content.id

        # CITED 一档：正文里真的出现了原文的那些素材。放在保存事务里 ——
        # 「稿子存下来了」和「这条素材被引用了」必须是同一件事，否则会出现
        # 稿子被回滚（重试、校验失败）而引用数已经加过的账。
        if context is not None and context.knowledge:
            cited = await usage.cited_item_ids(
                session,
                item_ids=[hit.item_id for hit in context.knowledge],
                body=body,
                snippets=[(hit.item_id, hit.content) for hit in context.knowledge],
            )
            if cited:
                await usage.record(
                    session,
                    workspace_id=task.workspace_id,
                    item_ids=cited,
                    stage="CITED",
                )
        await session.commit()

    log.info(
        "agent.draft_written",
        task_id=str(task.id),
        content_id=str(content_id),
        chars=chars,
        floor=guide.floor,
        short=chars < guide.floor,
    )
    return content_id, 1, grounding


async def _link_conversation(task: TaskContext, content_id: UUID) -> None:
    """把「对话写出来的稿子」挂回会话。

    没有这一步，会话永远不知道自己已经产出成稿：左栏停在「正在写」，
    下一次想改只能从内容库重新开一个会话，之前的目标、简报、讨论全丢。
    这就是「对话写完不回挂」那个断点，它必须由写稿的人在落库后补上，
    因为只有这里同时知道 conversation_id 和新稿件的 id。

    只在指向不同时写：重跑会多次调用，不做判断就是每次一条无意义的 UPDATE。
    """
    conversation_id = _uuid_or_none(task.input.get("conversation_id"))
    if conversation_id is None:
        return
    async with WorkerSession() as session:
        conversation = (
            await session.execute(
                select(Conversation).where(
                    Conversation.id == conversation_id,
                    Conversation.workspace_id == task.workspace_id,
                )
            )
        ).scalar_one_or_none()
        if conversation is None:
            return
        changed = False
        if conversation.content_id != content_id:
            conversation.content_id = content_id
            changed = True
        # 创意 → 简报 → 初稿的最后一环：简报行必须记得自己长成了哪篇稿。
        # 只挂在会话上不够，用户从创意详情点「看产出」时会查不到。
        brief = await session.scalar(
            select(CreativeBrief).where(
                CreativeBrief.conversation_id == conversation_id,
                CreativeBrief.workspace_id == task.workspace_id,
            )
        )
        if brief is not None and brief.content_id != content_id:
            brief.content_id = content_id
            changed = True
        if changed:
            await session.commit()
    log.info(
        "agent.conversation_linked",
        conversation_id=str(conversation_id),
        content_id=str(content_id),
    )


async def _reduce_repetition(
    *, run_id: UUID, body: str, context: WritingContext | None
) -> tuple[str, dict[str, Any]]:
    """开头/结尾字面过像时局部重写；整篇结构过像时再重排一次。

    先做便宜的段落级修正；修完重新计算结构签名，仍像同模子才做整篇修复。
    所有修复都保留原事实与引用，失败或结果更差时保留原稿。
    """
    if context is None or not context.recent_works:
        return body, {}

    opening = diversity.first_paragraph(body)
    closing = diversity.last_paragraph(body)
    open_score, open_match = diversity.most_similar(
        opening, [(work.title, work.opening) for work in context.recent_works]
    )
    close_score, close_match = diversity.most_similar(
        closing, [(work.title, work.closing) for work in context.recent_works]
    )
    shape_score, shape_match = diversity.shape_similarity(body, context.recent_works)
    info: dict[str, Any] = {
        "opening_score": open_score,
        "closing_score": close_score,
        "structure_score": shape_score,
        "structure_match": shape_match,
        "rewritten": False,
        "structure_rewritten": False,
    }
    edge_written = False
    if max(open_score, close_score) >= diversity.SIMILARITY_THRESHOLD:
        if open_score >= close_score:
            part = "opening"
            target = opening
            match_title = open_match
            score = open_score
            instruction = (
                "这个开头与最近一篇文章太像。保留原意和事实，换一个进入方式；"
                "不要复用其中的具体场景、物件、人物、动作、句式，也不要重复原开头。"
                "不要新增事实、数字或引语。只输出改写后的开头这一段，不要解释。"
            )
        else:
            part = "closing"
            target = closing
            match_title = close_match
            score = close_score
            instruction = (
                "这个结尾与最近一篇文章太像。保留原意和事实，换一个收束方式；"
                "不要复用其中的具体场景、物件、人物、动作、句式，也不要重复原结尾。"
                "不要新增事实、数字或引语。只输出改写后的结尾这一段，不要解释。"
            )

        system, prompt = compose.compose_segment(
            position=0,
            total=1,
            target_text=target,
            instruction=instruction,
            profile=context.style or context.profile_text,
        )
        try:
            step_no = await runtime.begin_step(run_id)
            rewritten = await runtime.call_model(
                run_id,
                purpose=LlmPurpose.REPAIR,
                step_no=step_no,
                system=system,
                prompt=prompt,
                max_output_tokens=600,
            )
            rewritten_parts = [
                item.strip()
                for item in re.split(r"\n\s*\n", rewritten.text.strip())
                if item.strip()
            ]
            if rewritten_parts:
                new_text = rewritten_parts[0] if part == "opening" else rewritten_parts[-1]
                if part == "opening":
                    body = diversity.replace_first_paragraph(body, new_text)
                else:
                    body = diversity.replace_last_paragraph(body, new_text)
                edge_written = True
                info.update(
                    {
                        "rewritten": True,
                        "part": part,
                        "score": score,
                        "matched_title": match_title,
                        "new_text": new_text[:200],
                    }
                )
                log.info(
                    "agent.repetition_rewritten",
                    run_id=str(run_id),
                    part=part,
                    score=score,
                    matched_title=match_title,
                )
        except Exception as exc:  # noqa: BLE001 —— 重写失败不该丢掉整篇稿子
            log.warning(
                "agent.repetition_rewrite_failed",
                run_id=str(run_id),
                part=part,
                error=str(exc)[:200],
            )
            info["rewrite_error"] = str(exc)[:200]

    if edge_written:
        shape_score, shape_match = diversity.shape_similarity(body, context.recent_works)
        info.update(structure_score=shape_score, structure_match=shape_match)

    if (
        len(body.strip()) >= 250
        and shape_score >= diversity.STRUCTURE_REWRITE_THRESHOLD
    ):
        body, structure_info = await _rewrite_structure(
            run_id=run_id,
            body=body,
            context=context,
            shape_score=shape_score,
            match_title=shape_match,
        )
        info.update(structure_info)
    return body, info


async def _rewrite_structure(
    *,
    run_id: UUID,
    body: str,
    context: WritingContext,
    shape_score: float,
    match_title: str,
) -> tuple[str, dict[str, Any]]:
    """整篇结构像最近文章时重排；候选更短或结构仍像就保留原稿。"""
    instruction = (
        f"这篇正文与最近文章《{match_title}》的结构太像（小标题 / 段落节律 / 首尾功能）。"
        "保留核心判断、既有事实和全部 [n] 引用，重排整篇：换一个进入方式，"
        "至少改变两类结构维度（小标题、段落功能、叙事视角或时间线）；"
        "不要复用那篇文章的具体场景、物件、人物、动作、句式，也不要新增事实或引语。"
        "只输出改写后的完整正文 Markdown，不要标题，不要解释。"
    )
    system, prompt = compose.compose_revise(
        body=body,
        instruction=instruction,
        profile=context.style or context.profile_text,
    )
    info: dict[str, Any] = {
        "structure_rewritten": False,
        "structure_before": shape_score,
        "structure_matched_title": match_title,
    }
    try:
        step_no = await runtime.begin_step(run_id)
        rewritten = await runtime.call_model(
            run_id,
            purpose=LlmPurpose.REPAIR,
            step_no=step_no,
            system=system,
            prompt=prompt,
            max_output_tokens=min(6000, max(1200, int(len(body) * 1.7))),
        )
        candidate = rewritten.text.strip()
        if len(candidate) < max(200, int(len(body.strip()) * 0.55)):
            info["structure_rewrite_error"] = "rewritten body too short"
            return body, info
        new_score, new_match = diversity.shape_similarity(candidate, context.recent_works)
        info["structure_after"] = new_score
        if new_score >= shape_score:
            info["structure_rewrite_error"] = "structure did not improve"
            return body, info
        info.update(
            {
                "rewritten": True,
                "part": "structure",
                "structure_rewritten": True,
                "structure_match": new_match,
            }
        )
        log.info(
            "agent.structure_rewritten",
            run_id=str(run_id),
            before=shape_score,
            after=new_score,
            matched_title=match_title,
        )
        return candidate, info
    except Exception as exc:  # noqa: BLE001 —— 修复失败保留原稿
        log.warning(
            "agent.structure_rewrite_failed",
            run_id=str(run_id),
            error=str(exc)[:200],
        )
        info["structure_rewrite_error"] = str(exc)[:200]
        return body, info


async def _attribute_paragraphs(
    *, run_id: UUID, body: str, evidence: list[EvidenceLine]
) -> float | None:
    """段落归因：有多大比例的段落找不到任何证据支持。

    只是**闸门指标**，不是裁判：embedding 只能回答「这段像不像在说这件事」。
    默认关闭（settings.grounding_attribution），原因见 TDD §9.7：阈值还没在
    真实稿子上校准，开着它会让每篇稿子多一次 embedding 调用。
    """
    if not settings.grounding_attribution or not evidence:
        return None
    paragraphs = [part.strip() for part in re.split(r"\n\s*\n", body) if len(part.strip()) >= 40]
    if not paragraphs:
        return None
    try:
        vectors = await runtime.embed_texts(
            run_id, texts=[*paragraphs, *(item.body for item in evidence)]
        )
    except Exception as exc:  # noqa: BLE001 —— 归因失败不该让稿子生不出来
        log.warning("agent.attribution_failed", error=str(exc)[:200])
        return None

    para_vectors = vectors[: len(paragraphs)]
    evidence_vectors = vectors[len(paragraphs) :]

    def _cosine(left: list[float], right: list[float]) -> float:
        dot = sum(a * b for a, b in zip(left, right, strict=False))
        norm = (sum(a * a for a in left) ** 0.5) * (sum(b * b for b in right) ** 0.5)
        return dot / norm if norm else 0.0

    unsupported = 0
    for vector in para_vectors:
        best = max((_cosine(vector, item) for item in evidence_vectors), default=0.0)
        if best < 0.55:
            unsupported += 1
    return round(unsupported / len(para_vectors), 3)


async def _flag_grounding(
    task: TaskContext,
    *,
    content_id: UUID,
    version_number: int,
    grounding: dict[str, Any],
) -> None:
    """零锚点成稿必须在活动流里可见。

    写作阶段不拦截（用户要的是稿子 + 一条明确告警），但「没有一处可回溯」
    这件事不能只躺在 ``content_versions.metadata`` 里 —— 那是给审核看的，
    用户不会主动点开。失败不阻断写作：告警是附带的，稿子才是结果。
    """
    if not grounding.get("degraded"):
        return
    try:
        async with WorkerSession() as session:
            await activity_service.record(
                session,
                workspace_id=task.workspace_id,
                actor_id=None,
                source="WRITE",
                event_type="content.grounding_degraded",
                importance=4,
                entity_type="content",
                entity_id=content_id,
                task_id=task.id,
                payload={
                    "version_number": version_number,
                    "evidence_count": grounding.get("evidence_count"),
                    "evidence_chars": grounding.get("evidence_chars"),
                    "anchors": grounding.get("anchors"),
                    "bandwidth": grounding.get("bandwidth"),
                },
                dedupe_key=f"content:{content_id}:grounding:v{version_number}",
                commit=True,
            )
    except Exception as exc:  # noqa: BLE001 —— 告警失败不能把稿子判失败
        log.warning(
            "agent.grounding_flag_failed",
            task_id=str(task.id),
            content_id=str(content_id),
            error=str(exc)[:200],
        )


def _segment_snapshot(body: str) -> list[dict[str, Any]]:
    """把正文切成段并存下 hash。与改写阶段共用同一套切分实现。"""
    return [
        {"index": s.index, "kind": s.kind, "hash": s.hash, "text": s.text}
        for s in segment_tools.split(body)
    ]


def _context_provenance(context: WritingContext | None) -> dict[str, Any] | None:
    """把「这次用了多少材料」压成可存库的小字典。

    不存正文：切片内容已经在 ``knowledge_chunks`` 里，版本行里再抄一份，
    材料一改两处就不一致。存 ``chunk_id`` + 分数，够回答「这句话凭什么写」。
    """
    if context is None:
        return None
    return {
        "used_tokens": context.used_tokens,
        "budget": context.budget,
        "dropped": context.dropped,
        "profile": bool(context.profile_text),
        "pillars": [p.name for p in context.pillars],
        "knowledge": [
            {"chunk_id": str(hit.chunk_id), "score": round(float(hit.score), 4)}
            for hit in context.knowledge
        ],
        "background": len(context.evidence),
    }


def _body_chars(body: str) -> int:
    """正文字数：去掉所有空白后计字符。

    与 prompt 里说的「字」对齐 —— 模型写的是「1800 字」，不是「1800 字符含换行」。
    标点计入：中文标点占版面，扣掉反而与读者感受脱节。
    """
    return len("".join(body.split()))


def _grounding(
    *,
    body: str,
    evidence: list[EvidenceLine],
    chars: int,
    unsupported_ratio: float | None = None,
) -> dict[str, Any]:
    """这一版正文有多少可回溯材料 —— 由 ``editorial.gates`` 统一判定。

    四个数放在一起才有意义：

    - ``evidence_count``：写作时手上有几条证据。为 0 时正文再通顺也是凭先验写的。
    - ``bandwidth``：证据字数 / 正文字数。实测中位 8.5%，意味着九成内容无出处。
    - ``anchors`` / ``anchor_per_kchar``：``[n]`` 的个数与密度。
    - ``citation_range_ok``：``[n]`` 是否越界（引用了不存在的编号）。

    ``degraded`` 是给界面用的单一布尔：没有证据，或证据不少但一个锚点都没有。
    """
    report = check_grounding(
        body=body,
        evidence_count=len(evidence),
        evidence_chars=sum(len(item.body) for item in evidence),
        valid_indices={item.index for item in evidence},
        unsupported_ratio=unsupported_ratio,
        chars=chars,
    )
    return report.as_dict()


def _uuid_or_none(value: Any) -> UUID | None:
    return UUID(str(value)) if value else None


__all__ = ["AGENT_NAME", "write_content"]
