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

from typing import Any

from xing.knowledge.chunker import estimate_tokens

#: 三段合计的 token 上限。约等于两段范文 + 十行判断。
STYLE_TOKENS = 900

#: 置信度低于此值时只给范文。
MIN_CONFIDENCE = 0.4

#: 单段范文的长度上限（字数）。太长会挤掉正文证据，太短学不到节奏。
EXEMPLAR_CHARS = 260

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
    lexicon = fingerprint.get("lexicon") or {}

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
    if para:
        if para <= 80:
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

    words = [item.get("w") for item in (lexicon.get("top") or [])[:6] if item.get("w")]
    if words:
        lines.append("高频词：" + "、".join(words) + "。")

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
    "MIN_CONFIDENCE",
    "STYLE_TOKENS",
    "constraints_of",
    "habits_of",
    "render",
]
