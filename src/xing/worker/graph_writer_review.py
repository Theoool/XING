"""写稿域的回溯 / 告警 helper（从 graph_writer_support 拆出，控制单文件体量）。

这些函数只读正文与上下文，不碰写作主流程，独立成模块便于测试与复用。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from uuid import UUID

import structlog

from xing.content import segments as segment_tools
from xing.content.evidence import EvidenceLine
from xing.db.worker import WorkerSession, bind_worker_tenant
from xing.editorial.gates import check_grounding
from xing.services import activity_service

if TYPE_CHECKING:
    from xing.context.builder import WritingContext
    from xing.worker.context import TaskContext

log = structlog.get_logger(__name__)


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
        with bind_worker_tenant(workspace_id=task.workspace_id, user_id=task.created_by):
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

