"""展开选题域的提示词、模板与立场合并 helper（从 graph_expander_support 拆出）。"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from xing.creative.strategy_config import strategy_contract
from xing.search import squash

if TYPE_CHECKING:
    from xing.worker.graph_expander_types import Stance, _Doc

#: 进立场抽取 prompt 的材料条数。
DOCS_IN_PROMPT = 14
MAX_CHARS_PER_DOC = 500

#: 舆论的五个阵营。补采按这个全集算缺口 —— 顺序即 prompt 里的枚举顺序。
ALL_CAMPS = ("SUPPORT", "OPPOSE", "CONDITIONAL", "EXPERIENCE", "OBSERVER")

#: 补采只针对「构成一边声音」的四个阵营。
#:
#: OBSERVER（旁观分析）不补：它不是分歧的一方，缺了不影响「两边都有人说话」。
#: 真实跑里为它多花过一轮（2 条 query / 8 篇材料），补回来的立场是
#: 「智能化因数字化未完成而受限」—— 讲的是实体经济，与周报毫无关系。
#: 缺口照实记录在 coverage 里，但不为它花检索预算。
SUPPLEMENT_CAMPS = ("SUPPORT", "OPPOSE", "CONDITIONAL", "EXPERIENCE")

SYSTEM_QUERIES = """你是 XING 的舆论检索规划 Agent。给定一个事件或方向，写出用来
采集**公众讨论**的检索需求。你要找的不是事实与背景，而是分歧本身。

硬性要求：
1. 3~5 条 query，每条只查一类声音。
2. 必须包含：至少一条 target=OPPOSE（反对意见、失败案例、质疑），
   至少一条 target=VOICE（亲历者、从业者、当事人的第一人称说法），
   至少一条 target=SEGMENT（某个具体群体的处境，如「中小厂法务」「一线审批员」）。
3. query 要像人在搜索框里输入的话，带主体与场景/时间限定；
   不要用「探讨」「分析」「现状与趋势」这类没有检索价值的词。
4. target 取值：
   DISPUTE   争议焦点（两边在吵什么）
   OPPOSE    反方与失败
   SUPPORT   支持方与成功案例
   VOICE     亲历者/从业者的说法
   SEGMENT   特定受影响群体的处境

只输出 JSON：{"queries": [{"query": "...", "target": "OPPOSE"}]}
不要输出解释、不要 Markdown 代码块。"""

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

SYSTEM_STANCES = """你是 XING 的舆论分析 Agent。你会看到一批带编号的检索材料。
任务：抽出材料里**明确表达出来的立场**。

硬性要求：
1. 只抽材料里真实写着的观点。不推理、不补充、不替材料说话。
2. quote 必须**逐字复制**材料里的原句（连续的一段），不能改写、不能拼接、
   不能翻译、不能只引几个词。
3. label 是这个立场的一句话标签（≤ 20 字），要能和别的立场区分开。
4. camp 取值：SUPPORT（支持）/ OPPOSE（反对）/ CONDITIONAL（有条件同意）/
   EXPERIENCE（亲历者第一人称）/ OBSERVER（旁观分析）。
5. audience 写「谁在什么处境下会这么想」，具体到人群与场景；
   禁止「大众」「网友」「所有人」。
6. 同一篇材料可以抽出多个立场（不同人说的不同话），但不要把一个意思拆成三条。
7. 材料里没有明确立场就给空数组，绝不编。至少给出 3 条，能覆盖两种以上 camp。

只输出 JSON：
{"stances": [{"doc_index": 1, "label": "...", "camp": "OPPOSE",
              "claim": "...", "audience": "...", "quote": "..."}]}
不要输出解释、不要 Markdown 代码块。"""

SYSTEM_STANCES_SUPPLEMENT = """你是 XING 的舆论分析 Agent。这是**补采**的一批材料：
它们是为了补上缺失的某一种声音才去搜的。

硬性要求：
1. 只抽材料里真实写着的观点。不推理、不补充、不替材料说话。
2. quote 必须**逐字复制**材料里的原句（连续的一段），不能改写、不能拼接。
3. 这批材料可能只有一两条能用的立场，甚至一条都没有 —— **这很正常**。
   有多少给多少，绝不为凑数编一条，也绝不把别的阵营硬说成缺失的那一种。
4. label ≤ 20 字；camp 取 SUPPORT / OPPOSE / CONDITIONAL / EXPERIENCE / OBSERVER；
   audience 具体到人群与场景，禁止「大众」「网友」。
5. 如果材料讲的事情与题目无关，就不要从里面抽立场。

只输出 JSON：
{"stances": [{"doc_index": 1, "label": "...", "camp": "CONDITIONAL",
              "claim": "...", "audience": "...", "quote": "..."}]}
没有就给 {"stances": []}。不要输出解释、不要 Markdown 代码块。"""

SYSTEM_CANDIDATES = """你是 XING 的选题 Agent。你会看到一个**立场池**（带编号），
以及一个事件/方向。请基于这些立场生成候选选题。

硬性要求：
1. 每个候选必须写 stance_indexes（至少 1 个），指向它建立在哪些立场上。
   这些立场必须是它真正回应的分歧，不是随便挂一个。
2. 不同候选必须落在**不同的舆论切面**，并且面向**不同的目标人群**。
   禁止同一立场的换皮：如果两个候选引用同一组立场、写给同一群人，它们就是一条。
3. angle 要写清「站在哪一方的判断上、从哪个分歧切进去」。
4. thesis 必须是一句可以被反驳的判断，不要复述标题。
5. audience 具体到人群与处境（如「要给 AI 审批签字的合规负责人」），
   不要写「大众」「企业」。
6. 只能使用立场池里出现过的信息。立场池里没有的数字、机构、时间一律不写。
   why_now 只能基于立场池里的时间线索；没有就写「目前仍在争论」。
7. 不要提出「是什么/为什么重要/怎么做」三段式换皮。

只输出 JSON：
{"candidates": [{"title": "...", "angle": "...", "audience": "...",
                 "thesis": "...", "why_now": "...", "stance_indexes": [1, 3]}]}
不要输出解释、不要 Markdown 代码块。"""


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


def _plan_prompt(seed_text: str) -> str:
    return f"{seed_text}\n\n请给出采集公众讨论的检索需求。"


def _stance_prompt(seed_text: str, stored: list[_Doc]) -> str:
    lines = [seed_text, "", "检索材料："]
    for item in stored[:DOCS_IN_PROMPT]:
        lines.append(
            f"[{item.index}] {item.doc.title[:100]}\n"
            f"    来源：{item.doc.source}\n"
            f"    原文：{squash(item.doc.snippet)[:MAX_CHARS_PER_DOC]}"
        )
    return "\n".join(lines)


def _candidate_prompt(
    seed_text: str,
    count: int,
    stances: list[Stance],
    strategy: dict[str, Any] | None,
) -> str:
    lines = [seed_text, "", "立场池："]
    for index, stance in enumerate(stances, start=1):
        lines.append(
            f"[{index}] {stance.label}（{stance.camp}）\n"
            f"    主张：{stance.claim}\n"
            f"    持有者：{stance.audience}"
        )
    lines.append("")
    lines.append(f"请给出 {count} 个候选选题，每个必须引用上面的立场序号。")
    if strategy:
        contract = strategy_contract(strategy)
        summary = [
            f"定位：{contract.positioning}" if contract.positioning else "",
            f"读者：{contract.audience_primary}" if contract.audience_primary else "",
            "内容方向：" + "、".join(contract.content_directions)
            if contract.content_directions
            else "",
            f"语气：{contract.tone}" if contract.tone else "",
        ]
        if summary:
            lines.append(
                "账号定位（写出符合这个定位的受众与调性）：\n"
                + "\n".join(item for item in summary if item)
            )
    return "\n".join(lines)
