"""把片段拼成 ``(system, prompt)``。

## 为什么返回两段而不是一段

``runtime.call_model(system=..., prompt=...)`` 本来就是两个参数，而预算预留
按 ``len(system) + len(prompt)`` 估 token 上界。拼成一坨再在调用处切开，
system 那部分要么算重要么算漏 —— 而「预留是花费上界」这条不变量依赖它算对。

## 为什么是「可挑选的块」而不是「按用途给固定几套」

写正文、写简报、改一段，三者对**事实纪律**、**语气**、**平台习惯**的需求
几乎完全相同，但**结构规则**正好相反：

- 写正文需要「六种文章结构」，因为整篇要成形；
- 改一段绝不能看到它 —— 模型会照着选一个结构，把一段写成一篇。

所以组合方式是「哪些块进场」。三套独立写法的直接后果是：改一处事实纪律
要改三遍，改漏一遍就有一个 Agent 开始编材料。

## 文章那条路径为什么不在这里

``writer._build_prompt`` 有一个必须**逐字符保持**的旧分支
（``tests/test_deepen.py`` 直接断言它拼出来的文本）。把它搬进这里，
会让「兼容」变成一个需要跨两个文件才能确认的事。所以文章 prompt 留在
``writer``，这里只提供它的 system 与可复用的材料渲染。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from xing.context.builder import WritingContext
from xing.prompts import blocks, render
from xing.prompts.render import CitableEvidence
from xing.schemas.brief import BriefDoc


@dataclass(frozen=True, slots=True)
class PromptParts:
    """一组片段。``system()`` 按声明顺序拼接，空段跳过。

    空段跳过不是洁癖：有些块在特定场景下要关掉（改一段时不需要结构规则），
    用 ``""`` 表示关闭比在每个调用点写 ``if`` 更好读，也避免拼出连续空行。
    """

    parts: tuple[str, ...] = field(default_factory=tuple)

    def system(self) -> str:
        return "\n\n".join(part.strip() for part in self.parts if part and part.strip())


def article_system() -> str:
    """写整篇文章的 system。

    顺序对应原 ``writer.SYSTEM_PROMPT`` 的一~十一章：姿态 → 清单 → 结构与
    标题 → 语气 → 结尾 → 平台 → 事实 → 原创 → 类型 → 流程 → 输出格式。

    ``OUTPUT_ARTICLE`` 始终在最后：模型对长提示的中段注意力最弱，
    真正「不许违反」的约束靠近输出端才最有效 —— 这也是原提示词把
    「最终输出规范」放在末尾的原因。
    """
    return PromptParts(
        parts=(
            blocks.ROLE,
            blocks.INPUT_CHECKLIST,
            blocks.TITLE_AND_HOOK,
            blocks.STRUCTURE_RULES,
            blocks.VOICE_RULES,
            blocks.ENDING_RULES,
            blocks.PLATFORM_RULES,
            blocks.FACT_DISCIPLINE,
            blocks.ORIGINALITY,
            blocks.TOPIC_STYLE,
            blocks.WRITING_PROCESS,
            blocks.OUTPUT_ARTICLE,
        )
    ).system()


def brief_system() -> str:
    """写简报的 system。

    只要「策划姿态 + 信息清单 + 事实纪律 + 宣传边界 + 输出格式」。
    刻意不给 ``STRUCTURE_RULES`` / ``TITLE_AND_HOOK`` / ``ENDING_RULES`` ——
    那三段是「怎么写好看」，而简报要解决的是「写什么值得」。给早了，
    模型会在简报阶段就开始造句子，大纲变成一篇缩微文章。
    """
    return PromptParts(
        parts=(
            blocks.ROLE_BRIEFER,
            blocks.INPUT_CHECKLIST,
            blocks.FACT_DISCIPLINE,
            blocks.RISK_BOUNDARY,
            blocks.OUTPUT_BRIEF_JSON,
        )
    ).system()


def segment_system() -> str:
    """改一段的 system。

    只有「编辑姿态 + 语气 + 事实纪律 + 输出格式」。不给结构规则、
    不给标题与结尾规则 —— 给了它们，「改写这一段」会变成「按某种结构
    重写这一段」，产出长度翻倍。
    """
    return PromptParts(
        parts=(
            blocks.ROLE_SEGMENT_EDITOR,
            blocks.VOICE_RULES,
            blocks.FACT_DISCIPLINE,
            blocks.OUTPUT_SEGMENT,
        )
    ).system()


def chat_system() -> str:
    """对话的 system。短，因为对话的价值在来回，不在一次性说全。"""
    return PromptParts(parts=(blocks.ROLE_CHAT, blocks.OUTPUT_CHAT)).system()


def compose_brief(
    *,
    goal: str,
    content_type: str,
    context: WritingContext | None = None,
    instruction: str | None = None,
    evidence: Sequence[CitableEvidence] = (),
) -> tuple[str, str]:
    """生成简报的 (system, prompt)。

    ``evidence`` 带编号进场，因为 ``BriefSection.evidence_refs`` 写的就是这些
    编号。不给编号而只说「有材料可用」，模型会在大纲里写 ``[1]`` 指一条它想象
    出来的材料 —— 而正文阶段那个 ``[1]`` 是真实存在的一条，于是错得很安静。
    """
    chunks: list[str] = [
        f"写作目标：{goal}",
        f"内容类型：{content_type}",
    ]
    if instruction and instruction.strip():
        chunks.append(f"这一版的额外要求：{instruction.strip()}")
    if context is not None:
        profile = render.profile_block(context)
        if profile:
            chunks.append(profile)
        background = render.background(context.evidence)
        if background:
            chunks.append(background)
    if evidence:
        chunks.append(render.numbered_evidence(evidence))
        chunks.append(
            "写 outline 时，``evidence_refs`` 只能填上面这些方括号里的编号；"
            "没有材料支撑的节填空列表，并在 ``evidence_gaps`` 里写明缺什么。"
        )
    chunks.append("请输出这份文章的简报 JSON。")
    return brief_system(), "\n\n".join(chunks)


def compose_segment(
    *,
    position: int,
    total: int,
    target_text: str,
    instruction: str,
    brief: BriefDoc | None = None,
    segments: Sequence[str] = (),
    profile: str = "",
) -> tuple[str, str]:
    """改写一段的 (system, prompt)。

    ``segments`` 只用来给模型「这一段在整篇的哪里」的感觉。刻意不传各节要点：
    给太细，模型会把相邻段的内容也写进来。

    ``profile`` 是身份 + 风格三段。改写最容易把作者的语感改没 —— 用户要求的
    是「改这一段」，不是「换个人写」，所以风格约束必须在场。
    """
    chunks: list[str] = []
    if profile:
        chunks.append(profile)
    outline = render.outline_for_segment(brief, segments)
    if outline:
        chunks.append(outline)
    chunks.append(f"要改写的是第 {position + 1} / {total} 段。原文：")
    chunks.append("<<<\n" + target_text.strip() + "\n>>>")
    chunks.append(f"改写要求：{instruction.strip()}")
    chunks.append("只输出改写后的这一段。")
    return segment_system(), "\n\n".join(chunks)


def revise_system() -> str:
    """整篇改写的 system。

    与「改一段」相反，这里必须留着结构规则与输出格式：整篇改完仍然是一篇
    能直接发的文章，而不是若干段的拼接。不保留 ``INPUT_CHECKLIST`` 与
    ``TITLE_AND_HOOK`` 的完整版，是因为「改成什么样」已经由现有正文定了。
    """
    return PromptParts(
        parts=(
            blocks.ROLE,
            blocks.STRUCTURE_RULES,
            blocks.VOICE_RULES,
            blocks.ENDING_RULES,
            blocks.FACT_DISCIPLINE,
            blocks.ORIGINALITY,
            blocks.OUTPUT_ARTICLE,
        )
    ).system()


def compose_revise(
    *,
    body: str,
    instruction: str,
    brief: BriefDoc | None = None,
    profile: str = "",
    evidence: Sequence[CitableEvidence] = (),
    max_chars: int | None = None,
) -> tuple[str, str]:
    """整篇改写的 (system, prompt)。

    正文与要求都放进 prompt，顺序是「要求 → 现状 → 交付」：模型对末尾的
    指令最敏感，把「输出完整改后正文」放在最后，能少掉一大堆「以下是修改版」
    之类的开场白。
    """
    chunks: list[str] = []
    if profile:
        chunks.append(profile)
    if brief is not None:
        chunks.append(render.format_brief(brief))
    if evidence:
        chunks.append(render.numbered_evidence(evidence))
        chunks.append(
            "修订时如果原文缺少引用锚点，只能用上面方括号里的编号补 [n]；"
            "没有对应证据的句子不要硬加引用。"
        )
    if max_chars is not None:
        chunks.append(f"篇幅上限：改写后的正文不要超过 {max_chars} 字。")
    chunks.append(f"这是一篇已经写好的稿子，现在按下面的要求整体改写：{instruction.strip()}")
    chunks.append("改写要保留原有的事实与材料引用；不要新增没有依据的数据、案例或引语。")
    chunks.append("现有正文：\n<<<\n" + body.strip() + "\n>>>")
    chunks.append("请输出改写后的完整正文（Markdown），不要解释改了什么。")
    return revise_system(), "\n\n".join(chunks)


def compose_chat(
    *,
    history: Sequence[tuple[str, str]],
    context: WritingContext | None = None,
) -> tuple[str, str]:
    """对话的 (system, prompt)。

    ``history`` 是 ``(role, content)`` 的序列，按时间升序。只取最后 20 条 ——
    再往前对「这一轮怎么回答」几乎没有帮助，而它会把 token 预算吃掉。
    """
    chunks: list[str] = []
    if context is not None:
        profile = render.profile_block(context)
        if profile:
            chunks.append(profile)
    tail = list(history)[-20:]
    if tail:
        transcript = "\n".join(
            f"{'用户' if role == 'user' else '助手'}：{content}" for role, content in tail
        )
        chunks.append("对话记录：\n" + transcript)
    chunks.append("请回应用户最后一条消息。")
    return chat_system(), "\n\n".join(chunks)


__all__ = [
    "PromptParts",
    "article_system",
    "brief_system",
    "chat_system",
    "compose_brief",
    "compose_chat",
    "compose_revise",
    "compose_segment",
    "revise_system",
    "segment_system",
]
