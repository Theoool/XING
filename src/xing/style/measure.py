"""中文风格指纹：30 个可复现的指标。

## 为什么不用 pystylometry

它的主力指标（Burrows' Delta / Zeta）建立在英文功能词频上：没有等价的中文
功能词集，分词一换，Delta 就换一个值。而「风格漂移」如果测的是分词器版本，
这个功能就不该存在。所以这里全部用**字符级与标点级**的量：它们不依赖任何
词典，换分词器也不变。

## 确定性契约

``analyze(text)`` 必须是 ``(text, version)`` 的纯函数。同一段文字今天和明年
必须得到同一份指纹，否则「和三个月前的自己比」这件事永远不成立。所以：

- 不调用模型；
- 不读配置；
- 不用随机数；
- ``_meta`` 里记下归一化与分词口径，跨版本不互相比较。

## 为什么句子边界不用 jieba

jieba 能在词边界上帮忙，但句子边界靠标点就够，而且更稳：模型写的中文里
``。！？`` 几乎总是句末。唯一要处理的是「」” 这类紧跟其后的收尾引号 ——
把它们留在上一句里，不要把一句拆成两句。
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from typing import Any

from xing.knowledge.tokenize import idiom_dict_version, idioms_of, tokens_of

#: 指纹格式版本。改任何指标口径都要 +1；旧版本指纹不参与比较。
SCHEMA = "fp.v2"

#: 归一化口径版本：fp.v2 起，没有分段信息的导入稿按句子聚合成伪段落。
NORMALIZER = "v2"

#: 句子切分：以句末标点为界，连带把紧跟的收尾引号/括号吞进上一句。
_SENTENCE = re.compile(r"[^。！？!?…\n]*[。！？!?…]+[」』”’）)]*|[^。！？!?…\n]+")

#: 段落切分：一个或多个换行都算分段。
#:
#: 中文长文常见两种写法：``\n\n`` 空行分段，或每段一行 ``\n``。只认空行会
#: 把「每段一行」的整篇算成一段，段长与每段句数全部失真 —— 而这是导入稿里
#: 最常见的一种。多行折行会被多算一段，代价远小于整篇塌成一段。
_PARAGRAPH = re.compile(r"\n+")

#: 没有换行的长文按句子聚合的伪段落上限；超过它说明分段信息不可信。
_PARA_BLOCK_LIMIT = 400

#: 伪段落的目标长度（字）。
_PSEUDO_PARA_CHARS = 110

#: 单独成行的小标题（markdown 或「一、」这类人工编号）。
_HEADING = re.compile(r"^\s*(#{1,6}\s+|\d+[、.．]\s*|[-*]\s+|>\s*)")

_DIGIT = re.compile(r"\d")

#: 判断词与语气词表。只收**在中文里指向明确**的词，宁可少收：
#: 收错一个词会让整篇的「绝对化」指标虚高，而虚高的指标比缺失更难发现。
_HEDGE = ("可能", "大概", "也许", "或许", "似乎", "差不多", "应该是", "一般来说", "通常")
_ABSOLUTE = ("一定", "必然", "肯定", "绝对", "从来", "永远", "根本", "毫无疑问", "无一例外")
_CONTRAST = (
    re.compile(r"不是[^，。；]{1,20}[，]?而是"),
    re.compile(r"并非[^，。；]{1,20}[，]?而是"),
    re.compile(r"与其[^，。；]{1,20}不如"),
    re.compile(r"表面[上]?[^，。；]{0,10}其实"),
    re.compile(r"反而"),
)
_IMPERATIVE = re.compile(r"^\s*(别|不要|请|记住|想想|试试|去看|来做|先|千万)")
_FIRST = re.compile(r"(我们|咱们|我)")
_SECOND = re.compile(r"(你们|你|大家)")
_RHETORICAL = re.compile(r"(难道|岂不|不就是|何尝|何必)|[^？]{6,}不[^？]{0,4}吗[？?]")

_SHORT = 12
_LONG = 35


def analyze(text: str) -> dict[str, Any]:
    """算出整篇的指纹。正文为空时返回空指纹（而不是零值指纹）。

    空正文返回零值会污染聚合：一篇空稿会让「平均句长」变成 0，而不是
    「这一篇没有贡献」。所以空输入返回 ``{"schema": SCHEMA, "empty": True}``，
    调用方据此跳过。
    """
    body = (text or "").strip()
    if not body:
        return {"schema": SCHEMA, "empty": True, "_meta": _meta()}

    paragraphs = _paragraphs(body)
    sentences = _sentences(body)
    if not sentences:
        return {"schema": SCHEMA, "empty": True, "_meta": _meta()}

    lengths = [_chars(s) for s in sentences]
    sentence = {
        "count": len(sentences),
        "mean": _round(_mean(lengths)),
        "median": _round(_median(lengths)),
        "sd": _round(_sd(lengths)),
        "short_share": _round(_share(lengths, lambda n: n <= _SHORT)),
        "long_share": _round(_share(lengths, lambda n: n >= _LONG)),
        "run_max": _longest_run(lengths),
    }

    para_lengths = [_chars(p) for p in paragraphs] or [len(body)]
    per_para = [len(_sentences(p)) for p in paragraphs] or [len(sentences)]
    paragraph = {
        "count": len(paragraphs),
        "mean_chars": _round(_mean(para_lengths)),
        "sd": _round(_sd(para_lengths)),
        "sentences_per_para": _round(_mean(per_para)),
        "one_line_share": _round(_share(per_para, lambda n: n == 1)),
        "short_para_share": _round(_share(para_lengths, lambda n: n <= 40)),
    }

    tokens = tokens_of(body)
    lower = [t.lower() for t in tokens]
    counts = _counts(lower)
    lexicon = {
        "ttr": _round(len(set(lower)) / len(lower)) if lower else 0.0,
        "hapax": _round(_share(list(counts.values()), lambda n: n == 1)) if counts else 0.0,
        "idiom_rate": _round(len(idioms_of(body)) / max(1, len(sentences))),
        "top": [{"w": word, "n": n} for word, n in counts.most_common(20)],
    }

    # 人称按**句子占比**算，不按词频。jieba 的分词结果里「我」是停用词（它对
    # 检索没用），拿 token 统计会恒等于 0；而「多少句用了第一人称」这个口径
    # 既可解释，也不受分词器影响。
    first = sum(1 for s in sentences if _FIRST.search(s))
    second = sum(1 for s in sentences if _SECOND.search(s))
    person = {
        "first": _round(first / len(sentences)),
        "second": _round(second / len(sentences)),
    }

    n_sent = len(sentences)
    rhetoric = {
        "question": _round(sum(1 for s in sentences if _is_question(s)) / n_sent),
        "rhetorical": _round(sum(1 for s in sentences if _RHETORICAL.search(s)) / n_sent),
        "contrast": _round(
            sum(1 for s in sentences if any(p.search(s) for p in _CONTRAST)) / n_sent
        ),
        "hedge": _round(sum(s.count(w) for s in sentences for w in _HEDGE) / n_sent),
        "absolute": _round(sum(s.count(w) for s in sentences for w in _ABSOLUTE) / n_sent),
        "imperative": _round(sum(1 for s in sentences if _IMPERATIVE.search(s)) / n_sent),
    }

    punct = {
        "comma_per_sentence": _round(body.count("，") / n_sent),
        "colon": _round(body.count("：") / n_sent),
        "dash": _round((body.count("——") + body.count("—")) / n_sent),
        "quote": _round((body.count("“") + body.count("「")) / n_sent),
        "ellipsis": _round(body.count("…") / n_sent),
    }

    structure = {
        "subheads": len(_HEADING.findall(body)) or 0,
        "opening": _opening_kind(sentences[0]),
        "closing": _closing_kind(sentences[-1]),
    }

    rhythm = {
        "jump_rate": _round(_jump_rate(lengths)),
        "para_open_len": _round(
            _mean([_chars(_sentences(p)[0]) for p in paragraphs if _sentences(p)])
        ),
    }

    return {
        "schema": SCHEMA,
        "chars": _chars(body),
        "sentence": sentence,
        "paragraph": paragraph,
        "lexicon": lexicon,
        "person": person,
        "rhetoric": rhetoric,
        "punct": punct,
        "structure": structure,
        "rhythm": rhythm,
        "_meta": _meta(),
    }


def vector(fingerprint: dict[str, Any] | None) -> dict[str, float]:
    """把指纹压成「指标名 → 数值」的扁平表，用于比较。

    只收数值。``lexicon.top`` / ``structure.opening`` 这类枚举与词表不参与
    距离计算：词的集合差异反映的是题材，不是语气。

    ``sentence.count`` / ``paragraph.count`` 也排除：它们衡量的是**篇幅**，
    不是写法。一篇 3000 字的短稿跟一组 6000 字的范文比，句数天然差一倍；
    把篇幅算进风格距离，会让「写短了」被判成「不像自己」。
    """
    if not fingerprint or fingerprint.get("empty"):
        return {}
    _NOT_STYLE = {"sentence.count", "paragraph.count"}
    flat: dict[str, float] = {}
    for group, values in fingerprint.items():
        if group in ("schema", "_meta", "chars", "empty") or not isinstance(values, dict):
            continue
        for name, value in values.items():
            key = f"{group}.{name}"
            if key in _NOT_STYLE or isinstance(value, bool):
                continue
            if isinstance(value, int | float):
                flat[key] = float(value)
    return flat


def distance(left: dict[str, Any] | None, right: dict[str, Any] | None) -> float:
    """两个指纹的距离，0 表示完全一致。

    用对称相对差：``|a-b| / (均值 + 0.05)``。为什么不用欧氏距离：各指标量纲
    差两个数量级（句长 20 对词性比率 0.05），不归一化的话距离完全由句长决定。
    加 0.05 是防止「两个都接近 0 的比率」把分母压成 0 —— 那会让 0.02 与 0.00
    的距离等于 1.0，而它们在语义上几乎没有区别。

    结果是**同一作者内部的相对量**，不要跨作者、跨语言解释。
    """
    left_v = vector(left)
    right_v = vector(right)
    shared = sorted(set(left_v) & set(right_v))
    if not shared:
        return 1.0
    total = 0.0
    for key in shared:
        a, b = left_v[key], right_v[key]
        total += abs(a - b) / (0.5 * (abs(a) + abs(b)) + 0.05)
    return round(total / len(shared), 6)


def aggregate(fingerprints: list[dict[str, Any]]) -> dict[str, Any]:
    """多篇合成一份：每个数值指标取中位数。

    为什么是中位数不是均值：作者偶尔写一篇口语稿或一篇公文，均值会被拉走，
    中位数不会。而风格要描述的是「通常怎么写字」，不是「平均水平」。
    """
    usable = [f for f in fingerprints if f and not f.get("empty")]
    if not usable:
        return {"schema": SCHEMA, "empty": True, "_meta": _meta()}

    merged: dict[str, Any] = {"schema": SCHEMA, "chars": 0}
    groups: dict[str, dict[str, list[float]]] = {}
    for fp in usable:
        merged["chars"] = int(merged.get("chars") or 0) + int(fp.get("chars") or 0)
        for group, values in fp.items():
            if group in ("schema", "_meta", "chars", "empty") or not isinstance(values, dict):
                continue
            for name, value in values.items():
                if isinstance(value, int | float) and not isinstance(value, bool):
                    groups.setdefault(group, {}).setdefault(name, []).append(float(value))

    for group, values in groups.items():
        merged[group] = {name: _round(_median(nums)) for name, nums in values.items()}

    # 高频词按语料合并：每篇只存了 top20，但把各篇的计数相加仍比「取最后一篇」
    # 更能代表这个人的常用词。结构标签是枚举，取最后一份即可。
    word_counts: dict[str, int] = {}
    for fp in usable:
        for item in (fp.get("lexicon") or {}).get("top") or []:
            word = str(item.get("w") or "").strip()
            if word:
                word_counts[word] = word_counts.get(word, 0) + int(item.get("n") or 0)
    if word_counts:
        merged.setdefault("lexicon", {})["top"] = [
            {"w": word, "n": count}
            for word, count in sorted(
                word_counts.items(), key=lambda pair: (-pair[1], pair[0])
            )[:20]
        ]

    last = usable[-1]
    for group, key in (("structure", "opening"), ("structure", "closing")):
        value = (last.get(group) or {}).get(key)
        if value is not None:
            merged.setdefault(group, {})[key] = value

    merged["_meta"] = _meta()
    return merged


def _meta() -> dict[str, str]:
    return {
        "normalizer": NORMALIZER,
        "segmenter": "jieba",
        "idiom_dict": idiom_dict_version(),
        "schema": SCHEMA,
    }


def _paragraphs(text: str) -> list[str]:
    parts = [p.strip() for p in _PARAGRAPH.split(text)]
    kept = []
    for part in parts:
        if not part:
            continue
        # 只有小标题、没有正文的段落不计入「段落长度」：它会让「平均段长」塌下来。
        lines = [ln for ln in part.splitlines() if ln.strip() and not _HEADING.match(ln)]
        if lines:
            kept.append("\n".join(lines))
    sentences = _sentences(text)
    # 导入的纯文本常常整篇没有一个换行（粘进来的一整块）。照字面算会得到
    # 「平均段长 1300 字」这种假指标，反过来要求模型写超长段落。此时按句子
    # 聚成 ~110 字的伪段落再量 —— 量的是节奏，不冒充作者的真实分段。
    if len(sentences) >= 4 and (
        len(kept) <= 1 or _mean([_chars(part) for part in kept]) > _PARA_BLOCK_LIMIT
    ):
        return _pseudo_paragraphs(sentences)
    return kept


def _pseudo_paragraphs(sentences: list[str]) -> list[str]:
    """没有分段信息时的兜底：句子累积到 ~110 字切一段。"""
    out: list[str] = []
    buf: list[str] = []
    used = 0
    for sentence in sentences:
        buf.append(sentence)
        used += _chars(sentence)
        if used >= _PSEUDO_PARA_CHARS:
            out.append("".join(buf))
            buf = []
            used = 0
    if buf:
        out.append("".join(buf))
    return out


def _sentences(text: str) -> list[str]:
    found = [m.group(0).strip() for m in _SENTENCE.finditer(text)]
    return [s for s in found if _chars(s) > 0]


def _chars(text: str) -> int:
    return len(re.sub(r"\s", "", text))


def _mean(nums: Sequence[float]) -> float:
    return sum(nums) / len(nums) if nums else 0.0


def _median(nums: Sequence[float]) -> float:
    if not nums:
        return 0.0
    ordered = sorted(nums)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2


def _sd(nums: Sequence[float]) -> float:
    if len(nums) < 2:
        return 0.0
    mean = _mean(nums)
    return math.sqrt(sum((n - mean) ** 2 for n in nums) / (len(nums) - 1))


def _share(nums: Sequence[float], predicate: Any) -> float:
    return sum(1 for n in nums if predicate(n)) / len(nums) if nums else 0.0


def _longest_run(lengths: list[int]) -> int:
    """最长「节奏匀速」段：连续若干句长度几乎相同（±3 字）。

    这是 AI 腔最稳定的信号之一：人会忽然塞一句极短的判断，机器倾向于
    每句都写得差不多长。
    """
    best = 1
    run = 1
    for prev, cur in zip(lengths, lengths[1:], strict=False):
        if abs(cur - prev) <= 3:
            run += 1
            best = max(best, run)
        else:
            run = 1
    return best


def _jump_rate(lengths: list[int]) -> float:
    """相邻句长跳变率：落差 ≥10 字的比例。短长交替越明显，这个值越高。"""
    if len(lengths) < 2:
        return 0.0
    jumps = sum(1 for a, b in zip(lengths, lengths[1:], strict=False) if abs(a - b) >= 10)
    return jumps / (len(lengths) - 1)


def _is_question(sentence: str) -> bool:
    """问句：句末问号，且已经剥掉紧跟的收尾引号。

    不靠「吗/呢」判断 —— 那会把「他说他不会来呢。」算成问句。
    """
    tail = sentence.rstrip(" \t」』”’）)")
    return tail.endswith(("？", "?"))


def _opening_kind(sentence: str) -> str:
    """开头类型。只看可判定的特征，判不出就 ``OTHER`` —— 猜错了比不判更糟。"""
    if _DIGIT.search(sentence[:40]):
        return "DATA"
    if sentence.rstrip("」』”’） ").endswith(("？", "?")):
        return "QUESTION"
    if re.search(r"(我|我们|上周|去年|那天|记得)", sentence[:30]):
        return "SCENE"
    if re.search(r"(其实|本质上|真正的|问题在于|不是)", sentence[:30]):
        return "JUDGMENT"
    return "OTHER"


def _closing_kind(sentence: str) -> str:
    if re.search(r"(所以|因此|最终|说到底|归根结底)", sentence[:30]):
        return "CLOSURE"
    if re.search(r"(你|大家|不妨|试试|下次)", sentence[:30]):
        return "CALL"
    if sentence.rstrip("」』”’） ").endswith(("？", "?")):
        return "OPEN"
    return "OTHER"


def _counts(tokens: list[str]) -> Any:
    from collections import Counter

    return Counter(tokens)


def _round(value: float) -> float:
    """保留三位小数：够区分，又不会让 jsonb 里塞满浮点尾巴。"""
    return round(float(value), 3)


__all__ = ["NORMALIZER", "SCHEMA", "aggregate", "analyze", "distance", "vector"]
