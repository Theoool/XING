"""Expander 图的共享常量、State 与 service protocol。"""

from __future__ import annotations

from typing import Protocol, TypedDict

from xing.schemas.expander import GroundedCandidate, OpinionPlan, StanceItem
from xing.schemas.search_doc import SearchDocState

AGENT_NAME = "expander"
MAX_ROUNDS = 1
MIN_STANCES = 3
MIN_CAMPS = 2
MAX_OUTPUT_TOKENS_QUERIES = 600
MAX_OUTPUT_TOKENS_STANCES = 2200
MAX_OUTPUT_TOKENS_CANDIDATES = 2400


class ExpanderService(Protocol):
    async def resolve_seed(self, task_input: dict[str, object]) -> dict[str, object]: ...
    async def strategy(self) -> dict[str, object] | None: ...
    async def initial_search(self, plan: OpinionPlan, seed_text: str) -> dict[str, object]: ...
    async def supplement_search(
        self, queries: list[str], exclude: list[str]
    ) -> dict[str, object]: ...
    async def persist(self, state: dict[str, object]) -> dict[str, object]: ...


class ExpanderState(TypedDict, total=False):
    seed_type: str
    seed_text: str
    seed_event_id: str | None
    count: int
    strategy: dict[str, object] | None
    plan: OpinionPlan
    docs: list[SearchDocState]
    provider: str
    stances: list[StanceItem]
    dropped_stances: int
    missing_before: list[str]
    missing_after: list[str]
    supplement_queries: list[str]
    supplement_docs: list[SearchDocState]
    supplement_stances: list[StanceItem]
    supplement_dropped: int
    supplement_duplicate: int
    round: int
    grounded: list[GroundedCandidate]
    dropped_candidates: int
    topic_ids: list[str]
