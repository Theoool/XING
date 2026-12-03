"""对话的请求与响应契约。

与 ``schemas/content.py`` 同一条纪律：**能改的东西走「新增」，不走「更新」**。

    POST /messages        插一条用户消息（同步拿到助手回复）
    POST /briefs          排一个「生成简报」任务
    PATCH /briefs/{id}    改简报 = 插一条新 BRIEF 消息（body 传完整 BriefDoc）
    POST /drafts          排一个「按简报写正文」任务
    POST /segments/{i}/rewrite  排一个「重写第 i 段」任务

``PATCH`` 用在「改简报」上只是 HTTP 语义上的就近选择（客户端想到的是
「改那份简报」），服务端仍然是插入。真正的不可变对象（``content_versions``、
``conversation_messages``）没有任何一条 UPDATE 路径。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from xing.schemas.brief import BriefDoc

ConversationKind = Literal["DRAFT", "REVISE"]
MessageRole = Literal["user", "assistant", "system"]
MessageKind = Literal["TEXT", "BRIEF", "SEGMENT", "NOTICE"]


class ConversationCreate(BaseModel):
    """建会话。

    ``content_id`` 有值 = 对已有文章继续改（``kind`` 默认应为 REVISE）；
    没有值 = 从零聊一篇。两者共用同一个面板，所以不给两个端点。
    """

    title: str | None = Field(default=None, max_length=200)
    content_id: UUID | None = None
    topic_id: UUID | None = None
    kind: ConversationKind = "DRAFT"


class ConversationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    content_id: UUID | None
    topic_id: UUID | None
    kind: str
    scope_type: str | None = None
    scope_id: UUID | None = None
    title: str | None
    status: str
    current_brief_message_id: UUID | None
    created_at: datetime
    updated_at: datetime


class ConversationUpdate(BaseModel):
    """改会话本身（标题 / 归档）。

    与消息不同，会话行是可改的 —— 它只有「叫什么」「还开不开着」两件事，
    改它们不需要留历史。消息一条都改不了（append-only），所以这里也没有
    「改某条消息」的入口。
    """

    title: str | None = Field(default=None, max_length=200)
    status: Literal["OPEN", "ARCHIVED"] | None = None


class MessageOut(BaseModel):
    """一条消息。

    ``metadata`` 是唯一的扩展位：``kind=BRIEF`` 时是 ``{"brief": {...}}``，
    ``kind=SEGMENT`` 时是 ``{"segment_index": 3, "task_id": "...", "content_id": "..."}``。
    不给每种 kind 一个子模型：前端按 kind 分支渲染，后端不该为展示细节定契约。
    """

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    role: str
    kind: str
    content: str
    metadata: dict[str, Any] = Field(validation_alias="extra_metadata")
    task_id: UUID | None
    created_at: datetime


class ConversationDetail(BaseModel):
    """会话详情 + 一段消息。

    ``messages`` 按时间**升序**返回（渲染顺序），但分页游标向过去翻 ——
    ``before=<message_id>``。倒序查、正序给，是聊天列表的常规做法：
    游标要新，渲染要旧到新。
    """

    conversation: ConversationOut
    messages: list[MessageOut]
    has_more: bool = False
    #: 当前简报（若已生成）。冗余给一份，省掉前端在 messages 里按 id 找。
    current_brief: BriefDoc | None = None


class MessageCreate(BaseModel):
    """发一句话。同步返回助手回复 —— 对话延迟敏感，不走队列。

    ``segment_index`` 有值 = 用户是在正文里点中了某一段才说这句话的。
    这时服务端不再去解析「第几段」的自然语言：前端已经把切分坐标和那一版的
    hash 给准了，用它更不容易错位。不带就是普通一句话，由意图识别决定是
    聊天还是整篇改写。
    """

    content: str = Field(min_length=1, max_length=4000)
    segment_index: int | None = Field(default=None, ge=0)
    segment_hash: str | None = Field(default=None, max_length=64)
    base_version: int | None = Field(default=None, ge=1)


class BriefGenerate(BaseModel):
    """请求生成简报。

    ``instruction`` 是这一轮的额外要求（「写给我那些还没开始做内容的同行」）。
    与 ``goal`` 分开：goal 是这次会话的总目标（存在会话首条用户消息里），
    instruction 是「这一版简报要额外注意什么」。
    """

    instruction: str | None = Field(default=None, max_length=2000)
    content_type: str = "ARTICLE"


class BriefEdit(BaseModel):
    """改简报：给完整的一份，服务端插新消息并移动指针。

    不给字段级 patch：简报是一份要整体成立的文件，逐字段改会让
    「把第三节删了但 evidence_refs 还指着它」这类不一致留在库里。
    """

    brief: BriefDoc
    change_summary: str | None = Field(default=None, max_length=300)


class DraftRequest(BaseModel):
    """按某份简报写正文。

    ``brief_message_id`` 缺省时用会话的 ``current_brief_message_id``。
    它同时是幂等键的一部分：同一份简报重复点「写正文」只产一版。
    """

    brief_message_id: UUID | None = None
    content_type: str = "ARTICLE"
    title: str | None = Field(default=None, max_length=200)


class SegmentRewriteRequest(BaseModel):
    """重写某一段。

    ``segment_hash`` 必须由客户端从它正在看的那一版里取回传：
    否则「用户看着 v3 的第 3 段点了重写，而别人刚存了 v4」会改错段。
    不匹配时服务端返回 409 ``SEGMENT_DRIFT``，前端刷新版本列表。
    """

    base_version: int = Field(ge=1)
    segment_index: int = Field(ge=0)
    segment_hash: str = Field(min_length=1, max_length=64)
    instruction: str = Field(min_length=1, max_length=1000)


class TaskRef(BaseModel):
    """排产结果。202 的直接响应体 —— 前端拿它去订阅 SSE。"""

    task_id: UUID
    dedup_key: str | None = None


__all__ = [
    "BriefEdit",
    "BriefGenerate",
    "ConversationCreate",
    "ConversationDetail",
    "ConversationKind",
    "ConversationOut",
    "ConversationUpdate",
    "DraftRequest",
    "MessageCreate",
    "MessageKind",
    "MessageOut",
    "MessageRole",
    "SegmentRewriteRequest",
    "TaskRef",
]
