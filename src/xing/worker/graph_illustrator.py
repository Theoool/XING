"""illustrator 槽位图的 worker handler 与素材适配器（D4）。

图（``graphs/illustrator.py``）管流程与路由；这里把旧的 ``_illustrate_slot``
拆成对应的步骤（检索 / 视觉 / 决策 / 取素材 / 挂图 / 收尾），叶子逻辑复用
``agents/illustrator.py`` 的 helper —— 一步一行地照搬，行为与旧路径一致。

重对象（slot / content / version / 检查过的候选 / 决策对象）留在 service 实例上，
图 state 里只走可序列化的摘要键（action / score / asset_id 等）：
配图槽位图不带 checkpointer，不存在「恢复时实例不在」的问题。
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from xing.agents import illustrator as legacy
from xing.agents.illustration_schemas import SlotDecision
from xing.core.config import settings
from xing.core.errors import NonRetryableError
from xing.db.worker import WorkerSession
from xing.graphs.illustrator import AGENT_NAME, ILLUSTRATOR_GRAPH
from xing.graphs.runtime import invoke_graph
from xing.media.base import MediaError
from xing.media.vision import VisionResult
from xing.models.media import IllustrationSlot, MediaAsset
from xing.services import illustration_service
from xing.worker.context import TaskContext
from xing.worker.handlers import graph_handler


class IllustratorGraphService:
    """:class:`xing.graphs.illustrator.IllustratorService` 的实现（迁移期复用旧 helper）。"""

    def __init__(self, task: TaskContext) -> None:
        self._task = task
        self._slot: Any = None
        self._content: Any = None
        self._version: Any = None
        self._library: list[Any] = []
        self._web: list[Any] = []
        self._inspected_library: list[Any] = [()]
        self._inspected_web: list[Any] = []
        self._decision: SlotDecision | None = None
        self._asset: MediaAsset | None = None
        self._vision: VisionResult | None = None
        self._source_type = "LIBRARY"
        self._score = 0.0
        self._reason = "Agent 选择"
        self._auto_attach = True

    # ------------------------------------------------------------ 步骤
    async def open(self, payload: Any) -> dict[str, Any]:
        data = dict(payload or {})
        slot_id = legacy._uuid(data.get("slot_id"), "slot_id")
        self._auto_attach = bool(data.get("auto_attach", True))
        context = await legacy._load_slot_context(self._task.workspace_id, slot_id)
        self._slot, self._content, self._version = (
            context["slot"],
            context["content"],
            context["version"],
        )
        async with WorkerSession() as session:
            self._slot.status = "RUNNING"
            await session.commit()
        return {"slot_id": str(slot_id), "auto_attach": self._auto_attach}

    async def search(self) -> dict[str, Any]:
        self._library = await legacy._search_library(self._task.workspace_id, self._slot)
        self._web = await legacy._search_web(self._slot)
        return {"library_count": len(self._library), "web_count": len(self._web)}

    async def inspect(self) -> dict[str, Any]:
        self._inspected_library = await legacy._inspect_library(
            self._task.workspace_id, self._slot, self._library
        )
        self._inspected_web = await legacy._inspect_web(self._slot, self._web)
        return {
            "library": len(self._inspected_library),
            "web": len(self._inspected_web),
        }

    async def decide(self) -> dict[str, Any]:
        decision = await legacy._decide(
            self._task,
            self._content,
            self._slot,
            self._version,
            self._inspected_library,
            self._inspected_web,
        )
        decision = legacy._enforce_source_policy(
            decision, self._slot, self._inspected_library, self._inspected_web
        )
        if decision.action == "GENERATE" and legacy._is_data_slot(self._slot):
            decision = SlotDecision(
                action="SKIP", score=0, reason="数据图应走确定性模板，不生成照片"
            )
        if decision.action == "GENERATE" and await legacy._ai_budget_exhausted(
            self._task.workspace_id, self._slot.content_id
        ):
            decision = legacy._best_existing_fallback(
                self._slot, self._inspected_library, self._inspected_web
            )
        self._decision = decision
        self._score = float(decision.score)
        self._reason = decision.reason or "Agent 选择"
        return {
            "action": decision.action,
            "score": self._score,
            "reason": self._reason,
            "asset_id": str(decision.asset_id) if decision.asset_id else None,
            "web_index": decision.web_index,
        }

    async def _fallback(self, decision: SlotDecision) -> None:
        """生图失败：退回既有素材（与旧代码同一套 fallback 分支）。"""
        self._decision = decision
        self._reason = decision.reason or self._reason
        if decision.action == "USE_WEB":
            picked = legacy._pick_inspected_web(self._inspected_web, decision.web_index)
            if picked is not None:
                asset, source, reason, vision = await legacy._save_web_result(
                    self._task, picked, decision.reason
                )
                self._asset, self._source_type, self._reason, self._vision = (
                    asset,
                    source,
                    reason,
                    vision,
                )
        elif decision.action == "USE_LIBRARY":
            picked_lib = legacy._pick_inspected_library(self._inspected_library, decision.asset_id)
            if picked_lib is not None:
                self._asset = picked_lib.hit.asset
                self._vision = picked_lib.vision
                self._source_type = "LIBRARY"
                self._reason = decision.reason

    async def materialize(self, decision: dict[str, Any]) -> dict[str, Any]:
        """按决策取素材：库 / 网 / 生成（失败回退）。"""
        current = self._decision
        if current is None:
            return {"asset_id": None, "action": "SKIP"}
        action = str(decision.get("action") or current.action)
        if action == "USE_LIBRARY":
            picked = legacy._pick_inspected_library(self._inspected_library, current.asset_id)
            if picked is None:
                self._decision = SlotDecision(action="SKIP", score=0, reason="LLM 指定的素材不存在")
            else:
                self._asset, self._vision = picked.hit.asset, picked.vision
                self._source_type = "LIBRARY"
        elif action == "USE_WEB":
            picked_web = legacy._pick_inspected_web(self._inspected_web, current.web_index)
            if picked_web is None:
                self._decision = SlotDecision(
                    action="SKIP", score=0, reason="LLM 指定的网络结果不存在"
                )
            else:
                asset, source, reason, vision = await legacy._save_web_result(
                    self._task, picked_web, self._reason
                )
                self._asset, self._source_type, self._reason, self._vision = (
                    asset,
                    source,
                    reason,
                    vision,
                )
        elif action == "GENERATE":
            if settings.llm_provider == "stub":
                self._decision = SlotDecision(
                    action="SKIP", score=0, reason="测试环境不调用 AI 生图"
                )
            elif self._slot.source_preference in {"NO_AI", "LIBRARY_ONLY", "WEB_ONLY"}:
                self._decision = SlotDecision(
                    action="SKIP", score=0, reason="当前槽位不允许 AI 生图"
                )
            else:
                try:
                    asset, source, vision = await legacy._generate(
                        self._task, self._slot, current, self._reason
                    )
                    self._asset, self._source_type, self._vision = asset, source, vision
                except (MediaError, NonRetryableError) as exc:
                    legacy.log.warning(
                        "illustrator.generate_failed_fallback",
                        slot_id=str(self._slot.id),
                        error=str(exc)[:300],
                    )
                    await self._fallback(
                        legacy._best_existing_fallback(
                            self._slot, self._inspected_library, self._inspected_web
                        )
                    )
        decision_out = self._decision
        if self._asset is None:
            return {"asset_id": None, "action": decision_out.action if decision_out else "SKIP"}
        return {
            "asset_id": str(self._asset.id),
            "action": decision_out.action if decision_out else action,
            "source_type": self._source_type,
            "score": self._score,
            "reason": self._reason,
        }

    def _vision_score(self) -> float | None:
        return self._vision.matches_brief if self._vision is not None else None

    def _effective_score(self) -> float:
        vision_score = self._vision_score()
        if vision_score is None:
            return self._score
        return max(round(0.6 * self._score + 0.4 * vision_score, 4), vision_score)

    async def attach(self, state: dict[str, Any]) -> dict[str, Any]:
        """挂候选（够分且合规才自动采用）+ 素材库的其他候选。"""
        decision = self._decision
        action = decision.action if decision is not None else "SKIP"
        effective = self._effective_score()
        vision_score = self._vision_score()
        reason = self._reason
        if decision is not None and decision.attribution_text:
            reason = f"{reason}；{decision.attribution_text}"
        if self._asset is None:
            return {
                "slot_id": str(self._slot.id),
                "action": action,
                "reason": self._reason,
                "media_asset_id": None,
            }
        allowed = legacy._license_allowed(self._asset) and legacy._vision_allows(self._vision)
        auto_select = (
            self._auto_attach
            and allowed
            and effective >= settings.illustration_auto_attach_score
            and self._asset.safety_status != "BLOCK"
        )
        async with WorkerSession() as session:
            fresh = await session.get(IllustrationSlot, self._slot.id)
            if fresh is None:
                raise NonRetryableError("槽位已被删除", code="SLOT_DELETED")
            candidate = await illustration_service.attach_candidate(
                session,
                workspace_id=self._task.workspace_id,
                slot_id=fresh.id,
                asset=self._asset,
                source_type=self._source_type,
                score=effective,
                reason=reason,
                rank=0,
                auto_select=auto_select,
                vision_score=vision_score,
                vision_reason=self._vision.reason if self._vision is not None else None,
                vision_checked=self._vision is not None,
            )
            if self._source_type == "LIBRARY":
                await self._attach_other_library(session, fresh.id, effective)
            await session.commit()
        return {
            "slot_id": str(self._slot.id),
            "action": action,
            "source_type": self._source_type,
            "media_asset_id": str(self._asset.id),
            "candidate_id": str(candidate.id),
            "score": effective,
            "vision_score": vision_score,
            "auto_selected": auto_select,
        }

    async def _attach_other_library(self, session: Any, slot_id: UUID, _score: float) -> None:
        for rank, item in enumerate(self._inspected_library[1:4], start=1):
            if self._asset is not None and item.hit.asset.id == self._asset.id:
                continue
            if not legacy._license_allowed(item.hit.asset) or not legacy._vision_allows(
                item.vision
            ):
                continue
            item_score = item.hit.score
            if item.vision is not None:
                item_score = round(0.6 * item.hit.score + 0.4 * item.vision.matches_brief, 4)
            await illustration_service.attach_candidate(
                session,
                workspace_id=self._task.workspace_id,
                slot_id=slot_id,
                asset=item.hit.asset,
                source_type="LIBRARY",
                score=item_score,
                reason=item.hit.reason,
                rank=rank,
                auto_select=False,
                vision_score=item.vision.matches_brief if item.vision else None,
                vision_reason=item.vision.reason if item.vision else None,
                vision_checked=item.vision is not None,
            )

    async def finish(self, state: dict[str, Any]) -> dict[str, Any]:
        """写槽位终态：没挂上素材就 SKIPPED / FAILED。"""
        decision = self._decision
        action = decision.action if decision is not None else "SKIP"
        if self._asset is not None:
            return dict(state.get("result") or {})
        async with WorkerSession() as session:
            fresh = await session.get(IllustrationSlot, self._slot.id)
            if fresh is None:
                raise NonRetryableError("槽位已被删除", code="SLOT_DELETED")
            fresh.status = "SKIPPED" if action == "SKIP" else "FAILED"
            await session.commit()
        return {
            "slot_id": str(self._slot.id),
            "action": action,
            "reason": decision.reason if decision is not None else "",
            "media_asset_id": None,
        }


@graph_handler("illustrate_slot")
async def illustrate_slot(task: TaskContext) -> dict[str, Any]:
    """``agent_backend={"illustrate_slot": "langgraph"}`` 时走的图路径。"""
    out = await invoke_graph(
        ILLUSTRATOR_GRAPH,
        task,
        agent_name=AGENT_NAME,
        input={"input": dict(task.input)},
        goal=f"为配图槽位选图（{task.input.get('slot_id')}）",
        max_steps=4,
        service=IllustratorGraphService(task),
    )
    result = out.get("result") or {}
    return dict(result)


__all__ = ["IllustratorGraphService", "illustrate_slot"]
