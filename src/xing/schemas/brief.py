from __future__ import annotations

from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field

Shape = Any


class BriefSection(BaseModel):
    """正文的一节。"""

    heading: str = Field(description="小节标题", min_length=1, max_length=80)
    #: 这一节要解决读者的什么疑问。写成「介绍背景」是无效的 —— 那说明
    #: 这一节只是填充；写成「读者会问：为什么降价没用？」才是有效的。
    purpose: str = Field(description="这一节要解决读者的什么疑问", min_length=1, max_length=300)
    key_points: list[str] = Field(description="本节要点", min_length=1, max_length=5)
    #: 指向正文里可用的证据编号（``[n]``）。空列表是合法的：过渡段不需要证据，
    #: 但要它明确写出来，而不是让模型「想不起来就跳过」。
    evidence_refs: list[int] = Field(description="可引用的证据编号", default_factory=list)
    #: 期望字数。只是给写作者的比例尺，不做强校验（见下方 BRIEF_SHAPE 注释）。
    est_chars: int = Field(description="预估字数", default=300, ge=0)


class BriefDoc(BaseModel):
    """一份完整的文章简报。"""

    working_title: str = Field(description="工作标题", min_length=1, max_length=120)
    #: 文章任务：这篇要完成什么（说服 / 解释 / 提供方法 / 建立信任）。
    goal: str = Field(description="文章要完成的任务", min_length=1, max_length=300)
    audience: str = Field(description="目标读者", min_length=1, max_length=300)
    #: 读者状态：他已经知道什么、卡在哪、最可能反驳什么。
    #: 这一栏空的简报，写出来的文章会对着空气说话。
    audience_state: str = Field(
        description="读者已知、卡点与可能的反驳", min_length=1, max_length=600
    )
    angle: str = Field(description="切入角度", min_length=1, max_length=300)
    #: 核心论点，一句话。写不出这一句就说明还没想清楚，不该开写。
    thesis: str = Field(description="核心论点，一句话", min_length=1, max_length=400)
    keywords: list[str] = Field(description="关键词", default_factory=list)
    #: 候选标题。提示词仍要求 8~12 个，但下限放到 1：当账号的标题规则
    #: （字数上限、禁用标点）把模板候选全部否掉时，宁可只给一个合规标题，
    #: 也不要拿 8 个违反规则的句子凑数。
    title_options: list[str] = Field(description="候选标题", min_length=1, max_length=12)
    hook: str = Field(description="开篇钩子", min_length=1, max_length=600)
    outline: list[BriefSection] = Field(description="正文结构", min_length=3, max_length=6)
    story_beats: list[str] = Field(description="叙事节拍", default_factory=list)
    style: str = Field(description="表达风格", min_length=1, max_length=300)
    #: 站内行动引导。空串表示本篇不设行动引导——不给答案的随笔、叙事文不需要
    #: 被模板强行塞一句「评论区聊聊」。
    cta: str = Field(description="行动引导，可为空", default="", max_length=300)
    #: 风险自陈：哪里可能夸大、哪里触及敏感类目、哪里缺授权。
    risks: list[str] = Field(description="潜在风险", default_factory=list)
    #: 材料缺口。见模块文档 —— 这是防编造最有效的一条。
    evidence_gaps: list[str] = Field(description="材料缺口", default_factory=list)


class BriefDocDraft(BriefDoc):
    """模型生成的简报草稿：候选标题必须 8~12 条。

    持久化文档（``BriefDoc``）允许更少：创意交接时标题规则可能把模板候选全
    否掉，此时宁可只留 1 条合规标题；但模型输出层仍按提示词要求 8~12 条，
    否则 stub 合成 1 条把「标题多样性」这条契约从测试里抹掉了。
    """

    title_options: list[str] = Field(description="候选标题", min_length=8, max_length=12)


class ArticleBriefCreate(BaseModel):
    """Request a source-grounded article brief."""

    topic: str = Field(min_length=1, max_length=500)
    objective: str = Field(min_length=1, max_length=300)
    audience: str = Field(min_length=1, max_length=300)
    source_asset_ids: list[UUID] = Field(min_length=1, max_length=10)
    channel: str | None = Field(default=None, max_length=100)
    instruction: str | None = Field(default=None, max_length=2000)


class ArticleDraftCreate(BaseModel):
    """Request an article draft from an existing BRIEF asset."""

    brief_asset_id: UUID
    instruction: str | None = Field(default=None, max_length=2000)
    target_chars: int | None = Field(default=None, ge=800, le=20000)


#: ``BriefDoc`` 的形状镜像，供 ``StubProvider`` 合成合法响应与契约测试比对。
#:
#: ``title_options`` 用 ``repeat:8:`` 而不是默认的 3 个元素：模型要求 8~12 条，
#: 3 个会直接校验失败，让 stub 链路永远走 repair 分支。
#:
#: ``est_chars`` 刻意**没有**上下界约束（只有 ``ge=0``）：``fill("int")`` 给的是 1，
#: 而一个「每节 300 字」的上界对这个字段没有保护作用 —— 它不参与任何判断，
#: 只是给写作者的比例尺。有约束只会让 stub 假红。
BRIEF_SHAPE: dict[str, Shape] = {
    "working_title": "str",
    "goal": "str",
    "audience": "str",
    "audience_state": "str",
    "angle": "str",
    "thesis": "str",
    "keywords": ["str"],
    "title_options": "repeat:8:str",
    "hook": "str",
    "outline": [
        {
            "heading": "str",
            "purpose": "str",
            "key_points": ["str"],
            "evidence_refs": ["int"],
            "est_chars": "int",
        }
    ],
    "story_beats": ["str"],
    "style": "str",
    "cta": "str",
    "risks": ["str"],
    "evidence_gaps": ["str"],
}


__all__ = [
    "ArticleBriefCreate",
    "ArticleDraftCreate",
    "BRIEF_SHAPE",
    "BriefDoc",
    "BriefDocDraft",
    "BriefSection",
]
