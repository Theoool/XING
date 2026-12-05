"""Deterministic fact-check contracts."""

from __future__ import annotations

from xing.factcheck.checker import check_facts, iter_output_text


def test_numeric_change_is_a_conflict():
    result = check_facts("增长30%。", "增长50%。", source_version=3)
    assert result["checked"] is True
    assert result["passed"] is False
    assert result["conflicts"][0]["type"] == "NUMBER"
    assert result["conflicts"][0]["source"] == "30%"
    assert result["conflicts"][0]["variant"] == "50%"
    assert "semantic_equivalence" in result["unchecked"]


def test_new_date_is_reported_separately():
    result = check_facts("2025年发布。", "2027年发布。", source_version=1)
    assert result["passed"] is False
    assert result["conflicts"]
    assert result["conflicts"][0]["type"] == "DATE"


def test_no_extractable_fact_is_marked_unchecked():
    result = check_facts(
        "这是一篇没有数字和专名的文章。", "这也是一段没有事实的文本。", source_version=1
    )
    assert "no_extractable_facts" in result["unchecked"]


def test_output_text_flattens_nested_fields():
    text = iter_output_text(
        {
            "title": "标题",
            "items": [{"text": "条目", "quote": "引文"}],
            "scenes": [{"line": "台词"}],
        }
    )
    assert "标题" in text
    assert "条目" in text
    assert "引文" in text
    assert "台词" in text
