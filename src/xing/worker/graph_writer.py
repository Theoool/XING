"""writer 图的 worker handler 与落库适配器（D3）。

图（``graphs/writer.py``）只画流程；这一层负责「叶子」：

- ``prepare``：读 brief/证据/上下文 → 拼出给模型看的 prompt（复用旧 writer 的
  ``_read_research`` / ``_load_evidence`` / ``_read_brief_doc`` / ``_load_context`` /
  ``_build_prompt``，一字不改，保证 prompt 与旧路径逐字相同）；
- ``persist``：段落归因（embedding）→ ``_write_draft`` → 回挂会话 → 打 grounding 标记。

这些 helper 在 ``worker/graph_writer_support.py``（原 ``agents/writer.py`` 的 helper
部分，G1 收口时搬来）；本文件的 ``WriterGraphService`` 继续复用它们。
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from xing.core.config import settings
from xing.core.errors import NonRetryableError
from xing.graphs.runtime import invoke_graph
from xing.graphs.writer import AGENT_NAME, WRITER_GRAPH
from xing.models.content import ContentType
from xing.worker import graph_writer_support as legacy
from xing.worker.context import TaskContext
from xing.worker.handlers import graph_handler


class WriterGraphService:
    """:class:`xing.graphs.writer.WriterService` 的实现（复用 graph_writer_support 的 helper）。"""

    def __init__(self, task: TaskContext) -> None:
        self._task = task
        #: prepare 时读出来的非序列化材料（evidence / context 对象），persist 直接用。
        self._material: dict[str, Any] | None = None

    async def _load_material(self, payload: dict[str, Any]) -> dict[str, Any]:
        task = self._task
        brief = str(payload.get("brief") or "").strip()
        if not brief:
            raise NonRetryableError("write_content 需要 input.brief", code="MISSING_BRIEF")
        title = str(payload.get("title") or legacy._fallback_title(brief)).strip()
        content_type = str(payload.get("content_type") or ContentType.ARTICLE)
        if content_type not in legacy.VALID_CONTENT_TYPES:
            raise NonRetryableError(f"未知 content_type: {content_type}", code="BAD_CONTENT_TYPE")
        actor_id = await legacy._resolve_actor(task)
        await legacy._assert_owned(task)
        research = await legacy._read_research(task)
        evidence = await legacy._load_evidence(task)
        brief_doc = legacy._read_brief_doc(task)
        context = await legacy._load_context(
            task,
            brief_doc=brief_doc,
            title=title,
            cited_event_ids=[item.event_id for item in evidence],
        )
        raw_lead = payload.get("source_lead")
        source_lead = raw_lead if isinstance(raw_lead, dict) and raw_lead else None
        narrative = await legacy._load_narrative(task)
        prompt = legacy._build_prompt(
            title=title,
            content_type=content_type,
            brief=brief,
            source_lead=source_lead,
            research=research,
            evidence=evidence,
            brief_doc=brief_doc,
            context=context,
            max_chars=legacy._max_chars(task),
            narrative=narrative,
        )
        return {
            "brief": brief,
            "title": title,
            "content_type": content_type,
            "actor_id": actor_id,
            "research": research,
            "evidence": evidence,
            "brief_doc": brief_doc,
            "context": context,
            "prompt": prompt,
        }

    async def prepare(self, payload: Any) -> dict[str, Any]:
        task = self._task
        data = dict(payload or {})
        brief = str(data.get("brief") or "").strip()
        title = str(data.get("title") or legacy._fallback_title(brief)).strip()
        content_type = str(data.get("content_type") or ContentType.ARTICLE)

        reused = await legacy._find_existing(task)
        if reused is not None:
            return {
                "reused": True,
                "content_id": str(reused[0]),
                "version_number": reused[1],
                "title": title,
                "content_type": content_type,
            }

        material = await self._load_material(data)
        self._material = material
        context = material["context"]
        recent: list[dict[str, Any]] = []
        if context is not None:
            recent = [
                {
                    "title": work.title,
                    "opening": work.opening,
                    "middle": work.middle,
                    "closing": work.closing,
                    "shape": work.shape,
                }
                for work in context.recent_works
            ]
        guide = legacy.guide_for(material["content_type"], legacy._max_chars(task))
        return {
            "reused": False,
            "title": material["title"],
            "content_type": material["content_type"],
            "actor_id": str(material["actor_id"]),
            "prompt": material["prompt"],
            "max_output_tokens": legacy._max_output_tokens(task, material["content_type"]),
            "length_floor": guide.floor,
            "length_ceiling": guide.ceiling,
            # 改写节点继承「你是谁」+「表达习惯 + 硬约束」；招商式档案不再进正文链路。
            "profile": "\n\n".join(
                part
                for part in (
                    (context.persona_text, context.style) if context is not None else ()
                )
                if part
            ),
            "recent_works": recent,
        }

    async def persist(self, state: Any, *, run_id: str = "") -> dict[str, Any]:
        task = self._task
        data = dict(state or {})
        if data.get("reused"):
            content_id = UUID(str(data["content_id"]))
            await legacy._link_conversation(task, content_id)
            return {
                "content_id": str(content_id),
                "version_number": int(data.get("version_number") or 1),
                "reused": True,
                "run_id": run_id,
            }

        material = self._material or await self._load_material(dict(data.get("input") or {}))
        body = str(data.get("draft") or "").strip()
        if not body:
            raise NonRetryableError("模型返回空正文", code="EMPTY_COMPLETION")
        run_uuid = UUID(run_id) if run_id else task.id
        unsupported = (
            await legacy._attribute_paragraphs(
                run_id=run_uuid, body=body, evidence=material["evidence"]
            )
            if settings.grounding_attribution
            else None
        )
        review = dict(data.get("review") or {})
        format_check = {
            "passed": str(review.get("needs") or "done") != "form",
            "needs": review.get("needs"),
            "part": review.get("part"),
            "metrics": review.get("metrics"),
        }
        content_id, version_number, grounding = await legacy._write_draft(
            task=task,
            actor_id=material["actor_id"],
            title=material["title"],
            content_type=material["content_type"],
            body=body,
            run_id=run_uuid,
            research=material["research"],
            evidence=material["evidence"],
            brief_doc=material["brief_doc"],
            context=material["context"],
            unsupported_ratio=unsupported,
            diversity_info={"rewrites": list(data.get("history") or [])},
            format_check=format_check,
        )
        await legacy._link_conversation(task, content_id)
        await legacy._flag_grounding(
            task, content_id=content_id, version_number=version_number, grounding=grounding
        )
        return {
            "content_id": str(content_id),
            "version_number": version_number,
            "reused": False,
            "run_id": run_id,
        }


@graph_handler("write_content")
async def write_content(task: TaskContext) -> dict[str, Any]:
    """``write_content`` 的图路径（旧 ``agents/writer.py`` 已删，这里是唯一实现）。"""
    # 重跑幂等：这道任务已经产出过内容就直接复用，不再开 run / 调模型（与旧 handler 一致）。
    reused = await legacy._find_existing(task)
    if reused is not None:
        content_id, version_number = reused
        await legacy._link_conversation(task, content_id)
        return {
            "content_id": str(content_id),
            "version_number": version_number,
            "reused": True,
        }
    out = await invoke_graph(
        WRITER_GRAPH,
        task,
        agent_name=AGENT_NAME,
        input={"input": dict(task.input)},
        goal=str(task.input.get("brief") or "写稿")[:2000],
        max_steps=6,
        max_cost=legacy._max_cost(task),
        service=WriterGraphService(task),
    )
    result = out.get("result") or {}
    return {
        "content_id": str(result.get("content_id") or out.get("content_id") or ""),
        "version_number": int(result.get("version_number") or out.get("version_number") or 0),
        "run_id": str(out.get("run_id") or ""),
        "reused": bool(result.get("reused") or out.get("reused")),
        "rewrites": len(out.get("history") or []),
    }


__all__ = ["WriterGraphService", "write_content"]
