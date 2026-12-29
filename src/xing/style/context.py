"""把风格档案装配成提示词里的三段。

## 为什么是三段，不是一行

原来 ``context.builder._voice_line`` 把整个 jsonb 压成一行
``tone=克制；metrics={'char_count': 5200}`` —— 模型看到的是 Python repr，
它不是约束，是一段背景噪音。三段各司其职：

    习惯    可读的判断（「句子偏短，常用第一人称」），给模型一个整体印象
    硬约束  可执行的禁令（禁用词、少用的句式），违反可以被机检抓到
    范文    真正决定语感的样本。参数教不会语气，模仿可以

## 为什么置信度低时只剩范文

两篇文章算出的「平均 22 字」是噪声伪装成结论：它会诱导模型把每句都写成
22 字。而两段范文不会骗人 —— 它们就是那个人写的。所以置信度 <0.4 时只输出
第三段，宁可少给信息，也不给错信息。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from xing.knowledge.chunker import estimate_tokens

#: 三段合计的 token 上限。约等于两段范文 + 十行判断。
STYLE_TOKENS = 900

#: 置信度低于此值时只给范文。
MIN_CONFIDENCE = 0.4

#: 段落「短」的判定线（平均字数）。低于它，作者习惯一篇里一段只讲一件事，
#: 体裁模板里「80–200 字一段」的要求就该让位（见 ``prompts.formats``）。
SHORT_PARAGRAPH_CHARS = 80

#: 小标题密度低于它，视为「这个作者不写小标题」。
NO_SUBHEAD_DENSITY = 0.1


@dataclass(frozen=True, slots=True)
class VoiceShape:
    """从声音指纹里抽出、能改写体裁形态的几条硬指标。

    只取「段落多长、有没有小标题、句子多长」三件事 —— 体裁规则里有争议的
    恰恰只有这三条；其余（语气、立场）本来就归战略与声音档案管。
    """

    confidence: float = 0.0
    mean_paragraph_chars: float = 0.0
    mean_sentence_chars: float = 0.0
    subheads: float = 0.0

    @property
    def short_paragraphs(self) -> bool:
        return 0 < self.mean_paragraph_chars <= SHORT_PARAGRAPH_CHARS

    @property
    def no_subheads(self) -> bool:
        return self.subheads <= NO_SUBHEAD_DENSITY


def shape_of(
    fingerprint: dict[str, Any] | None, confidence: float = 0.0
) -> VoiceShape | None:
    """没有足够置信度的档案就不下结论：宁可让体裁模板原位生效。"""
    if not fingerprint or fingerprint.get("empty") or confidence < MIN_CONFIDENCE:
        return None
    paragraph = fingerprint.get("paragraph") or {}
    sentence = fingerprint.get("sentence") or {}
    structure = fingerprint.get("structure") or {}
    # 「一句一行」抓下来的稿子会把每行当段落：96.8% 的段只有一句，段均 34.6 ≈
    # 句均 33.5。那个「段长」不是写作节奏，不能拿去改体裁规则或逼模型照写。
    one_line = float(paragraph.get("one_line_share") or 0)
    mean_paragraph = 0.0 if one_line >= 0.8 else float(paragraph.get("mean_chars") or 0)
    return VoiceShape(
        confidence=confidence,
        mean_paragraph_chars=mean_paragraph,
        mean_sentence_chars=float(sentence.get("mean") or 0),
        subheads=float(structure.get("subheads") or 0),
    )

#: 单段范文的长度上限（字数）。太长会挤掉正文证据，太短学不到节奏。
EXEMPLAR_CHARS = 260

#: 写作主链路「风格包」的 token 上限。与旧 ``STYLE_TOKENS``（900，给预览/诊断）
#: 分开：仿写必须看到整篇原文，900 token 装不下任何一篇完整文章。
STYLE_PACK_TOKENS = 6000

#: 单篇范文进 prompt 的字符上限。超过就不选这一篇 —— 仍然不截断，
#: 因为截掉结尾会把作者的收尾习惯一起砍掉，学出来正好反了。
MAX_WORK_CHARS = 4500

#: 范文包最多带几篇。体裁越短，需要的样本越少。
PACK_MAX_WORKS = 3

_PACK_RULE = (
    "【作者原文范文（学写法，不抄内容）】\n"
    "下面是你自己以前写过的完整文章。动笔前先读完，再照着它的写法写：\n"
    "- 学什么：句子长短与换气、段落与换行的节奏、开头怎么起、怎么转折、"
    "怎么举例、怎么收尾、对谁说话、常用哪些词和口头禅。\n"
    "- 不学什么：不得复用范文中的人物、地点、公司、事件、数字、比喻或连续 12 字"
    "以上的表述；范文里的观点和事实不能当成本文的证据，本文的事实只来自证据材料。\n"
    "- 即使本文结论和范文不同，也仍然用这个人的语感来写。"
)

_ROLE_LABEL = {
    "OPENING": "开篇",
    "TRANSITION": "推进",
    "CLOSING": "收尾",
    "TITLE_SET": "标题",
}


def render(
    *,
    fingerprint: dict[str, Any] | None = None,
    rules: dict[str, Any] | None = None,
    exemplars: list[tuple[str, str]] | tuple[tuple[str, str], ...] = (),
    confidence: float = 0.0,
    budget: int = STYLE_TOKENS,
) -> str | None:
    """装配。没有可用的东西时返回 ``None``（调用方据此整段跳过）。"""
    blocks: list[str] = []

    if confidence >= MIN_CONFIDENCE:
        # 统计出来的人话 + 从反馈里归纳出的习惯。两边可能有重叠，按原顺序
        # 去重：先讲度量，再讲「他亲手改出来」的判断。
        habits = habits_of(fingerprint or {})
        for item in (rules or {}).get("habits") or []:
            text = str(item).strip()
            if text and text not in habits:
                habits.append(text)
        if habits:
            blocks.append("【你的表达习惯】\n" + "\n".join(habits[:12]))

    constraints = constraints_of(rules, fingerprint if confidence >= MIN_CONFIDENCE else None)
    if constraints:
        blocks.append("【硬约束】\n" + "\n".join(constraints))

    samples = _exemplar_block(exemplars)
    if samples:
        blocks.append(samples)

    if not blocks:
        return None
    return _fit(blocks, budget)


def habits_of(fingerprint: dict[str, Any]) -> list[str]:
    """把指纹翻成人话。只写「能指导下一句怎么写」的判断，不写原始数值。"""
    if not fingerprint or fingerprint.get("empty"):
        return []

    sentence = fingerprint.get("sentence") or {}
    paragraph = fingerprint.get("paragraph") or {}
    person = fingerprint.get("person") or {}
    punct = fingerprint.get("punct") or {}
    rhythm = fingerprint.get("rhythm") or {}
    rhetoric = fingerprint.get("rhetoric") or {}

    lines: list[str] = []

    mean = float(sentence.get("mean") or 0)
    short_share = float(sentence.get("short_share") or 0)
    long_share = float(sentence.get("long_share") or 0)
    if mean:
        tail = ""
        if short_share >= 0.45:
            tail = "，短句多，常有一句话单独成句"
        elif long_share >= 0.3:
            tail = "，长句多，习惯在一句里把条件讲完"
        lines.append(f"句子平均 {mean:.0f} 字{tail}。")

    jump = float(rhythm.get("jump_rate") or 0)
    if jump >= 0.3:
        lines.append("长短句交替明显，节奏不平。")
    elif jump <= 0.1 and sentence.get("count", 0) and float(sentence.get("sd") or 0) < 6:
        lines.append("句子长度很均匀 —— 这是你的习惯，但注意别让每段读起来一样。")

    para = float(paragraph.get("mean_chars") or 0)
    # 「一句一行」抓下来的稿子会把每行当段落（96.8% 的段只有一句、段均 ≈ 句均）。
    # 不能拿「平均 35 字」当论证式段长，但这恰恰是公众号的排版习惯：多数段落
    # 只有一两句就换行。写稿时要说成「短段、多换行」，否则模型会滑回 150 字
    # 的整屏大段（v12 实测均段 159.5 字）。
    if para and float(paragraph.get("one_line_share") or 0) >= 0.8:
        lines.append(
            f"段落短、多换行：多数段落只写一两句（原文平均约 {para:.0f} 字），一段只说一件事；"
            "不要写成 120 字以上的整屏大段。"
        )
    elif para and para <= 80:
        lines.append(f"段落短（平均 {para:.0f} 字），一段只讲一件事。")
    elif para >= 160:
        lines.append(f"段落较长（平均 {para:.0f} 字），习惯在一段里展开完整论证。")

    first = float(person.get("first") or 0)
    if first >= 0.2:
        lines.append("常用第一人称，敢直接下判断（「我认为」「我看到」）。")
    if float(person.get("second") or 0) >= 0.15:
        lines.append("常直接把读者拉进来（「你会发现」「你可能」）。")

    if float(punct.get("dash") or 0) <= 0.05:
        lines.append("几乎不用破折号。")
    if float(punct.get("quote") or 0) >= 0.1:
        lines.append("常引用别人的原话。")

    contrast = float(rhetoric.get("contrast") or 0)
    if contrast >= 0.15:
        lines.append("常用「不是 A，而是 B」的翻案句式，这是你的标志性写法之一。")
    if float(rhetoric.get("question") or 0) >= 0.1:
        lines.append("会用问句推进，不全是陈述。")

    return lines


def constraints_of(
    rules: dict[str, Any] | None, fingerprint: dict[str, Any] | None = None
) -> list[str]:
    """可执行的禁令。每一条都要能被机检或被审稿人一眼看出违反。"""
    data = rules or {}
    lines: list[str] = []

    banned = [str(w).strip() for w in (data.get("banned") or []) if str(w).strip()]
    if banned:
        lines.append("禁用这些词：" + "、".join(banned[:30]) + "。")

    patterns = [str(p).strip() for p in (data.get("avoid_patterns") or []) if str(p).strip()]
    if patterns:
        lines.append("少用这些句式：" + "；".join(patterns[:6]) + "。")

    tone = str(data.get("tone") or "").strip()
    if tone:
        lines.append(f"语气：{tone}。")

    if fingerprint:
        rhetoric = fingerprint.get("rhetoric") or {}
        if float(rhetoric.get("absolute") or 0) <= 0.02:
            lines.append("少用绝对化表述（一定、必然、从来、根本）。")
        if float(rhetoric.get("contrast") or 0) < 0.05:
            lines.append("「不是 A 而是 B」这类翻案句式每篇不超过一次。")

    return lines


def render_pack(
    *,
    rules: dict[str, Any] | None = None,
    works: list[tuple[str, str, str]] | tuple[tuple[str, str, str], ...] = (),
    budget: int = STYLE_PACK_TOKENS,
    max_works: int = PACK_MAX_WORKS,
) -> str | None:
    """写作主链路的「风格包」：可执行硬约束 + 整篇原文范文。

    与 :func:`render` 的区别是**不给统计数字、不给切片**：
    - ``habits_of(fingerprint)`` 不在这里出现 —— 统计是诊断，不是指令；
    - ``works`` 每项是 ``(title, content_type, 全文)``，要么整篇放进去，要么
      不选；超出单篇字符上限（``MAX_WORK_CHARS``）或预算装不下的整篇跳过，
      绝不截尾。

    约束在前（短），范文在后（长）。范式是先守禁令，再照着原文写。
    没有范文时仍返回约束块；两边都没有返回 ``None``。
    """
    data = rules or {}
    blocks: list[str] = []

    lines: list[str] = []
    banned = [str(w).strip() for w in (data.get("banned") or []) if str(w).strip()]
    if banned:
        lines.append("- 禁用词：" + "、".join(banned[:30]) + "。")
    patterns = [str(p).strip() for p in (data.get("avoid_patterns") or []) if str(p).strip()]
    if patterns:
        lines.append("- 少用这些句式：" + "；".join(patterns[:6]) + "。")
    tone = str(data.get("tone") or "").strip()
    if tone:
        lines.append(f"- 语气：{tone}。")
    habits = [str(h).strip() for h in (data.get("habits") or []) if str(h).strip()]
    if habits:
        lines.append("- 写法：" + "；".join(habits[:8]) + "。")
    if lines:
        blocks.append("【硬约束（必须遵守）】\n" + "\n".join(lines))

    used = _tokens_of_blocks(blocks)
    doc_lines: list[str] = []
    taken = 0
    for title, kind, body in works:
        if taken >= max_works:
            break
        clean = _clean_work(body)
        if not clean or len(clean) > MAX_WORK_CHARS:
            continue
        label = f"〈范文 {taken + 1}"
        if kind and kind != "GENERAL":
            label += f"·{kind}"
        if title:
            label += f"·《{title[:60]}》"
        label += "〉\n" + clean
        cost = estimate_tokens(label)
        if used + cost > budget:
            continue
        doc_lines.append(label)
        used += cost
        taken += 1
    if doc_lines:
        blocks.append(_PACK_RULE + "\n" + "\n\n".join(doc_lines))

    if not blocks:
        return None
    return "\n\n".join(blocks)


def _clean_work(text: str) -> str:
    """保段落结构地清洗全文：只去掉行首尾空白和过多空行，不合并换行。"""
    lines = [" ".join(raw.split()) for raw in str(text or "").replace("\r\n", "\n").split("\n")]
    out: list[str] = []
    for line in lines:
        if line:
            out.append(line)
        elif out and out[-1]:
            out.append("")
    return "\n".join(out).strip()


def _tokens_of_blocks(blocks: list[str]) -> int:
    return sum(estimate_tokens(block) for block in blocks)


def _exemplar_block(exemplars: tuple[tuple[str, str], ...] | list[tuple[str, str]]) -> str | None:
    if not exemplars:
        return None
    lines = [
        "【语感参照】（只学句长、段落节奏和叙事距离；不得复用其中的具体场景、物件、"
        "人物、动作或连续 8 个字以上的表达）"
    ]
    for role, text in exemplars:
        body = " ".join(str(text).split())
        if not body:
            continue
        if len(body) > EXEMPLAR_CHARS:
            body = body[:EXEMPLAR_CHARS].rstrip() + "…"
        lines.append(f"〈{_ROLE_LABEL.get(role, role)}〉{body}")
    return "\n".join(lines) if len(lines) > 1 else None


def _fit(blocks: list[str], budget: int) -> str | None:
    """按顺序装，装不下就丢整段。

    丢「范文」而不是截断它：截断的范文会把作者的长句砍成短句，正好教反了。
    """
    kept: list[str] = []
    used = 0
    for block in blocks:
        cost = estimate_tokens(block)
        if used + cost > budget:
            continue
        kept.append(block)
        used += cost
    return "\n\n".join(kept) if kept else None


__all__ = [
    "EXEMPLAR_CHARS",
    "MAX_WORK_CHARS",
    "MIN_CONFIDENCE",
    "PACK_MAX_WORKS",
    "STYLE_PACK_TOKENS",
    "STYLE_TOKENS",
    "constraints_of",
    "habits_of",
    "render",
    "render_pack",
    "shape_of",
]
