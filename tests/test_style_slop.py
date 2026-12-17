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