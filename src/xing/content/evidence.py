"""可引用证据：证据编号从哪来（成稿正文不写编号引用，见 ``strip_citation_markers``）。

``EvidenceLine`` 与加载逻辑原本在 ``agents/writer.py`` 里。搬出来是因为
**简报阶段也要用同一套编号**：``BriefSection.evidence_refs`` 写的是 ``[3]``，
如果简报看到的编号和正文用的不是同一批材料，用户在大纲里指定的「第 3 条证据」
到正文就指向另一条 —— 而两边都不会报错。

这条不变量（简报的编号 = 正文的编号 = 能回溯的 ``topic_events``）只能靠
「同一份实现」保证，不能靠两处代码写得像。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select

from xing.db.worker import WorkerSession, bind_worker_tenant
from xing.models.event import ExternalEvent
from xing.models.topic import TopicEvent

#: 证据条数上限。取多了模型会把每条都塞一句，正文变成材料汇编。
EVIDENCE_LIMIT = 8

#: 正文里的引用标记。成稿不显示编号引用，生成后统一清掉。
_CITATION_MARKER = re.compile(r"[ \t]*\[\d{1,2}\]")


def strip_citation_markers(text: str) -> str:
    """去掉正文里的 ``[n]`` 引用标记；成稿不保留编号引用。"""
    return _CITATION_MARKER.sub("", text)


__all__ = [
    "EVIDENCE_LIMIT",
    "EvidenceLine",
    "load_citable_evidence",
    "strip_citation_markers",
]


@dataclass(frozen=True, slots=True)
class EvidenceLine:
    """一条可写进正文的证据。编号就是正文里该标的 ``[n]``。"""

    index: int
    event_id: UUID
    role: str
    title: str
    body: str
    source: str


async def load_citable_evidence(
    *, workspace_id: UUID, topic_id: str | UUID | None, limit: int = EVIDENCE_LIMIT
) -> list[EvidenceLine]:
    """取这道选题的证据（深入阶段写入 ``topic_events``）。

    只取带原文的那些：没有 ``quote`` 的关系行是规则版 recommend 建的，
    它只能说明「这题和这条事件有关」，不足以支撑正文里的任何一句具体表述。

    没有 ``topic_id`` 就返回空 —— 手工建的任务没有选题，不该去猜「最近的材料」
    来代替（那会把一条三天前入库的无关事件编上 ``[1]``）。
    """
    if not topic_id:
        return []

    with bind_worker_tenant(workspace_id=workspace_id):
        async with WorkerSession() as session:
            rows = (
                await session.execute(
                    select(
                        TopicEvent.event_id,
                        TopicEvent.role,
                        TopicEvent.quote,
                        ExternalEvent.title,
                        ExternalEvent.summary,
                        ExternalEvent.url,
                        ExternalEvent.raw_payload,
                    )
                    .join(ExternalEvent, ExternalEvent.id == TopicEvent.event_id)
                    .where(
                        TopicEvent.topic_id == UUID(str(topic_id)),
                        ExternalEvent.workspace_id == workspace_id,
                    )
                    .order_by(TopicEvent.weight.desc(), TopicEvent.created_at, TopicEvent.event_id)
                    .limit(limit)
                )
            ).all()

    lines: list[EvidenceLine] = []
    for event_id, role, quote, event_title, summary, url, raw in rows:
        body = str(quote or summary or "").strip()
        if not body:
            continue
        label = str((raw or {}).get("source_label") or "").strip()
        source = url or label or "来源未注明"
        lines.append(
            EvidenceLine(
                index=len(lines) + 1,
                event_id=event_id,
                role=str(role),
                title=str(event_title),
                body=body,
                source=source,
            )
        )
    return lines
