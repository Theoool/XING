"""提示词拼装：可组合性、结构化优先、以及「哪些材料能编号」。

这三件事都属于「错了不会报错，只会让成稿悄悄变差」，所以必须有用例钉住：

1. **空段必须整段跳过**。拼装器如果给空块留一个新行，提示词里就会出现
   只有标题没有内容的段落（「风险提示（写的时候要避开）：」后面跟着空白）。
   模型面对这种残句会自己补全 —— 补出来的风险提示是它编的。
2. **结构化简报优先于纯文本要求**。两者同时存在时，``outline`` 里的分节
   约束会被一段散文要求覆盖，模型重新发明结构，用户改过的简报等于白改。
3. **背景材料不许编号**。编号是「可回溯」的唯一抓手：正文里的 ``[3]`` 必须能
   落到具体一条 ``topic_events``。「按时间取最近 8 条」没有相关性排序，
   给它编号，模型就会写出指向不存在事件的引用，而审核查不出来。
"""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

from xing.content.evidence import EvidenceLine
from xing.context.builder import EvidenceLine as BackgroundLine
from xing.context.builder import PillarLine, WritingContext
from xing.llm.stub import synthesize
from xing.prompts import blocks, compose, render
from xing.schemas.brief import BriefDoc, BriefDocDraft
from xing.worker.graph_writer_support import _build_prompt


def _brief() -> BriefDoc:
    # 用草稿契约合成：title_options 要求 8~12 条，落库文档允许更少。
    schema = BriefDocDraft.model_json_schema()
    doc = BriefDoc.model_validate(synthesize(schema, schema.get("$defs") or {}))
    for section in doc.outline:
        section.evidence_refs = [1]
    return doc


def _citable(index: int = 1) -> EvidenceLine:
    return EvidenceLine(
        index=index,
        event_id=uuid4(),
        role="PRIMARY",
        title="某厂发布新模型",
        body="原文片段",
        source="https://example.test/a",
    )


def _context(*, knowledge: bool = True) -> WritingContext:
    hits = (SimpleNamespace(content="我们内部实测：推理成本下降 43%。"),) if knowledge else ()
    return WritingContext(
        profile_text="我是做 AI 基础设施的。",
        pillars=(PillarLine("算力", None, 0.5, "- 算力与成本"),),
        knowledge=hits,
        evidence=(
            BackgroundLine(
                "某厂获融资", "B 轮 2 亿", "https://b.test", "MEDIA", None, "某厂获融资：B 轮 2 亿"
            ),
        ),
        budget=4600,
        used_tokens=120,
        dropped={"knowledge": 0},
    )


# --- 1. 空段跳过 -----------------------------------------------------------


def test_empty_parts_are_skipped_not_left_as_empty_headings():
    """四个 role 的空拼装都不能留下「标题 + 空内容」。"""
    for system in (
        compose.article_system(),
        compose.brief_system(),
        compose.segment_system(),
        compose.chat_system(),
    ):
        assert system.strip()
        assert "\n\n\n" not in system, "连续空行说明某个块是空串却被拼进去了"


def test_article_system_is_a_short_contract_not_a_chapter_list():
    """成稿 prompt v3：保留优先级、事实纪律、作者声音与输出边界。

    旧版十一章长清单（六种结构 / 传播价值 / 情感共鸣）被删掉 —— 它们把模型
    推成「每段都深刻、结尾都升华」的平均数。这里钉住新契约，防止有人把清单
    又加回来。
    """
    system = compose.article_system()
    for marker in ("【优先级】", "【事实纪律", "【把它写成人写的】", "【作者的声音】", "【输出】"):
        assert marker in system
    for dropped in ("六种文章结构", "传播价值", "情感共鸣", "六、事实与证据管理"):
        assert dropped not in system
    assert len(system) < 2500, "成稿 system 又变长了：约束要短才有人看"


def test_revise_system_shares_fact_and_voice_rules():
    revise = compose.revise_system()
    assert "【事实纪律" in revise
    assert "【作者的声音】" in revise
    assert "只输出改写后的完整正文" in revise
    assert "【怎么改】" in revise


def test_segment_system_drops_article_only_rules():
    """改一段不能带「六种文章结构」「标题钩子」—— 否则会把一段写成一篇。"""
    segment = compose.segment_system()
    assert blocks.STRUCTURE_RULES not in segment
    assert blocks.TITLE_AND_HOOK not in segment
    assert blocks.FACT_DISCIPLINE in segment


def test_compose_segment_states_position_and_bounds():
    """``(system, prompt)`` 的顺序与 ``call_model(system=, prompt=)`` 一致。

    ``position`` 是 0 基（与 ``segments`` 的下标对齐），提示词里转成 1 基显示 ——
    对模型说「第 0 段」它会把编号当数据。
    """
    system, prompt = compose.compose_segment(
        position=2,
        total=5,
        target_text="## 小标题\n这一段原来的内容。",
        instruction="写得更口语一点",
        brief=_brief(),
        segments=("开头", "中间", "结尾"),
    )
    assert "你是" in system
    assert "第 3 / 5 段" in prompt
    assert "写得更口语一点" in prompt
    # 原文必须完整出现，否则模型会「重写」而不是「改」
    assert "这一段原来的内容。" in prompt


# --- 2. 结构化简报优先 -----------------------------------------------------


def test_brief_doc_wins_over_plain_text_brief():
    prompt = _build_prompt(
        title="标题",
        content_type="ARTICLE",
        brief="这段纯文本要求应该被忽略",
        research=None,
        evidence=[],
        brief_doc=_brief(),
    )
    assert "写作简报（这是本轮的唯一依据）" in prompt
    assert "分节大纲" in prompt
    assert "这段纯文本要求应该被忽略" not in prompt
    assert "要求：\n" not in prompt


def test_plain_text_brief_still_used_when_no_brief_doc():
    """没有简报时退回旧路径，且格式一字不改（有测试按这个格式断言）。"""
    prompt = _build_prompt(
        title="标题",
        content_type="ARTICLE",
        brief="就按这个写",
        research=None,
        evidence=[],
    )
    assert "要求：\n就按这个写\n" in prompt


# --- 3. 编号纪律 -----------------------------------------------------------


def test_background_material_is_never_numbered():
    """背景材料写成列表项，不出现 ``[n]``。"""
    block = render.background(_context().evidence)
    assert "背景材料" in block
    assert "不要在正文里标注编号" in block
    assert "[1]" not in block


def test_prompt_keeps_numbers_only_for_citable_evidence():
    prompt = _build_prompt(
        title="标题",
        content_type="ARTICLE",
        brief="要求",
        research=None,
        evidence=[_citable(1), _citable(2)],
        context=_context(),
    )
    # 可引用证据：编号 + 原文 + 来源，三者都在
    assert "[1] PRIMARY《某厂发布新模型》" in prompt
    assert '原文："原文片段"' in prompt
    assert "[2] PRIMARY" in prompt
    # 背景材料在后面，且整段没有编号
    tail = prompt.split("背景材料")[1]
    assert "[3]" not in tail and "[1]" not in tail


def test_background_comes_after_citable_evidence():
    """顺序：编号证据在前、背景在后。反了会让模型先读无编号材料再看到编号规则。"""
    prompt = _build_prompt(
        title="标题",
        content_type="ARTICLE",
        brief="要求",
        research=None,
        evidence=[_citable(1)],
        context=_context(),
    )
    assert prompt.index("事实与证据") < prompt.index("背景材料")


# --- 4. 上下文注入 ---------------------------------------------------------


def test_context_injects_profile_and_knowledge():
    """知识库切片要真的进提示词 —— 在这之前 builder 建好了却没人调用。"""
    prompt = _build_prompt(
        title="标题",
        content_type="ARTICLE",
        brief="要求",
        research=None,
        evidence=[],
        context=_context(),
    )
    assert "作者档案" in prompt
    assert "推理成本下降 43%" in prompt
    assert "算力与成本" in prompt


def test_no_context_means_no_extra_sections():
    prompt = _build_prompt(
        title="标题",
        content_type="ARTICLE",
        brief="要求",
        research=None,
        evidence=[],
    )
    for absent in ("作者档案", "背景材料", "作者自己的材料"):
        assert absent not in prompt


# --- 5. stub 按 schema 合成 ------------------------------------------------


def test_schema_synthesis_satisfies_brief_constraints():
    """``title_options`` 要 8~12 条，stub 的 ``minItems`` 合成要一次命中。"""
    doc = _brief()
    assert 8 <= len(doc.title_options) <= 12
    assert 3 <= len(doc.outline) <= 6


def test_writer_groups_evidence_by_outline_section():
    """brief 里写了「这一节用哪几条证据」，提示词就必须按节列出来。

    只给全局编号块时，writer 要自己猜每节用哪条：结果是有证据的节反复引，
    没证据的节靠常识补。分组的编号与全局编号是同一套，不新增编号。
    """
    brief = _brief()
    line = EvidenceLine(
        index=1,
        event_id=uuid4(),
        role="PRIMARY",
        title="来源",
        body="原文" * 40,
        source="https://example.com",
    )
    prompt = _build_prompt(
        title="T",
        content_type="ARTICLE",
        brief="",
        research=None,
        evidence=[line],
        brief_doc=brief,
    )
    assert "按节证据" in prompt
    assert brief.outline[0].heading in prompt
    assert "[1] PRIMARY" in prompt
