"""把结构化材料渲染成提示词里的**材料段**。

这一层存在的理由：同一个「材料」在不同任务里的地位完全不同。

- 写正文时，``topic_events`` 里的证据是**可引用事实**。提示词里给材料带
  编号 ``[n]`` 只用于区分材料 —— **成稿正文不写编号**（生成后由
  ``strip_citation_markers`` 统一清掉）。
- 而「按发现时间取最近 8 条外部事件」那批东西没有做过相关性排序
  （``context.builder._evidence_section`` 的注释已承认），它只能当**背景**，
  不能当作证据 —— 不能给它编号，否则模型会把它和真正的证据混为一谈。

所以渲染分成两段，背景段不带编号，并明说不要把编号写进正文。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from xing.context.builder import WritingContext
from xing.schemas.brief import BriefDoc


class EvidenceView(Protocol):
    """渲染只需要这三个字段。

    刻意不绑定到 ``writer.EvidenceLine`` 或 ``context.builder.EvidenceLine``：
    两个类同名不同义（见模块文档），用协议而不是继承，渲染层才不会
    因为某一侧加字段就跟着改。
    """

    @property
    def title(self) -> str: ...

    @property
    def text(self) -> str: ...


class CitableEvidence(Protocol):
    """可引用证据。``index`` 就是正文里的 ``[n]``。"""

    @property
    def index(self) -> int: ...

    @property
    def role(self) -> str: ...

    @property
    def title(self) -> str: ...

    @property
    def body(self) -> str: ...

    @property
    def source(self) -> str: ...


def numbered_evidence(evidence: Sequence[CitableEvidence]) -> str:
    """可引用证据块。

    格式与 ``writer._build_prompt`` 里原来那段**逐字符一致** ——
    ``tests/test_deepen.py::test_writer_puts_numbered_evidence_into_prompt``
    直接断言 ``[1] PRIMARY`` / ``原文："..."`` / URL 三者都在。改格式会让那条
    用例红，而它保护的是「编号可回溯」这件事，不该被顺手改掉。

    ``title[:80]`` / ``body[:400]`` 的截断是刻意的：一条证据的原文可以很长，
    全塞进去会把别的证据挤出预算。截断处不写省略号 —— 模型会把「…」当成
    原文的一部分照抄。
    """
    if not evidence:
        return ""
    lines = ["事实与证据（方括号编号只用于区分材料，不要写进正文；只能使用这些）："]
    for item in evidence:
        lines.append(
            f"[{item.index}] {item.role}《{item.title[:80]}》\n"
            f'    原文："{item.body[:400]}"\n'
            f"    来源：{item.source}"
        )
    return "\n".join(lines)


def background(evidence: Sequence[EvidenceView]) -> str:
    """案例素材块（原「背景材料」）。**不带编号**，并明说不许编号。

    重新定性：这些帖子/自述是**可以当案例讲**的一手素材，不是可以当统计
    引用的证据。旧写法叫「背景材料」又写「不要当作引用来源」，结果模型照用
    里面的数字（950 元/克、20% 损耗、工费 150/3000），事实纪律形同虚设；
    改成「案例素材 + 说清来源类型 + 不许编号」才和实际用法一致。
    """
    if not evidence:
        return ""
    lines = [
        "案例素材（来自社交平台帖子、消费者自述等公开内容；可以当案例和场景用，"
        "说清「有消费者说」「帖子里」这类来源，不要当成机构统计或研究结论；"
        "不要在正文里标注编号）：",
    ]
    for item in evidence:
        lines.append(f"- {item.title}：{item.text}")
    return "\n".join(lines)


def profile_block(context: WritingContext) -> str:
    """「我是谁」那一段。空上下文切成空串，让调用方可以整体跳过。"""
    chunks: list[str] = []
    if context.persona_text:
        chunks.append(context.persona_text)
    if context.profile_text:
        chunks.append("作者档案（写的时候要像这个人写的）：\n" + context.profile_text)
    # 战略排在风格之前：风格是从范文统计出来的习惯，战略是作者亲手写下的
    # 约束。两者冲突时以战略为准，位置也在前面。
    if context.strategy_text:
        chunks.append(context.strategy_text)
    # 风格段紧跟在身份之后：先定「谁在说」，再定「怎么说」，最后才给材料。
    # 放太后面，模型会先按通用语气把句子想好，再拿档案去修 —— 修不出来。
    if context.style:
        chunks.append(context.style)
    if context.diversity_text:
        chunks.append(context.diversity_text)
    if context.pillars:
        chunks.append(
            "常讲的内容线（选题应落在其中一条上）：\n"
            + "\n".join(f"- {p.text.lstrip('- ')}" for p in context.pillars)
        )
    if context.knowledge:
        lines = ["作者自己的材料（可以用它们支撑观点，但它们不是外部事实来源）："]
        for hit in context.knowledge:
            lines.append(f"- {hit.content}")
        chunks.append("\n".join(lines))
    return "\n\n".join(chunks)


def format_brief(brief: BriefDoc) -> str:
    """把 ``BriefDoc`` 渲染成给写作者看的分节清单。

    刻意不用 JSON：JSON 的括号和引号会占掉相当比例的 token，而这里的读者是
    模型不是程序。分节清单在同样长度下信息密度更高，也更不容易被当成
    「要原样输出的模板」。
    """
    lines: list[str] = ["写作简报（这是本轮的唯一依据）："]
    lines.append(f"工作标题：{brief.working_title}")
    lines.append(f"文章任务：{brief.goal}")
    lines.append(f"目标读者：{brief.audience}")
    lines.append(f"读者状态：{brief.audience_state}")
    lines.append(f"切入角度：{brief.angle}")
    lines.append(f"核心论点：{brief.thesis}")
    if brief.keywords:
        lines.append("关键词：" + "、".join(brief.keywords))
    lines.append(f"风格：{brief.style}")
    if brief.cta.strip():
        lines.append(f"行动引导：{brief.cta.strip()}")
    if brief.hook:
        lines.append(f"开头钩子：{brief.hook}")
    if brief.story_beats:
        lines.append("叙事节点：" + "；".join(brief.story_beats))

    lines.append("")
    lines.append(
        "分节大纲（这是论证走向，不是排版编号：按这个顺序推进，不必逐节设小标题，"
        "也不必逐条照搬节标题；相邻两节可以并成一段讲完）："
    )
    for index, section in enumerate(brief.outline, start=1):
        refs = "、".join(f"[{r}]" for r in section.evidence_refs) or "无"
        points = "；".join(section.key_points)
        lines.append(
            f"{index}. {section.heading}\n"
            f"   这一节要解决：{section.purpose}\n"
            f"   要点：{points}\n"
            f"   可用材料：{refs}（正文不要写编号）　目标篇幅：约 {section.est_chars} 字"
        )

    if brief.risks:
        lines.append("")
        lines.append("风险提示（写的时候要避开）：" + "；".join(brief.risks))
    if brief.evidence_gaps:
        lines.append(
            "材料缺口（这些地方没有材料支撑，只能降低确定性或留白，不许编）："
            + "；".join(brief.evidence_gaps)
        )
    return "\n".join(lines)


def outline_for_segment(brief: BriefDoc | None, segments: Sequence[str]) -> str:
    """改一段时给模型的「全局感」。

    只需要知道整篇在讲什么、这一段处在什么位置，**不需要**每节的要点 ——
    给太细，模型会顺手把相邻段的内容也写进来。
    """
    lines: list[str] = []
    if brief is not None:
        lines.append(f"全篇论点：{brief.thesis}")
        lines.append(f"目标读者：{brief.audience}")
    if segments:
        lines.append("全篇段落顺序（只作定位用）：")
        for index, text in enumerate(segments):
            head = text.strip().splitlines()[0] if text.strip() else ""
            lines.append(f"{index}. {head[:40]}")
    return "\n".join(lines)


__all__ = [
    "CitableEvidence",
    "EvidenceView",
    "background",
    "format_brief",
    "numbered_evidence",
    "outline_for_segment",
    "profile_block",
]
