"""中文分词：给全文检索那一路准备「PG 认得的词」。

**为什么必须自己分词。** PG 内置的 ``simple`` 配置规则是「按非字母数字字符
切开 + 小写化」，它没有中文词典 —— 于是中文只在标点处断开，一个分句成为
一个词元：

    to_tsvector('simple','定价不是成本加成，用户在比较')
    -> '定价不是成本加成':1 '用户在比较':2

搜「定价」命中 0 条，因为库里根本没有这个词元。这不是配置没调好，是词典
缺席 —— 所以补词典的位置只能在应用侧：入库前切好、用空格连起来，``simple``
配置就会像处理英文一样按空格切出独立的词元。

**为什么是 jieba。** 纯 Python，``uv add`` 就能装完，不需要在 PG 镜像里编译
SCWS（那是 ``zhparser`` 的路子，会把这个仓库的部署复杂度抬一个台阶）。
代价是分词在应用进程里做，切分结果进了库就固定下来 —— 换分词器要重算全量
``content_tokens``，与换 embedding 维度同级，都是必须走迁移的事。

**为什么用 ``cut_for_search``。** 它会在长词的边界上额外吐出子词
（「中华人民共和国」→ 中华 / 人民 / 共和国 / 中华人民共和国），检索时命中率
明显高于精确模式。代价是索引变大、长尾噪声多一点 —— 对「召回优先、排序靠
``ts_rank_cd`` 和 RRF 兜」的检索来说，这个交换是划算的。

**停用词只停功能词。** 尤其是**不能**把「不」「没有」「没」当停用词：
「不买你会怎样」里那个「不」是整句话的判断所在，停掉它等于把这句最关键的
信息删了。这里也只停单字里最纯的功能词，双字以上的判断词一律保留。
"""

from __future__ import annotations

import re
from functools import lru_cache

import jieba

#: jieba 首次调用会往 stderr 打「Building prefix dict...」，那是初始化日志，
#: 不是警告。调到 WARNING 让它闭嘴，同时保留真正的异常。
jieba.setLogLevel(30)

#: 纯功能词。只收「去掉之后不改变任何判断」的词 —— 这条标准比「高频」严格，
#: 所以表很短：把「不」「没」「很」这类带语义的词收进来是错的。
_STOPWORDS = frozenset(
    {
        # 中文单字功能词
        "的",
        "了",
        "是",
        "在",
        "和",
        "与",
        "也",
        "就",
        "都",
        "而",
        "及",
        "等",
        "这",
        "那",
        "我",
        "你",
        "他",
        "她",
        "它",
        "们",
        "个",
        "之",
        "其",
        "或",
        "但",
        "又",
        "被",
        "把",
        "让",
        "给",
        "从",
        "到",
        "对",
        "着",
        "过",
        "地",
        "得",
        "很",
        "更",
        "最",
        "还",
        "并",
        "则",
        "若",
        "以",
        "为",
        "于",
        # 中文多字功能词
        "一个",
        "这个",
        "那个",
        "我们",
        "你们",
        "他们",
        "什么",
        "怎么",
        "因为",
        "所以",
        "但是",
        "如果",
        "虽然",
        "然后",
        "而且",
        "以及",
        "或者",
        "还是",
        "就是",
        "可以",
        "已经",
        "现在",
        "自己",
        "这些",
        "那些",
        "这样",
        "那样",
        # 英文功能词（文档里混英文是常态）
        "the",
        "a",
        "an",
        "and",
        "or",
        "of",
        "to",
        "in",
        "is",
        "are",
        "was",
        "were",
        "for",
        "on",
        "with",
        "as",
        "by",
        "at",
        "be",
        "this",
        "that",
        "it",
        "its",
        "from",
        "not",
        "no",
        "but",
        "if",
        "then",
        "than",
        "so",
    }
)

#: 一个 token 里必须含至少一个「文字或数字」字符，否则它是标点。
_MEANINGFUL = re.compile(r"[\w]", re.UNICODE)

#: 查询侧最多取多少个词。用户可能把一整段粘进搜索框；``to_tsquery`` 的
#: 表达式长度是有限度的，而且 OR 几十个词的结果没有排序意义。
MAX_QUERY_TOKENS = 12


def _keep(token: str) -> bool:
    stripped = token.strip()
    if not stripped or stripped in _STOPWORDS:
        return False
    return bool(_MEANINGFUL.search(stripped))


@lru_cache(maxsize=1)
def _warm_up() -> bool:
    """把词典加载提前到第一次真实调用之前。

    jieba 的词典是懒加载的：第一句要等约一秒。查询路径上一秒的延迟用户是
    能感觉到的，所以这里在导入后主动踩一脚，让延迟发生在「模块第一次被用到」
    而不是「用户第一次搜索」。返回 True 只是为了让 ``lru_cache`` 有东西可缓存。
    """
    jieba.initialize()
    return True


def tokens_of(text: str) -> list[str]:
    """切词。搜索引擎模式 + 过滤功能词。

    保留单字实义词（「买」「卖」「贵」），它们在这个领域里是判断词，不是噪声。
    """
    _warm_up()
    if not text or not text.strip():
        return []
    return [token for token in jieba.cut_for_search(text) if _keep(token)]


_IDIOM_TAGS = frozenset({"i", "l"})
_IDIOM_MIN = 3
_IDIOM_MAX = 8


@lru_cache(maxsize=1)
def _idiom_table() -> dict[int, frozenset[str]]:
    """按长度分组的成语/习用语词表。

    为什么不用 ``posseg.cut`` 直接扫全文：它每千字约 0.15 秒，一次重算
    20 篇 × 12000 字要几十秒。这里只在首次调用时把 jieba 词典里
    ``i``（成语）/``l``（习用语）的词取出来，之后用定长滑窗做集合查询，
    12000 字约 10 毫秒。

    代价是只认词典里的词，新造的四字短语不算。这是有意的：宁可少认，
    也不要把任意四个连续汉字都算成成语 —— 那个指标会恒等于 1，等于没有。
    """
    import jieba.posseg as pseg

    pseg.dt.initialize()
    by_len: dict[int, set[str]] = {}
    for word, tag in pseg.dt.word_tag_tab.items():
        if tag not in _IDIOM_TAGS:
            continue
        if not (_IDIOM_MIN <= len(word) <= _IDIOM_MAX):
            continue
        if not all("\u4e00" <= ch <= "\u9fa5" for ch in word):
            continue
        by_len.setdefault(len(word), set()).add(word)
    return {length: frozenset(words) for length, words in by_len.items()}


def idiom_dict_version() -> str:
    """成语词表口径。``measure._meta`` 用它锁版本，跨版本不比较。"""
    return f"jieba-{jieba.__version__}:i,l"


def idioms_of(text: str) -> list[str]:
    """找出文本里的成语/习用语。重叠时优先长的，再按从左到右。"""
    if not text:
        return []
    table = _idiom_table()
    hits: list[tuple[int, str]] = []
    for length, words in table.items():
        if length > len(text):
            continue
        for index in range(len(text) - length + 1):
            chunk = text[index : index + length]
            if chunk in words:
                hits.append((index, chunk))

    # 最长优先，其次靠左；已被更长词占用的位置不再重复计数。
    hits.sort(key=lambda item: (-len(item[1]), item[0]))
    occupied = [False] * len(text)
    picked: list[str] = []
    for index, word in hits:
        end = index + len(word)
        if any(occupied[index:end]):
            continue
        for pos in range(index, end):
            occupied[pos] = True
        picked.append(word)
    return picked


def tsv_source(text: str) -> str:
    """入库侧：切好的词用空格连起来，交给 ``to_tsvector('simple', ...)``。

    返回空串是合法的：整篇都是标点或功能词时，这一块的 ``tsv`` 为空 —— 它
    确实没有任何可检索的词，比塞一堆噪声词诚实。
    """
    return " ".join(tokens_of(text))


def to_tsquery(text: str) -> str | None:
    """查询侧：把用户输入变成 ``to_tsquery`` 的表达式，词间用 OR。

    为什么是 OR 不是 AND：``cut_for_search`` 会把「定价策略」切成
    「定价 / 策略」，而文档里可能是「定价不是成本加成」—— 一个 AND 就让
    这条完全合理的查询命中 0 条。OR 保证召回，精确性交给 ``ts_rank_cd``
    和 RRF 排序。这是检索里典型的「召回优先」取舍。

    返回 ``None`` 表示这个词里没有可检索的内容（全是停用词或标点）。
    调用方必须把 ``None`` 传成 SQL NULL（``tsv @@ NULL`` 为 NULL，自然不命中），
    而不是空串 —— ``to_tsquery('simple','')`` 会直接报语法错误。
    """
    picked = tokens_of(text)[:MAX_QUERY_TOKENS]
    if not picked:
        return None
    # 每个 token 都已经过 ``_keep``：只含文字/数字，不含 tsquery 的运算符
    # （``&`` ``|`` ``!`` ``(`` ``:``）。所以直接拼接是安全的，不需要转义。
    return " | ".join(picked)


__all__ = [
    "MAX_QUERY_TOKENS",
    "idiom_dict_version",
    "idioms_of",
    "tokens_of",
    "to_tsquery",
    "tsv_source",
]
