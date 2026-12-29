"""选题。"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

TopicStatus = Literal["CANDIDATE", "RECOMMENDED", "SELECTED", "REJECTED", "EXPIRED", "USED"]


class TopicOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    #: 产出这条候选的展开任务。前端据此跳到「取证过程」——
    #: 「这个切面凭什么成立」的答案全在那个任务的轨迹里。
    seed_task_id: UUID | None = None
    #: 这条选题从哪个外部事件展开而来。一条线索可以展开多条候选；
    #: primary_event_id 只在深入后表示主证据，二者不能混用。
    seed_event_id: UUID | None = None
    primary_event_id: UUID | None
    title: str
    description: str | None
    status: str
    trend_score: float | None
    relevance_score: float | None
    potential_score: float | None
    risk_score: float | None
    discovered_at: datetime
    selected_at: datetime | None
    #: 深入产出的完整 brief（stage=EXPANDED / DEEPENED）。带 evidence_refs 与
    #: search 元信息 —— 这是「这条选题值不值得写、依据是什么」对外的唯一出口。
    brief: dict[str, Any] | None = None


class TopicRecommendation(TopicOut):
    """匹配线索的派生分。

    overall_score 是本次计算的产物，不落库：它依赖当时的权重，
    存下来会在权重调整后变成假历史。
    """

    overall_score: float
    profile_match_score: float = 0.0
    strategy_match_score: float = 0.0
    asset_match_score: float = 0.0
    style_match_score: float = 0.0
    match_reasons: list[str] = Field(default_factory=list)
    context_missing: bool = False


class TopicReadiness(BaseModel):
    """「这条能不能选、还差什么」的唯一答案。

    专门和 ``/chain`` 分开：链路状态要读任务、算相位，回答「走到哪」；
    这个端点只回答决策。前端点「选定」之前问它，不要把七环当成闸门来解读。
    """

    topic_id: UUID
    status: str
    can_select: bool
    #: 硬拦截原因码。能选为 null。
    reason: str | None = None
    #: 原因的人话版本，直接用，不要在前端另写一份。
    reason_detail: str | None = None
    #: 「还缺什么」的下标清单：opinion / brief / thesis / evidence / status。
    #: 硬拦截与软缺项合在一起，前端一个循环就能渲染完。
    missing: list[str] = Field(default_factory=list)
    missing_details: list[str] = Field(default_factory=list)
    #: 舆论检测的结论。未检测为 null —— 与「检测了但没结论」不同。
    verdict: str | None = None
    #: 简报阶段：EXPANDED / DEEPENED。null 表示还没做过调研。
    stage: str | None = None
    thesis: str | None = None
    stance_count: int = 0
    evidence_count: int = 0


class TopicSelect(BaseModel):
    selected_option: str | None = Field(default=None, max_length=200)
    rationale: str | None = None
    #: 选定后是否自动推进后续（默认 true）—— 建一条 editorial run
    #: （research → draft → review → revise → human）。桌面端 workflows 的
    #: select_topic 动作用的是同一入口（它传 false 后自己 create_run）。
    #: 传 false 表示只做选定，后续由调用方自己接。
    enqueue_chain: bool = True


class TopicReject(BaseModel):
    reason: str | None = None
