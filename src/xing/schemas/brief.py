"""文章简报：成稿之前先谈清楚「这篇要干什么」。

这份契约来自起号方法论里最有用的一条纪律 —— **先写简报，再写正文**。
理由很具体：一篇稿子写歪，九成歪在「目标读者是谁、这一节要解决什么疑问」
没定清楚，而不是字句不好。等到正文写出来再讨论，用户看到的是 1800 字，
他能给出的反馈只有「不像我」；而在简报上他能直接指出「第三节的论证是错的」。

所以简报不是「写作的中间产物」，它是**可以被人改的一份文档**：

    BriefDoc          一次成稿的全部约定。字段都对应一个具体的判断。
    BriefSection      一节正文。``purpose`` 是「这一节要解决读者的什么疑问」，
                      不是「这一节讲什么」—— 后者写出来往往只是标题的同义反复。

## 为什么 title_options 要求 8~12 个

只要 3 个，模型会给出 3 个同构的说法（「X 的三个方法」「X 怎么做」「关于 X」）。
要 8 个以上，它才被迫在不同角度之间移动（数字、对比、疑问、场景、反常识）。
这是经验，不是定理，但成本极低：多几个候选，人多一个选择的余地。

## 为什么有 evidence_gaps

要求模型**显式承认材料不足**，比要求它「不要编」有效得多。一个被问
「你缺什么」的模型，会在缺失处留白；一个只被要求「别编」的模型，
会用一个听起来合理但无法核验的句子填满它。这条与 ``risks`` 是两件事：
``risks`` 是「可能违规/夸大」，``evidence_gaps`` 是「我手上没有材料」。

## 与 ``agents.schemas`` 的关系

这里是**输出契约**（模型必须产出这个形状），与 ``Plan`` / ``ReviewVerdict``
同类。放在 ``schemas/`` 而不是 ``agents/schemas.py``：它同时是 API 响应体
（前端 ``BriefCard`` 直接渲染），两边共用一份定义比维护两份安全。
``BRIEF_SHAPE`` 也在本文件，由 ``agents/schemas.CONTRACTS`` 引入做逐对校验。
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

Shape = Any


class BriefSection(BaseModel):
    """正文的一节。"""

    heading: str = Field(min_length=1, max_length=80)
    #: 这一节要解决读者的什么疑问。写成「介绍背景」是无效的 —— 那说明
    #: 这一节只是填充；写成「读者会问：为什么降价没用？」才是有效的。
    purpose: str = Field(min_length=1, max_length=300)
    key_points: list[str] = Field(min_length=1, max_length=5)
    #: 指向正文里可用的证据编号（``[n]``）。空列表是合法的：过渡段不需要证据，
    #: 但要它明确写出来，而不是让模型「想不起来就跳过」。
    evidence_refs: list[int] = Field(default_factory=list)
    #: 期望字数。只是给写作者的比例尺，不做强校验（见下方 BRIEF_SHAPE 注释）。
    est_chars: int = Field(default=300, ge=0)


class BriefDoc(BaseModel):
    """一份完整的文章简报。"""

    working_title: str = Field(min_length=1, max_length=120)
    #: 文章任务：这篇要完成什么（说服 / 解释 / 提供方法 / 建立信任）。
    goal: str = Field(min_length=1, max_length=300)
    audience: str = Field(min_length=1, max_length=300)
    #: 读者状态：他已经知道什么、卡在哪、最可能反驳什么。
    #: 这一栏空的简报，写出来的文章会对着空气说话。
    audience_state: str = Field(min_length=1, max_length=600)
    angle: str = Field(min_length=1, max_length=300)
    #: 核心论点，一句话。写不出这一句就说明还没想清楚，不该开写。
    thesis: str = Field(min_length=1, max_length=400)
    keywords: list[str] = Field(default_factory=list)
    #: 8~12 个候选标题。理由见模块文档。
    title_options: list[str] = Field(min_length=8, max_length=12)
    hook: str = Field(min_length=1, max_length=600)
    outline: list[BriefSection] = Field(min_length=3, max_length=6)
    story_beats: list[str] = Field(default_factory=list)
    style: str = Field(min_length=1, max_length=300)
    #: 站内行动引导（关注 / 评论 / 收藏 / 读系列）。不写「点链接」——
    #: 1.0 不做发布，任何外部链接都是空头承诺。
    cta: str = Field(min_length=1, max_length=300)
    #: 风险自陈：哪里可能夸大、哪里触及敏感类目、哪里缺授权。
    risks: list[str] = Field(default_factory=list)
    #: 材料缺口。见模块文档 —— 这是防编造最有效的一条。
    evidence_gaps: list[str] = Field(default_factory=list)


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


__all__ = ["BRIEF_SHAPE", "BriefDoc", "BriefSection"]
