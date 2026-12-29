"""提示词拼装：空段跳过、简报退出正文、以及「哪些材料能编号」。

2026-12-27 注入审计后契约改了：

1. **空段必须整段跳过**（未变）。
2. **简报不再进正文 prompt**。``brief`` 与 ``BriefDoc``（outline / counterpoints）
   都只留在任务入参与落库元数据里；实测它让成稿 5 段对 5 个切入点。
3. **编号只给可引用证据**；原「背景材料」转正为「案例素材」，仍不带编号。
4. **作者档案、知识库、旧稿标题、战略全文都不再进正文 prompt**，风格只剩
   表达习惯 + 硬约束，外加画像反推产出的【你是谁】人设段（persona + 视角）。
"""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4

from xing.content.evidence import EvidenceLine
from xing.context.builder import EvidenceLine as BackgroundLine
from xing.context.builder import PillarLine, WritingContext, _persona_block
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
        style="【你的表达习惯】\n句子平均 20 字。",
    )


# --- 1. 空段跳过 -----------------------------------------------------------


def test_empty_parts_are_skipped_not_left_as_empty_headings():
    """三个 role 的空拼装都不能留下「标题 + 空内容」。"""
    for system in (
        compose.article_system(),
        compose.segment_system(),
        compose.chat_system(),
    ):
        assert system.strip()
        assert "\n\n\n" not in system, "连续空行说明某个块是空串却被拼进去了"


def test_article_system_is_a_short_contract_not_a_chapter_list():
    """成稿 prompt v5：保留优先级、事实纪律、作者声音与输出边界。

    旧版十一章长清单（六种结构 / 传播价值 / 情感共鸣）被删掉 —— 它们把模型
    推成「每段都深刻、结尾都升华」的平均数。这里钉住新契约，防止有人把清单
    又加回来。
    """
    system = compose.article_system()
    for marker in (
        "【优先级】",
        "【事实纪律",
        "【把它写成人写的】",
        "【作者的声音】",
        "【你是谁】",
        "【输出】",
    ):
        assert marker in system
    for dropped in ("六种文章结构", "传播价值", "情感共鸣", "六、事实与证据管理"):
        assert dropped not in system
    assert len(system) < 2500, "成稿 system 又变长了：约束要短才有人看"


def test_article_system_carries_no_account_specific_quotas():
    """通用 system 不许写单个账号的禁用词、句式次数配额或某篇稿子的例子。

    这些属于账号档案（【硬约束】/【表达习惯】）或评审阶段的扫描器；写进通用
    提示词，等于让所有账号替一个账号的实测结果买单，而且提示词会变成「为了
    让扫描器分数好看」的补丁。2026-12-27 曾把「对仗反转全文最多一次」「围猎、
    收割…最多两处」和一篇金价稿的示例句写进 ``_CRAFT``，已清掉。
    """
    for text in (compose.article_system(), compose.revise_system()):
        for banned in ("最多一次", "最多两处", "仅限一次", "保价", "没查到口径"):
            assert banned not in text


def test_revise_system_shares_fact_and_voice_rules():
    revise = compose.revise_system()
    assert "【事实纪律" in revise
    assert "【作者的声音】" in revise
    assert "【你是谁】" in revise
    assert "只输出改写后的完整正文" in revise
    assert "【怎么改】" in revise


def test_segment_system_drops_article_only_rules():
    """改一段不能带「六种文章结构」「标题与开篇」—— 否则会把一段写成一篇。"""
    segment = compose.segment_system()
    assert "六种文章结构" not in segment
    assert "三、标题与开篇设计" not in segment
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


# --- 2. 简报退出正文 -------------------------------------------------------


def test_brief_never_leaks_into_writer_prompt():
    """简报（结构化或纯文本）都不再进正文 prompt —— 只留标题与材料。"""
    prompt = _build_prompt(
        title="金价与一口价",
        content_type="ARTICLE",
        brief="这段纯文本要求也应该被忽略",
        research=None,
        evidence=[],
        brief_doc=_brief(),
    )
    assert "标题：金价与一口价" in prompt
    for leaked in (
        "写作简报",
        "分节大纲",
        "这段纯文本要求也应该被忽略",
        "要求：\n",
        "按节证据",
        "这一节要解决",
        "可用材料",
    ):
        assert leaked not in prompt, leaked


def test_plain_text_brief_alone_is_also_ignored():
    prompt = _build_prompt(
        title="标题",
        content_type="ARTICLE",
        brief="就按这个写",
        research=None,
        evidence=[],
    )
    assert "就按这个写" not in prompt
    assert "要求：\n" not in prompt


# --- 3. 编号纪律 -----------------------------------------------------------


def test_case_material_is_never_numbered():
    """案例素材写成列表项，不出现 ``[n]``。"""
    block = render.background(_context().evidence)
    assert "案例素材" in block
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
    # 案例素材在后面，且整段没有编号
    tail = prompt.split("案例素材")[1]
    assert "[3]" not in tail and "[1]" not in tail


def test_case_material_comes_after_citable_evidence():
    """顺序：编号证据在前、案例素材在后。反了会让模型先读帖子再看到编号规则。"""
    prompt = _build_prompt(
        title="标题",
        content_type="ARTICLE",
        brief="要求",
        research=None,
        evidence=[_citable(1)],
        context=_context(),
    )
    assert prompt.index("事实与证据") < prompt.index("案例素材")


# --- 4. 上下文注入 ---------------------------------------------------------


def test_writer_prompt_only_carries_style_not_profile_or_knowledge():
    """正文只继承风格（表达习惯+硬约束）；档案/内容线/知识库/旧稿都不再注入。"""
    prompt = _build_prompt(
        title="标题",
        content_type="ARTICLE",
        brief="要求",
        research=None,
        evidence=[],
        context=_context(),
    )
    assert "【你的表达习惯】" in prompt
    assert "作者档案" not in prompt
    assert "常讲的内容线" not in prompt
    assert "推理成本下降 43%" not in prompt
    assert "算力与成本" not in prompt


def test_style_pack_sits_at_the_tail_next_to_the_ask():
    """风格包紧跟「请直接输出正文」，不夹在证据前面被材料冲淡。"""
    ctx = replace(
        _context(),
        style="【作者原文范文（学写法，不抄内容）】\n〈范文 1〉\n原文全文。",
    )
    prompt = _build_prompt(
        title="标题",
        content_type="ARTICLE",
        brief="要求",
        research=None,
        evidence=[_citable(1)],
        context=ctx,
    )
    style_at = prompt.index("【作者原文范文（学写法，不抄内容）】")
    evidence_at = prompt.index("事实与证据")
    ask_at = prompt.index("请直接输出正文")
    assert evidence_at < style_at < ask_at


def test_writer_prompt_keeps_style_block_on_tail_with_persona():
    """【你是谁】在前定叙述者；整篇范文包在末尾定语感。"""
    ctx = replace(
        _context(),
        persona_text="【你是谁】\n你是「小Lin说」。",
        style="【作者原文范文（学写法，不抄内容）】\n〈范文 1〉\n原文全文。",
    )
    prompt = _build_prompt(
        title="标题",
        content_type="ARTICLE",
        brief="要求",
        research=None,
        evidence=[],
        context=ctx,
    )
    assert prompt.index("【你是谁】") < prompt.index("【作者原文范文")
    assert prompt.index("【作者原文范文") < prompt.index("请直接输出正文")


def test_no_context_means_no_extra_sections():
    prompt = _build_prompt(
        title="标题",
        content_type="ARTICLE",
        brief="要求",
        research=None,
        evidence=[],
    )
    for absent in ("作者档案", "案例素材", "作者自己的材料", "要求：\n"):
        assert absent not in prompt


# --- 4b. 叙述者人设（你是谁）------------------------------------------------


def test_persona_block_prefers_profile_persona_and_pov():
    """画像反推产出的人设（第一人称 persona + 视角）优先于通用兜底。"""
    profile = SimpleNamespace(
        display_name="小Lin说",
        voice={
            "persona": "我是小Lin，在投行做过金融，现在对着镜头跟朋友唠嗑。",
            "pov": "第一人称「我」对镜头说话，称观众「你」「咱们」；不用「本文」。",
        },
    )
    text = _persona_block(profile)
    assert text.startswith("【你是谁】")
    assert "小Lin说" in text
    assert "我是小Lin" in text
    assert "视角：第一人称" in text


def test_persona_block_fallback_refuses_third_person_when_voice_is_empty():
    """老画像没有 persona/pov 时不能空着：至少钉死第一人称，不写通稿。"""
    text = _persona_block(SimpleNamespace(display_name="小Lin说", voice={}))
    assert "【你是谁】" in text
    assert "第一人称「我」" in text
    assert "第三人称" in text


def test_writer_prompt_carries_persona_before_style():
    """【你是谁】要排在【你的表达习惯】之前，模型先定「谁在说」再定「怎么说」。"""
    ctx = replace(
        _context(),
        persona_text="【你是谁】\n你是「小Lin说」。\n我是小Lin，在投行做过金融。",
    )
    prompt = _build_prompt(
        title="标题",
        content_type="ARTICLE",
        brief="要求",
        research=None,
        evidence=[],
        context=ctx,
    )
    assert "【你是谁】" in prompt
    assert prompt.index("【你是谁】") < prompt.index("【你的表达习惯】")
    assert "我是小Lin" in prompt
    assert "作者档案" not in prompt


# --- 5. stub 按 schema 合成 ------------------------------------------------


def test_schema_synthesis_satisfies_brief_constraints():
    """``title_options`` 要 8~12 条，stub 的 ``minItems`` 合成要一次命中。"""
    doc = _brief()
    assert 8 <= len(doc.title_options) <= 12
    assert 3 <= len(doc.outline) <= 6


def test_outline_sections_no_longer_shape_evidence_block():
    """简报的 outline 与按节证据都已退出正文：证据只出现一套全局编号。"""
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
    assert "按节证据" not in prompt
    assert brief.outline[0].heading not in prompt
    assert "[1] PRIMARY" in prompt


# --- 6. 体裁规则进 prompt ----------------------------------------------------


def test_content_type_adds_format_rules_to_writer_prompt():
    """体裁要真的进提示词：口播稿不能写成带 ## 小标题的书面长句。"""
    video = _build_prompt(
        title="标题", content_type="VIDEO_SCRIPT", brief="要求", research=None, evidence=[]
    )
    post = _build_prompt(
        title="标题", content_type="POST", brief="要求", research=None, evidence=[]
    )
    article = _build_prompt(
        title="标题", content_type="ARTICLE", brief="要求", research=None, evidence=[]
    )
    assert "【体裁：口播稿" in video
    assert "【体裁：短帖" in post
    assert "【体裁：公众号图文" in article


def test_article_format_has_no_structural_template():
    """公众号图文的体裁段不再规定开头/中段/收尾、段落字数或小标题数量。

    v11 实测：体裁段 + 指纹组合出「15 段 × 均 129.5 字、0 小标题」的对称版面。
    形态交还给【你的表达习惯】【硬约束】与内容本身。
    """
    from xing.prompts.formats import format_block
    from xing.style.context import shape_of

    plain = format_block("ARTICLE")
    assert "【体裁：公众号图文（ARTICLE）】" in plain
    for banned in ("80–200 字", "小标题用 `##`", "按简报大纲", "开头（具体", "不设 `##` 小标题"):
        assert banned not in plain, banned
    assert "排版随内容" in plain

    shape = shape_of(
        {
            "paragraph": {"mean_chars": 35.0},
            "sentence": {"mean": 33.0},
            "structure": {"subheads": 0.0},
        },
        0.9,
    )
    assert shape is not None
    adapted = format_block("ARTICLE", shape=shape)
    assert adapted == plain, "作者形态不再改写体裁段"
    # 其他体裁不受影响
    assert format_block("VIDEO_SCRIPT", shape=shape) == format_block("VIDEO_SCRIPT")
    # 置信度不足的档案不下结论
    assert shape_of({"paragraph": {"mean_chars": 35.0}}, 0.1) is None


def test_dialogue_content_type_has_own_format_and_length():
    """对话稿是独立体裁：篇幅档、体裁段与口播稿不同，写明说话人轮次且无小标题。"""
    from xing.content.length import length_guide
    from xing.prompts.formats import format_block

    prompt = _build_prompt(
        title="标题", content_type="DIALOGUE", brief="要求", research=None, evidence=[]
    )
    rules = format_block("DIALOGUE")
    assert "【体裁：对话稿" in prompt
    assert "类型：DIALOGUE（对话稿）" in prompt
    assert "说话人标签" in rules and "小标题" in rules
    assert rules != format_block("VIDEO_SCRIPT")
    assert length_guide("DIALOGUE").floor == 500
    assert length_guide("DIALOGUE").max_tokens > length_guide("VIDEO_SCRIPT").max_tokens
