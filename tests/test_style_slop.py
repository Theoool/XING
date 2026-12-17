"""Deterministic Chinese AI-style scanner tests."""

from xing.style.slop import SCHEMA, scan


def test_scan_detects_common_ai_style_patterns():
    text = (
        "在当今这个快速发展的时代，值得注意的是，内容团队都强调赋能、闭环和生态。"
        "这不是工具问题，而是组织问题。未来可期，让我们携手共进。"
    )

    result = scan(text)

    categories = {hit["category"] for hit in result["hits"]}
    assert result["schema"] == SCHEMA
    assert {"filler", "buzzword", "formula", "slogan"} <= categories
    assert result["score"] > 0
    assert result["risk"] in {"MEDIUM", "HIGH"}
    assert result["char_count"] > 0
    assert result["metrics"]["sentence_count"] >= 3
    assert any("抽象大词" in suggestion for suggestion in result["suggestions"])
    assert all(len(hit["examples"]) <= 3 for hit in result["hits"])


def test_scan_leaves_concrete_text_unflagged():
    text = "上周三下午，团队把报价单里的三处错误改完了。客户第二天确认了修订版。"

    result = scan(text)

    assert result["hits"] == []
    assert result["score"] == 0
    assert result["risk"] == "LOW"
    assert result["metrics"]["paragraph_count"] == 1


def test_scan_is_deterministic():
    text = "值得注意的是，这套方案能赋能团队，形成闭环。"

    assert scan(text) == scan(text)


def test_scan_flags_structural_ai_tells():
    text = (
        "## 结语\n\n"
        "这意味着这套方法有效。换句话说，团队必须拥抱变化。"
        "真正的护城河不是技术，而是组织能力。"
        "这不仅是一次升级，更是一次重塑。"
    )
    result = scan(text)
    patterns = {hit["pattern"] for hit in result["hits"]}
    assert "模板化过渡与推理连接语" in patterns
    assert "金句式判断" in patterns
    assert "机械对比或递进句式" in patterns
    assert "模板化收尾小标题" in patterns
    assert result["risk"] in {"MEDIUM", "HIGH"}
    assert any("升华" in suggestion for suggestion in result["suggestions"])


def test_scan_does_not_flag_concrete_reports():
    text = (
        "上周三下午，团队把报价单里的三处错误改完了。"
        "客户第二天确认了修订版，并把交期提前到了 12 月 20 日。"
    )
    result = scan(text)
    assert result["hits"] == []
    assert result["score"] == 0
