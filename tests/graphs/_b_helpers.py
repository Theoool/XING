"""B 泳道图测试的离线辅助：不连数据库、不走网络。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import uuid4

from xing.graphs.state import GraphContext
from xing.llm.factory import platform_spec


@dataclass(frozen=True)
class FakeRuntime:
    context: GraphContext


def stub_context(service: object | None = None) -> GraphContext:
    return GraphContext(
        workspace_id=uuid4(),
        run_id=uuid4(),
        agent_name="test",
        model_spec=platform_spec(),
        service=service,
    )


def fake_runtime(service: object | None = None) -> Any:
    return FakeRuntime(stub_context(service))


def doc_state(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "index": 1,
        "identity": "doc-1",
        "title": "材料标题",
        "url": "https://example.test/a",
        "source": "example.test",
        "source_label": "example",
        "snippet": "stub 材料",
        "published_at": None,
        "source_kind": "MEDIA",
        "event_id": "00000000-0000-0000-0000-000000000001",
    }
    base.update(overrides)
    return base


class FakeExpanderService:
    async def resolve_seed(self, task_input: dict[str, object]) -> dict[str, object]:
        return {"seed_text": "方向：测试", "seed_event_id": None}

    async def strategy(self) -> dict[str, object] | None:
        return None

    async def initial_search(self, plan: object, seed_text: str) -> dict[str, object]:
        return {"provider": "stub", "docs": [doc_state()]}

    async def supplement_search(self, queries: list[str], exclude: list[str]) -> dict[str, object]:
        return {"provider": "stub", "docs": []}

    async def persist(self, state: dict[str, object]) -> dict[str, object]:
        return {"topic_ids": ["topic-1"]}


class FakeDeepenerService:
    async def load_topic(self, topic_id: str) -> dict[str, object]:
        return {
            "title": "标题",
            "angle": "角度",
            "audience": "读者",
            "brief": {},
            "already_deepened": False,
            "plan_prompt": "pack",
        }

    async def enqueue_existing(self, topic_id: str) -> dict[str, object]:
        return {"evidence_count": 2, "write_task_id": "w", "review_task_id": "r"}

    async def search(self, plan: object) -> dict[str, object]:
        return {"provider": "stub", "docs": [doc_state()]}

    async def persist(self, state: dict[str, object]) -> dict[str, object]:
        return {
            "evidence_count": 1,
            "doc_count": 1,
            "write_task_id": "w",
            "review_task_id": "r",
        }
