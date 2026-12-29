"""风格引擎的纯函数契约：指纹、diff 分类、三段式装配、自包络评测。

这些用例不碰数据库、不碰模型 —— 四个模块的设计前提就是「可单独钉住」。
API 与 worker 的接线在 ``test_voice_api.py``。
"""

from __future__ import annotations

from xing.style import context, diff, evaluate, measure
from xing.style import title as style_title

# 一篇「有人味」的样例：短句、第一人称、长短交替、段落短。
SAMPLE = (
    "我上周把三个选题全毙了。\n\n"
    "不是没东西写，是写了也没人想看。读者不缺信息，缺的是判断。"
    "判断这件事，模型替不了你。\n\n"
    "所以我现在只问一个问题：这句话，只有我能说吗？"
)

OTHER = (
    "内容行业正在经历深刻变革。随着人工智能技术的快速发展，内容生产方式正在发生"
    "根本性转变。企业需要构建完整的内容体系，实现从生产到分发的闭环。\n\n"
    "通过赋能创作者，提升内容生产效率，打造可持续的内容生态。"
)


def test_analyze_is_deterministic_and_reports_rhythm() -> None:
    first = measure.analyze(SAMPLE)
    second = measure.analyze(SAMPLE)
    assert first == second
    assert first["schema"] == measure.SCHEMA
    assert first["sentence"]["count"] >= 3
    assert first["person"]["first"] > 0
    assert first["_meta"]["normalizer"] == measure.NORMALIZER == "v2"


def test_unsegmented_import_gets_pseudo_paragraphs() -> None:
    """粘贴进来的整块文本没有换行：不能算出「一段 1300 字」这种假指标。"""
    sentences = [
        f"这是第{i}句本来就带着标点的句子，写得长一点好让累积更快到阈值。"
        for i in range(1, 31)
    ]
    fp = measure.analyze("".join(sentences))
    assert fp["schema"] == "fp.v2"
    assert fp["paragraph"]["count"] >= 5
    assert fp["paragraph"]["mean_chars"] < 200


def test_explicit_paragraphs_are_not_rewritten() -> None:
    body = "第一段只有一句话。\n\n第二段也只有一句。\n\n第三段收尾。"
    assert measure.analyze(body)["paragraph"]["count"] == 3


def test_idiom_density_uses_dictionary_not_any_four_chars() -> None:
    idiomatic = "这件事水到渠成。我们不能画蛇添足，更不能守株待兔。"
    plain = "这件事已经完成。我们不能多做一步，也不能停在原地。"
    fp_idiom = measure.analyze(idiomatic)
    fp_plain = measure.analyze(plain)
    assert fp_idiom["lexicon"]["idiom_rate"] > fp_plain["lexicon"]["idiom_rate"]
    assert fp_idiom["_meta"]["idiom_dict"].startswith("jieba-")


def test_empty_text_is_marked_empty_instead_of_zeroed() -> None:
    fp = measure.analyze("   \n\n ")
    assert fp["empty"] is True
    assert "sentence" not in fp


def test_aggregate_uses_median_not_mean() -> None:
    one = {"sentence": {"mean": 10.0}, "chars": 10}
    two = {"sentence": {"mean": 20.0}, "chars": 20}
    three = {"sentence": {"mean": 90.0}, "chars": 30}
    merged = measure.aggregate([one, two, three])
    assert merged["sentence"]["mean"] == 20.0
    assert merged["chars"] == 60


def test_distance_ignores_document_length() -> None:
    long_doc = {
        "sentence": {"count": 240, "mean": 20.0},
        "paragraph": {"count": 40, "mean_chars": 100.0},
    }
    short_doc = {
        "sentence": {"count": 12, "mean": 20.0},
        "paragraph": {"count": 2, "mean_chars": 100.0},
    }
    assert measure.distance(long_doc, short_doc) == 0.0


def test_classify_returns_none_for_identical_text() -> None:
    assert diff.classify("同一句话。", "同一句话。") is None


def test_classify_platform_formatting_only() -> None:
    signal = diff.classify("第一段。第二段。", "第一段。\n\n第二段！")
    assert signal is not None
    assert signal.edit_type == "PLATFORM"


def test_classify_fact_when_numbers_change() -> None:
    signal = diff.classify("去年营收 100 万。", "去年营收 120 万。")
    assert signal is not None
    assert signal.edit_type == "FACT"


def test_classify_voice_rewrite() -> None:
    signal = diff.classify(
        "AI 正在深刻改变内容行业。",
        "AI 已经开始改变我们生产内容的方式，而且比很多人想得更快。",
    )
    assert signal is not None
    assert signal.edit_type in {"VOICE", "TONE"}
    assert signal.learnable is True


def test_classify_tone_softening() -> None:
    signal = diff.classify("这件事一定会成。", "这件事大概会成。")
    assert signal is not None
    assert signal.edit_type == "TONE"
    assert signal.signal == "soften"


def test_classify_content_when_whole_text_is_replaced() -> None:
    signal = diff.classify("苹果", "香蕉船")
    assert signal is not None
    assert signal.edit_type == "CONTENT"


def test_classify_unknown_between_floor_and_content() -> None:
    left = "一二三四五六七八九十" * 10
    right = left[:30] + "甲乙丙丁戊己庚辛壬癸" * 7
    signal = diff.classify(left, right)
    assert signal is not None
    assert signal.edit_type == "UNKNOWN"
    assert signal.confidence < 0.6


def _fingerprint() -> dict:
    return measure.analyze(SAMPLE)


def test_style_context_renders_three_sections() -> None:
    rendered = context.render(
        fingerprint=_fingerprint(),
        rules={"tone": "克制", "banned": ["赋能", "闭环"]},
        exemplars=[("OPENING", "我上周把三个选题全毙了。不是没东西写，是写了也没人想看。")],
        confidence=0.86,
    )
    assert rendered is not None
    assert "【你的表达习惯】" in rendered
    assert "【硬约束】" in rendered
    assert "禁用这些词" in rendered and "赋能" in rendered
    assert "【语感参照】" in rendered


def test_style_context_merges_induced_habits() -> None:
    rendered = context.render(
        fingerprint=_fingerprint(),
        rules={"habits": ["收尾常回到一个具体动作。"]},
        exemplars=[],
        confidence=0.86,
    )
    assert rendered is not None
    assert "收尾常回到一个具体动作。" in rendered


def test_style_context_low_confidence_keeps_only_exemplars() -> None:
    rendered = context.render(
        fingerprint=_fingerprint(),
        rules={},
        exemplars=[("OPENING", "我上周把三个选题全毙了。不是没东西写，是写了也没人想看。")],
        confidence=0.2,
    )
    assert rendered is not None
    assert "【你的表达习惯】" not in rendered
    assert "【语感参照】" in rendered


def test_style_context_returns_none_when_nothing_usable() -> None:
    assert context.render(fingerprint=None, rules={}, exemplars=[], confidence=0.0) is None


def test_style_pack_keeps_whole_works_and_never_truncates() -> None:
    """风格包给整篇原文、不带统计数字；装不下就整篇跳过，绝不截断。"""
    pack = context.render_pack(
        rules={"banned": ["赋能"], "tone": "像饭桌上算账"},
        works=[
            ("短文一", "ARTICLE", "我上周把三个选题全毙了。\n\n读者不缺信息，缺的是判断。"),
            ("太长", "ARTICLE", "很长的文章。" * 1000),
            ("短文二", "POST", "先把账算清，再谈态度。"),
        ],
        budget=context.STYLE_PACK_TOKENS,
        max_works=3,
    )
    assert pack is not None
    assert "【硬约束（必须遵守）】" in pack
    assert "禁用词：赋能" in pack
    assert "【作者原文范文（学写法，不抄内容）】" in pack
    assert "我上周把三个选题全毙了。" in pack
    assert "先把账算清，再谈态度。" in pack
    # 超长的整篇不进包，而不是被砍成半篇
    assert "很长的文章。" not in pack
    # 统计数字不进 prompt
    assert "句子平均" not in pack and "段落短" not in pack


def test_style_pack_skips_work_that_exceeds_budget_without_truncating() -> None:
    pack = context.render_pack(
        rules={},
        works=[("一", "ARTICLE", "一" * 500), ("二", "ARTICLE", "二" * 50)],
        budget=200,
        max_works=2,
    )
    assert pack is not None
    assert "二" * 50 in pack
    assert "一" * 500 not in pack


def test_style_pack_without_samples_still_renders_constraints() -> None:
    pack = context.render_pack(rules={"banned": ["闭环"]}, works=[])
    assert pack is not None
    assert "禁用词：闭环" in pack
    assert "【作者原文范文" not in pack


def test_title_profile_prefers_short_questions_without_extremes() -> None:
    titles = [
        "为什么你的内容没人看？",
        "我删掉了 30 个选题",
        "写作不是输出，是取舍",
        "定价这件事，先算清三笔账",
        "别急着追热点",
    ]
    fps = [style_title.analyze_title(item) for item in titles]
    merged = style_title.aggregate(fps)
    assert merged["count"] == 5
    assert merged["rates"]["question"] > 0
    assert merged["rates"]["extreme"] == 0
    rendered = style_title.render(merged, {"banned": ["震惊"]})
    assert rendered is not None
    assert "【标题偏好】" in rendered
    assert "标题禁用词" in rendered


def _envelope_fingerprints() -> list[dict]:
    docs = []
    for index in range(6):
        docs.append(
            {
                "sentence": {"mean": 20.0 + index, "short_share": 0.4 + index * 0.01},
                "person": {"first": 0.3 + index * 0.005},
                "rhetoric": {"contrast": 0.12 + index * 0.01},
            }
        )
    return docs


def test_envelope_needs_minimum_docs() -> None:
    assert evaluate.envelope(_envelope_fingerprints()[:4])["available"] is False
    assert evaluate.envelope(_envelope_fingerprints())["available"] is True


def test_evaluate_in_envelope_for_matching_reference(monkeypatch) -> None:
    docs = _envelope_fingerprints()
    env = evaluate.envelope(docs)
    monkeypatch.setattr(measure, "analyze", lambda text: docs[0])
    result = evaluate.evaluate("任何正文", reference=docs[0], env=env, references=docs)
    assert result["verdict"] == "IN_ENVELOPE"
    assert result["percentile"] is not None
    assert 0.0 <= result["percentile"] <= evaluate.IN_ENVELOPE_PERCENTILE


def test_evaluate_drifted_for_far_away_text(monkeypatch) -> None:
    docs = _envelope_fingerprints()
    env = evaluate.envelope(docs)
    far = {
        "sentence": {"mean": 60.0, "short_share": 0.0},
        "person": {"first": 0.9},
        "rhetoric": {"contrast": 0.9},
    }
    monkeypatch.setattr(measure, "analyze", lambda text: far)
    result = evaluate.evaluate("任何正文", reference=docs[0], env=env, references=docs)
    assert result["verdict"] == "DRIFTED"
    assert result["issues"]


def test_evaluate_unknown_without_reference() -> None:
    result = evaluate.evaluate("任何正文", reference=None, env=None)
    assert result["verdict"] == "UNKNOWN"
    assert result["issues"] == []
