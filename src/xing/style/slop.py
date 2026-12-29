"""Deterministic Chinese AI-style scanner.

This is an editorial hint, not an authorship detector. It looks for a small,
explainable set of template phrases, inflated vocabulary and mechanical
sentence structures so the humanizer Recipe can show what it changed. The
result is a pure function of the input text and this module's rule version.
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from typing import Any

SCHEMA = "slop.v2"

_SENTENCE = re.compile(r"[^。！？!?…\n]*[。！？!?…]+[」』”’）)]*|[^。！？!?…\n]+")
_PARAGRAPH = re.compile(r"\n+")
_BULLET = re.compile(r"^\s*(?:[-*+]\s+|\d+[.、．)]\s+)", re.MULTILINE)
_BOLD = re.compile(r"\*\*[^*\n]{1,80}\*\*")
_DASH = re.compile(r"——|--+")

# (category, human-readable pattern name, weight, compiled matcher)
_RULES: tuple[tuple[str, str, int, re.Pattern[str]], ...] = (
    (
        "filler",
        "空泛铺垫与权威腔",
        4,
        re.compile(
            r"值得注意的是|需要指出的是|需要强调的是|需要说明的是|不可忽视的是|"
            r"不可否认的是|不容忽视的是|需要明确的是|值得一提的是|值得关注的是|"
            r"不难发现|显而易见|众所周知|毋庸置疑|不得不说|不得不承认"
        ),
    ),
    (
        "filler",
        "模板化总结连接语",
        4,
        re.compile(r"综上所述|总而言之|总的来说|由此可见|简而言之|一言以蔽之"),
    ),
    (
        "filler",
        "模板化过渡与推理连接语",
        3,
        re.compile(
            r"这意味着|这说明|这也意味着|换句话说|换言之|简单来说|说白了|"
            r"归根结底|说到底|究其原因|究其根本|从这个角度(?:看|说)|"
            r"从这个意义(?:上|上说)|在这个意义上|在一定程度上|在很大程度上"
        ),
    ),
    (
        "filler",
        "大背景式开场",
        3,
        re.compile(
            r"在当今[^，。！？\n]{0,16}(?:时代|社会|世界)|"
            r"随着[^，。！？\n]{0,28}的(?:发展|普及|兴起|到来|演进|变革)|"
            r"在这个[^，。！？\n]{0,10}(?:时代|社会)|近年来[，,]\s*"
        ),
    ),
    (
        "filler",
        "元话语式设问",
        3,
        re.compile(
            r"你有没有(?:想过|发现|注意到)|你是否(?:曾|也)?(?:想过|发现|注意到)|"
            r"我们不妨(?:先)?(?:看看|想想|来)|接下来(?:，)?我们(?:来)?看|"
            r"下面(?:，)?我们(?:来)?看|先来(?:看|聊)(?:一个|一组|个)|先说结论"
        ),
    ),
    (
        "buzzword",
        "抽象高频大词",
        3,
        re.compile(
            r"赋能|抓手|闭环|生态|维度|重塑|助力|深远影响|重要意义|底层逻辑|"
            r"核心密码|核心要义|深刻变革|全面提升|持续深化|价值最大化|全方位|"
            r"多维度|系统性|浪潮|洪流|新篇章|蓝图|里程碑|双刃剑|冰山一角|"
            r"警钟|必答题|必修课|试金石|压舱石|助推器|新引擎|护城河|"
            r"范式|颗粒度|顶层设计|组合拳|深水区|最后一公里"
        ),
    ),
    (
        "buzzword",
        "官腔万能搭配",
        3,
        re.compile(
            r"有效(?:解决|提升|缓解|推动)|持续(?:发力|深化|优化|创新)|"
            r"全面(?:赋能|升级|提升|推进)|打造[^，。！？\n]{0,12}(?:生态|体系|矩阵|引擎)|"
            r"构建[^，。！？\n]{0,12}(?:体系|闭环|生态|格局)|"
            r"(?:实现|形成|达成)[^，。！？\n]{0,10}(?:闭环|跃迁|共振)|"
            r"按下[^，。！？\n]{0,6}加速键|注入[^，。！？\n]{0,6}(?:动力|活力|新动能)"
        ),
    ),
    (
        "formula",
        "机械对比或递进句式",
        5,
        re.compile(
            r"不是[^，。！？；\n]{1,24}[，]?而是|"
            r"并非[^，。！？；\n]{1,24}[，]?而是|"
            r"不只是[^，。！？；\n]{1,24}[，]?更是|"
            r"不仅[^，。！？；\n]{1,24}[，]?(?:而且|更是|还)|"
            r"与其(?:说)?[^，。！？；\n]{1,24}[，]?不如(?:说)?|"
            r"既是[^，。！？；\n]{1,20}[，]?也是|"
            r"这(?:不仅|不只是)?是[^，。！？；\n]{1,20}[，]?更是"
        ),
    ),
    (
        "formula",
        "金句式判断",
        3,
        re.compile(
            r"真正的[^。！？\n]{0,16}?(?:是|在于|不是)|本质(?:上)?(?:就)?是|"
            r"核心(?:在于|是)|关键在于|最有(?:价值|意义|力量)的[^。！？\n]{0,8}是"
        ),
    ),
    (
        "formula",
        "跨句对仗反转",
        4,
        re.compile(
            r"(?:你|大家|很多人|我们)?以为[^。！？\n]{1,30}[，。；][^。！？\n]{0,6}"
            r"(?:实际上|其实|不过是|只是)|"
            r"(?:从来)?不是[^。！？\n]{1,24}[。；]\s*(?:而)?是|"
            r"并非[^。！？\n]{1,24}[。；]\s*而是"
        ),
    ),
    (
        "emotion",
        "情绪煽动与战争/围猎比喻",
        3,
        re.compile(
            r"围猎|收割|割韭菜|韭菜|接盘侠|组合拳|镰刀|棋盘|棋子|猎物|燃料|"
            r"印钞机|绞肉机|遮羞布|救命稻草|毒药|解药|牌桌|牌局|赌局|修罗场|"
            r"商业机器|暴利机器|大型机器"
        ),
    ),
    (
        "formula",
        "序数枚举分段",
        2,
        re.compile(
            r"第一[，、,][^。\n]{0,60}第二[，、,]|"
            r"其一[，、,][^。\n]{0,60}其二[，、,]|"
            r"一是[，、,][^。\n]{0,60}二是[，、,]|"
            r"首先[，、,][^。\n]{0,80}其次|首先[^。\n]{0,30}[，；]其次|"
            r"其次[^。\n]{0,60}[，、；]最后"
        ),
    ),
    (
        "slogan",
        "口号式或升华式收束",
        4,
        re.compile(
            r"未来已来|未来可期|任重道远|行稳致远|共同迎接|携手(?:并进|共创|同行)|"
            r"新的篇章|新征程|值得每一个人|让我们(?:一起|共同)|"
            r"与(?:君|你|大家|读者)共勉|共勉|"
            r"愿(?:我们|你|每一位|每一个|所有)|"
            r"希望这(?:篇|一|些|段)(?:文章|文字|内容)|"
            r"读完(?:这篇|这篇文章)|欢迎(?:在评论区)?留言|"
            r"真正的[^，。！？\n]{0,12}才(?:刚刚|刚刚才)?开始"
        ),
    ),
    (
        "slogan",
        "模板化收尾小标题",
        4,
        re.compile(
            r"(?m)^\s{0,3}(?:#{1,6}\s*)?(?:结语|总结|写在最后|写在结尾|尾声|"
            r"小结|最后想说|最后再说|收尾)[：:\s]*$"
        ),
    ),
    (
        "rhetorical",
        "空泛设问或反问",
        2,
        re.compile(r"难道|岂不|何尝|何必|又有何|又怎能|不就(?:是|好了)"),
    ),
    (
        "sequence",
        "首先/其次/最后机械分段",
        1,
        re.compile(r"首先|其次|再次|最后"),
    ),
)

def scan(text: str) -> dict[str, Any]:
    """Return deterministic, explainable style signals for Chinese text."""
    body = (text or "").strip()
    if not body:
        return {
            "schema": SCHEMA,
            "score": 0,
            "risk": "LOW",
            "char_count": 0,
            "metrics": _metrics("", [], []),
            "hits": [],
            "suggestions": ["正文为空，跳过风格扫描。"],
        }

    sentences = _sentences(body)
    paragraphs = [part.strip() for part in _PARAGRAPH.split(body) if part.strip()]
    metrics = _metrics(body, sentences, paragraphs)

    hits: list[dict[str, Any]] = []
    for category, label, weight, matcher in _RULES:
        count = len(matcher.findall(body))
        if not count:
            continue
        examples: list[str] = []
        for sentence in sentences:
            if matcher.search(sentence) and sentence not in examples:
                examples.append(sentence[:120])
            if len(examples) == 3:
                break
        hits.append(
            {
                "category": category,
                "pattern": label,
                "count": count,
                "weight": weight,
                "examples": examples,
            }
        )

    closing = _closing_slogan(paragraphs)
    if closing is not None:
        hits.append(closing)

    raw_score = sum(int(hit["count"]) * int(hit["weight"]) for hit in hits)
    if metrics["sequence_count"] >= 3:
        raw_score += 6
    if metrics["bold_count"] >= 6:
        raw_score += 4
    if metrics["bullet_count"] >= 8:
        raw_score += 4
    if (
        metrics["sentence_count"] >= 6
        and metrics["dash_count"] >= 3
        and metrics["dash_count"] / metrics["sentence_count"] >= 0.25
    ):
        raw_score += 4
    raw_score += _uniform_paragraph_penalty(paragraphs)

    score = min(100, int(raw_score))
    if score >= 30:
        risk = "HIGH"
    elif score >= 12:
        risk = "MEDIUM"
    else:
        risk = "LOW"

    hits.sort(key=lambda item: (-int(item["weight"]), -int(item["count"]), str(item["pattern"])))
    return {
        "schema": SCHEMA,
        "score": score,
        "risk": risk,
        "char_count": _chars(body),
        "metrics": metrics,
        "hits": hits,
        "suggestions": _suggestions(hits, metrics, risk),
    }


def _metrics(
    body: str, sentences: Sequence[str], paragraphs: Sequence[str]
) -> dict[str, Any]:
    lengths = [_chars(sentence) for sentence in sentences]
    para_lengths = [_chars(paragraph) for paragraph in paragraphs]
    flags = [line for line in body.splitlines() if _BULLET.match(line)]
    return {
        "paragraph_count": len(paragraphs),
        "sentence_count": len(sentences),
        "avg_sentence_chars": _round(_mean(lengths)),
        "sentence_length_std": _round(_sd(lengths)),
        "short_sentence_ratio": _round(_share(lengths, lambda n: n <= 12)),
        "bullet_count": len(flags),
        "bold_count": len(_BOLD.findall(body)),
        "dash_count": len(_DASH.findall(body)),
        "sequence_count": len(re.findall(r"首先|其次|再次|最后", body)),
        "paragraph_length_cv": _round(_cv(para_lengths)),
    }


def _suggestions(
    hits: Sequence[dict[str, Any]], metrics: dict[str, Any], risk: str
) -> list[str]:
    categories = {str(hit["category"]) for hit in hits}
    patterns = {str(hit["pattern"]) for hit in hits}
    suggestions: list[str] = []
    if "filler" in categories:
        suggestions.append("删除不增加信息的铺垫、总结语和模板化的过渡连接语。")
    if "buzzword" in categories:
        suggestions.append("把抽象大词和官腔搭配换回具体动作、对象、数字或结果。")
    if "formula" in categories:
        suggestions.append("检查机械对比、递进和「真正的……是……」式金句；直接陈述往往更有力。")
    if "slogan" in categories:
        suggestions.append("结尾不要强行升华或喊口号；回到具体事实、判断或行动。")
    if "emotion" in categories:
        suggestions.append("围猎、收割、燃料这类情绪化比喻过密时，读者会感到被牵着愤怒；换成具体的人、金额和动作。")
    if "格言式金句收尾" in patterns:
        suggestions.append("最后两段是格言式金句：把收尾落回具体事实、一笔账或一个未解决的问题。")
    if "rhetorical" in categories:
        suggestions.append("少用反问和设问推进，能直接说的就直接说。")
    if metrics["sequence_count"] >= 3 or "序数枚举分段" in patterns:
        suggestions.append("检查“首先、其次、最后”是否必要；不是操作步骤时改成真实逻辑关系。")
    if metrics["bold_count"] >= 6:
        suggestions.append("减少满屏加粗，让段落本身承担重点。")
    if metrics["bullet_count"] >= 8:
        suggestions.append("连续列表过多时，考虑把相关信息合并成自然段。")
    if (
        metrics["sentence_count"] >= 6
        and metrics["dash_count"] >= 3
        and metrics["dash_count"] / metrics["sentence_count"] >= 0.25
    ):
        suggestions.append("破折号用得偏密，改用逗号、句号或直接断句。")
    if not suggestions and risk == "LOW":
        suggestions.append("未命中固定模式；仍需结合事实、语气和作者样本人工审阅。")
    return suggestions


_CLOSING_SLOGAN = re.compile(
    r"比[^。！？\n]{1,12}(?:值钱|重要|贵)|别让|不要让|才是|不过是|就是|"
    r"从来不是|永远不是|本质上|最[^。！？\n]{1,8}的[^。！？\n]{0,8}[。！？]?$"
)


def _closing_slogan(paragraphs: Sequence[str]) -> dict[str, Any] | None:
    """最后两段里的短格言（<=40 字命中警句句式）。

    只查末尾两段，是因为「清醒比冲动值钱。别让你的恐慌成为燃料。」这类收束
    常常拆成两行；放到全文匹配会把正文里的正常判断误判成金句。
    """
    examples: list[str] = []
    for part in list(paragraphs)[-2:]:
        text = part.strip()
        if not text or _chars(text) > 40:
            continue
        if _CLOSING_SLOGAN.search(text):
            examples.append(text[:120])
    if not examples:
        return None
    return {
        "category": "slogan",
        "pattern": "格言式金句收尾",
        "count": len(examples),
        "weight": 4,
        "examples": examples,
    }


def _uniform_paragraph_penalty(paragraphs: Sequence[str]) -> int:
    lengths = [_chars(part) for part in paragraphs]
    if len(lengths) >= 5 and _cv(lengths) < 0.18:
        return 4
    return 0


def _sentences(text: str) -> list[str]:
    found = [match.group(0).strip() for match in _SENTENCE.finditer(text)]
    return [sentence for sentence in found if _chars(sentence) > 0]


def _chars(text: str) -> int:
    return len(re.sub(r"\s", "", text))


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _sd(values: Sequence[float]) -> float:
    if len(values) < 2:
        return 0.0
    mean = _mean(values)
    return math.sqrt(sum((value - mean) ** 2 for value in values) / len(values))


def _share(values: Sequence[float], predicate: Any) -> float:
    return sum(1 for value in values if predicate(value)) / len(values) if values else 0.0


def _cv(values: Sequence[float]) -> float:
    mean = _mean(values)
    return _sd(values) / mean if mean else 0.0


def _round(value: float) -> float:
    return round(float(value), 3)


__all__ = ["SCHEMA", "scan"]