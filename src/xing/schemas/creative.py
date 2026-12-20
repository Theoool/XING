"""创作会话与信号的接口契约。

``resolved_count`` / ``signal_count`` 是读数不是状态：会话行里不存这两个数，
每次查询现算。存下来就要维护，而「信号被重新挖过之后计数还是旧的」这种错
不会报错，只会让人不相信界面。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from xing.schemas.brief import BriefDoc, BriefSection

#: 单次会话能读的资产上限。超过就报错而不是静默截断 —— 截断后用户以为
#: 全读了，实际只读了一半，挖出来的信号少了也没人知道。
MAX_SCOPE_ASSETS = 200


class ScopeIn(BaseModel):
    """资产范围。``ids`` 的含义随 ``mode`` 变：标签 id / 内容 id，``ALL`` 时忽略。"""

    mode: Literal["ALL", "COLLECTION", "TAG", "ASSET", "TOPIC"]
    ids: list[UUID] = Field(default_factory=list)


class ScopePreviewOut(BaseModel):
    """创建前的预览：会读到哪些资产、一共几篇。"""

    asset_ids: list[UUID]
    count: int


class RecommendationOut(BaseModel):
    """发现页混合推荐。三条线共用同一输出，source 决定下一步动作。"""

    source: Literal["ASSET", "MATCH", "HOT"]
    id: str
    source_id: str
    title: str
    summary: str | None = None
    #: 三路统一后的综合分：0.45*fit + 0.35*momentum + 0.20*confidence。
    score: float
    #: 与账号 / 资产 / 战略的契合度（0~1）。
    fit_score: float = 0.0
    #: 新鲜度 / 热度势头（0~1）。资产线取 novelty，外部线取 heat。
    momentum_score: float = 0.0
    tier: str
    action: Literal["PROMOTE", "RESEARCH", "OBSERVE", "SAVE"]
    reasons: list[str] = Field(default_factory=list)
    promoted_topic_id: str | None = None
    event_id: str | None = None
    #: 线索卡片的状态闭环：已保存 / 调研中 / 已出题 / 已忽略。
    verdict_id: str | None = None
    verdict_status: str | None = None


class RecommendationClickIn(BaseModel):
    """推荐位点击上报：只带定位所需字段，位次/分数从不上报（服务端不信任客户端）。"""

    source: Literal["ASSET", "MATCH", "HOT"]
    item_id: str = Field(min_length=1, max_length=128)
    event_id: str | None = None


class AssetCandidateOut(BaseModel):
    """资产派生候选：从信号/创意聚合出来，不直接暴露原始模型输出。"""

    id: UUID
    session_id: UUID
    title: str
    one_liner: str
    thesis: str
    angle: str
    why_now: str
    audience: str
    fit_score: int
    novelty_score: int
    risk_score: int
    effort_score: int
    score: float
    signal_types: list[str] = Field(default_factory=list)
    evidence_count: int = 0
    source_assets: list[dict[str, str]] = Field(default_factory=list)
    status: str
    promoted_topic_id: UUID | None = None


class AssetPipelineOut(BaseModel):
    """资产派生链路体检：让用户看见卡在哪一层，而不是只看到「0 条候选」。"""

    assets_total: int
    assets_with_body: int
    assets_with_atoms: int
    atoms_total: int
    missing_atom_count: int
    missing_atom_asset_ids: list[str] = Field(default_factory=list)
    asset_sessions: int = 0
    asset_signals: int = 0
    asset_ideas: int = 0
    latest_session_id: UUID | None = None
    latest_session_status: str | None = None
    #: 从生效战略里解析出的受众/目标，供「一键生成」直接复用。
    default_audience: str | None = None
    default_goal: str | None = None


class SessionCreate(BaseModel):
    #: 没有目标，信号会散成「什么都沾一点」；没有形态，创意只能全是长文。
    goal: str = Field(min_length=1, max_length=500)
    #: 受众可以不传，由服务端按「载荷 → 选题简报 → 生效战略」解析。
    #: 以前这里是必填，前端只好写死一个演示值（'产品负责人'），结果每个从选题
    #: 进入的会话都继承了那个值，创意全部长成写给产品经理的。必填的语义应该是
    #: 「这个会话最终必须有一个有来源的受众」，不是「客户端必须先编一个」。
    audience: str | None = Field(default=None, max_length=200)
    format: str = Field(min_length=1, max_length=100)
    constraints: dict[str, Any] = Field(default_factory=dict)
    #: 资产范围可选。TOPIC 模式没有内容资产，只能用选题的外部证据。
    source_scope: ScopeIn | None = None
    #: 从某条选题调研进入创作。
    topic_id: UUID | None = None
    #: ASSET / TOPIC / HYBRID；不传时按是否有 topic_id 推断。
    research_mode: Literal["ASSET", "TOPIC", "HYBRID"] | None = None

    @model_validator(mode="after")
    def _resolve_mode(self) -> SessionCreate:
        if self.topic_id is not None and self.source_scope is None:
            self.source_scope = ScopeIn(mode="TOPIC", ids=[self.topic_id])
        if self.source_scope is None and self.topic_id is None:
            raise ValueError("source_scope 与 topic_id 至少要有一个")
        if (
            self.source_scope is not None
            and self.source_scope.mode == "TOPIC"
            and self.topic_id is None
        ):
            raise ValueError("TOPIC 范围必须提供 topic_id")
        if self.research_mode is None:
            self.research_mode = (
                "HYBRID"
                if (
                    self.topic_id is not None
                    and self.source_scope
                    and self.source_scope.mode != "TOPIC"
                )
                else "TOPIC"
                if self.topic_id is not None
                else "ASSET"
            )
        return self


class EvidenceOut(BaseModel):
    asset_id: UUID
    asset_version: int
    quote: str
    #: 现查的标题。标题会改，所以不存进 evidences。
    title: str | None = None
    #: CONTENT = 用户内容资产；OPINION_STANCE = 选题调研的外部立场。
    source_type: str = "CONTENT"
    url: str | None = None


class SignalOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    signal_type: str
    text: str
    confidence: float
    evidences: list[EvidenceOut]
    created_at: datetime


class SessionOut(BaseModel):
    id: UUID
    goal: str
    audience: str
    format: str
    status: str
    source_scope: dict[str, Any]
    topic_id: UUID | None = None
    research_mode: str = "ASSET"
    resolved_count: int
    signal_count: int
    created_at: datetime
    updated_at: datetime


class SessionDetailOut(SessionOut):
    """详情多给一份按类型的信号计数，前端据此决定显示哪几栏。"""

    signal_counts: dict[str, int] = Field(default_factory=dict)


class IdeaEvidenceOut(BaseModel):
    """一条创意的引用。``signal_id`` 让界面能跳到那条信号，``title`` 是现查的。"""

    signal_id: UUID
    asset_id: UUID
    asset_version: int
    quote: str
    title: str | None = None
    #: CONTENT / OPINION_STANCE
    source_type: str = "CONTENT"
    url: str | None = None


class IdeaUpdate(BaseModel):
    """编辑创意。只允许改内容字段，不允许改 status/rank/分数。"""

    title: str | None = Field(default=None, min_length=4, max_length=80)
    one_liner: str | None = Field(default=None, min_length=8, max_length=120)
    thesis: str | None = Field(default=None, min_length=20, max_length=400)
    angle: str | None = Field(default=None, min_length=8, max_length=200)
    why_now: str | None = Field(default=None, min_length=8, max_length=300)
    why_you: str | None = Field(default=None, min_length=10, max_length=400)
    audience: str | None = Field(default=None, min_length=2, max_length=120)
    format: str | None = Field(default=None, min_length=2, max_length=60)
    differentiation: str | None = Field(default=None, min_length=8, max_length=300)
    risk: str | None = Field(default=None, min_length=6, max_length=300)
    first_step: str | None = Field(default=None, min_length=6, max_length=300)
    asset_gap: str | None = Field(default=None, max_length=300)


class IdeaReject(BaseModel):
    reason_code: Literal[
        "NOT_MY_ANGLE",
        "TOO_GENERIC",
        "NO_EVIDENCE",
        "ALREADY_WRITTEN",
        "NOT_TIMELY",
        "TOO_HARD",
        "OTHER",
    ]
    reason_text: str | None = Field(default=None, max_length=1000)


class CreativeBriefUpdate(BaseModel):
    """人工改简报。所有字段可选，只提交动过的那几个。

    合并之后仍然要按 ``BriefDoc`` 整体校验：``outline`` 只剩两节、
    ``title_options`` 只剩 3 条这类「改坏了」的提交必须在写库前挡住 ——
    简报是初稿唯一的输入，它一旦不完整，下游写作者就会拿一份残缺的指令
    去编内容，而那种错在成稿里是看不出来的。

    ``change_summary`` 不参与校验，只写进消息的 ``metadata``，用来回答
    「这一版是谁、为什么改的」。
    """

    working_title: str | None = Field(default=None, min_length=1, max_length=120)
    goal: str | None = Field(default=None, min_length=1, max_length=300)
    audience: str | None = Field(default=None, min_length=1, max_length=300)
    audience_state: str | None = Field(default=None, min_length=1, max_length=600)
    angle: str | None = Field(default=None, min_length=1, max_length=300)
    thesis: str | None = Field(default=None, min_length=1, max_length=400)
    keywords: list[str] | None = None
    title_options: list[str] | None = None
    hook: str | None = Field(default=None, min_length=1, max_length=600)
    outline: list[BriefSection] | None = None
    story_beats: list[str] | None = None
    style: str | None = Field(default=None, min_length=1, max_length=300)
    cta: str | None = Field(default=None, max_length=300)
    risks: list[str] | None = None
    evidence_gaps: list[str] | None = None
    change_summary: str | None = Field(default=None, max_length=200)


class CreativeBriefOut(BaseModel):
    id: UUID
    idea_id: UUID
    content_id: UUID | None
    conversation_id: UUID | None
    brief_message_id: UUID | None
    brief: BriefDoc
    status: str
    created_at: datetime
    #: 最后一次改动的时间。人工改过之后它才会晚于 ``created_at``；
    #: 界面据此显示「改过 N 次」而不是每次都以为这是模型刚给的初稿。
    updated_at: datetime
    #: 这份简报一共产生过几个版本（含模型给的那一版）。编辑留痕的条数，
    #: 也是「返工次数」这个指标最直接的来源。
    version: int = 1
    #: 已有的初稿是不是按这份简报的**旧版本**写的。为真时界面必须提示
    #: 「稿子还是上一版简报的产物」—— 改简报不等于改稿子，不说清楚就是
    #: 一次静默的错。
    draft_is_stale: bool = False


class CreativeFeedbackOut(BaseModel):
    """一次采纳 / 拒绝 / 编辑的留痕。历史只追加，不覆盖。"""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    idea_id: UUID
    action: str
    reason_code: str | None
    reason_text: str | None
    edited_fields: dict[str, Any]
    created_by: UUID | None
    created_at: datetime


class IdeaOut(BaseModel):
    """一条创意下注。13 个内容字段里 ``asset_gap`` 可以为空（材料够写时）。"""

    id: UUID
    session_id: UUID
    idea_type: str
    #: 按出题权重排的位次，1 最靠前。
    rank: int
    title: str
    one_liner: str
    thesis: str
    angle: str
    why_now: str
    why_you: str
    audience: str
    format: str
    evidence_refs: list[IdeaEvidenceOut]
    source_asset_ids: list[UUID]
    asset_gap: dict[str, Any] | None
    differentiation: str
    risk: str
    first_step: str
    #: 来源数加权算出的「站不站得住」。
    fit_score: int
    #: 与旧作的向量距离。是文本距离，不是观念新颖度 —— 它只回答
    #: 「你说的还是上次那套话吗」。
    novelty_score: int
    risk_score: int
    effort_score: int
    #: {signal_ids, types}，由引文反推，用来解释「这条题为什么排在这里」。
    basis: dict[str, Any]
    status: str
    created_at: datetime


# ---------------------------------------------------------------------------
# LangGraph 图的结构化输出（规范 §5）
# ---------------------------------------------------------------------------


class SignalDraft(BaseModel):
    """一条候选信号；quotes 待机检。"""

    signal_type: str = Field(
        description="信号类型：TENSION/GAP/EVOLUTION/POSITION/THEME/AUDIENCE_PAIN/QUESTION",
        min_length=1,
        max_length=40,
    )
    claim: str = Field(description="一句话说清这条线索是什么", min_length=1, max_length=240)
    quotes: list[str] = Field(
        description="逐字复制自材料的引文", default_factory=list, max_length=12
    )


class SignalBatch(BaseModel):
    signals: list[SignalDraft] = Field(
        description="候选信号列表", default_factory=list, max_length=20
    )


class IdeaEvidenceDraft(BaseModel):
    signal_id: str = Field(description="提示词里的信号标签，如 S1", default="", max_length=20)
    quote: str = Field(description="逐字复制自信号的引文", default="", max_length=1000)


class IdeaDraft(BaseModel):
    idea_type: str = Field(description="创意类型", default="", max_length=40)
    title: str = Field(description="候选标题", default="", max_length=500)
    one_liner: str = Field(description="一句话概括", default="", max_length=500)
    thesis: str = Field(description="核心论点", default="", max_length=800)
    angle: str = Field(description="切入角度", default="", max_length=500)
    why_now: str = Field(description="为什么现在写", default="", max_length=500)
    why_you: str = Field(description="为什么只有作者能写，须引原文", default="", max_length=800)
    audience: str = Field(description="目标受众", default="", max_length=300)
    format: str = Field(description="内容形式", default="", max_length=200)
    evidence: list[IdeaEvidenceDraft] = Field(
        description="信号引用", default_factory=list, max_length=12
    )
    asset_gap: str = Field(description="还缺什么材料", default="", max_length=500)
    differentiation: str = Field(description="与旧作或同类内容的不同", default="", max_length=500)
    risk: str = Field(description="写作风险", default="", max_length=500)
    first_step: str = Field(description="明天能做的第一步", default="", max_length=500)
    title_options: list[str] = Field(description="备选标题", default_factory=list, max_length=10)
    risk_score: int = Field(description="风险分 0-100", default=50, ge=0, le=100)
    effort_score: int = Field(description="投入分 0-100", default=50, ge=0, le=100)


class IdeaBatch(BaseModel):
    ideas: list[IdeaDraft] = Field(description="候选创意列表", default_factory=list, max_length=12)
