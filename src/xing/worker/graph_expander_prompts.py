"""展开选题域的补采 query 模板与立场 helper（从 graph_expander_support 拆出）。

提示词本身在 ``xing.prompts.expander``；这里只剩与 prompt 无关的纯函数：
阵营缺口、补采 query 模板、立场去重合并。
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from xing.search import squash

if TYPE_CHECKING:
    from xing.worker.graph_expander_types import Stance

#: 舆论的五个阵营。补采按这个全集算缺口 —— 顺序即 prompt 里的枚举顺序。
ALL_CAMPS = ("SUPPORT", "OPPOSE", "CONDITIONAL", "EXPERIENCE", "OBSERVER")

#: 补采只针对「构成一边声音」的四个阵营。
#:
#: OBSERVER（旁观分析）不补：它不是分歧的一方，缺了不影响「两边都有人说话」。
#: 真实跑里为它多花过一轮（2 条 query / 8 篇材料），补回来的立场是
#: 「智能化因数字化未完成而受限」—— 讲的是实体经济，与周报毫无关系。
#: 缺口照实记录在 coverage 里，但不为它花检索预算。
SUPPLEMENT_CAMPS = ("SUPPORT", "OPPOSE", "CONDITIONAL", "EXPERIENCE")

#: 补采 query 模板。补采的目标很窄 —— 已知缺哪个阵营，只需要换一组词再搜一次。
#: 为此再调一次模型规划不划算：一次 plan 实测 4~5 秒，而模板可复现、可测试。
#: 每阵营最多两条，总数由 ``SUPPLEMENT_MAX_QUERIES`` 封顶（检索是并发的，但
#: 材料上限只有 8 篇，问太多等于把每一条都摊薄）。
_SUPPLEMENT_QUERIES: dict[str, tuple[str, ...]] = {
    "SUPPORT": ("{core} 确实有用 效果", "{core} 上线之后 团队"),
    "OPPOSE": ("{core} 问题 反对 踩坑",),
    "CONDITIONAL": ("{core} 前提 有条件 支持但是", "{core} 只要 就愿意"),
    "EXPERIENCE": ("{core} 亲历 体验 我", "{core} 三个月 实际"),
}

SUPPLEMENT_MAX_QUERIES = 3


#: 种子文本自带的字段标签。``_resolve_seed`` 会拼成「方向：…」「事件：…」，
#: 直接按标点切第一段会把标签本身当成核心词，检索出一堆无关的东西。
_SEED_LABEL = re.compile(r"^(方向|事件|摘要|来源)[：:]\s*")


def _seed_core(seed_text: str) -> str:
    """把种子压成能拼进 query 的短核。

    先剥掉「方向：/事件：」标签，再按标点取第一段 —— 不剥标签会把「方向」
    当成核心词（真发生过：query 变成「方向 确实有用 效果」）。

    按标点切而不是硬截 N 字：硬截会把「效率提升，还是新的形式主义」砍成半句，
    检索就退化成字面匹配。
    """
    text = _SEED_LABEL.sub("", seed_text.strip())
    head = re.split(r"[：:，,。；;？?！!\n]", text, maxsplit=1)[0].strip()
    return (head or text)[:40]


def _supplement_queries(seed_text: str, missing: list[str]) -> list[str]:
    """按缺口生成补采 query，零模型调用。

    顺序稳定、可复现、可单测 —— 这是把「规划」换成「查表」的全部理由：
    缺口本来就是一个确定的事实，不值得再花一次 4~5 秒的调用去问模型。
    """
    core = _seed_core(seed_text)
    if not core:
        return []

    out: list[str] = []
    for camp in missing:
        for template in _SUPPLEMENT_QUERIES.get(camp, ()):
            out.append(template.format(core=core))
            if len(out) >= SUPPLEMENT_MAX_QUERIES:
                return out
    return out


def _missing_camps(stances: list[Stance], *, for_supplement: bool = False) -> list[str]:
    """还没出现的阵营，按 ``ALL_CAMPS`` 的顺序。

    由 Python 算，不经模型 —— 「缺哪一类声音」是集合差，不是判断题。

    ``for_supplement=True`` 时只算 ``SUPPLEMENT_CAMPS``：那是**值得为它多跑
    一轮检索**的缺口。OBSERVER 缺了只是「没有旁观评论」，不构成分歧缺一边。
    """
    universe = SUPPLEMENT_CAMPS if for_supplement else ALL_CAMPS
    present = {item.camp for item in stances}
    return [camp for camp in universe if camp not in present]


def _merge_stances(base: list[Stance], extra: list[Stance]) -> tuple[list[Stance], int]:
    """合并两轮立场，按标签去重（忽略空白与大小写）。

    同一句话被两家媒体转述不该算两条立场：那会让立场池看起来更丰富，
    实际只是同一批声音的副本，候选引用它也不会多出切面。
    """
    seen = {squash(item.label).casefold() for item in base}
    merged = list(base)
    duplicates = 0
    for item in extra:
        key = squash(item.label).casefold()
        if key in seen:
            duplicates += 1
            continue
        seen.add(key)
        merged.append(item)
    return merged, duplicates
