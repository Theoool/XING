"""金标集的契约：字段齐、能解析、slug 唯一、量表维度不缺。

这些断言不评价内容质量 —— 那是 eval_report 与人工量表的事。这里保证
跑批脚本不会因为某个文件少一个键而在半夜里编出半个报告。
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "evals" / "golden"
RUBRICS = ROOT / "evals" / "rubrics"

DIMENSIONS = [
    "论点清晰度",
    "证据充分性",
    "反方处理",
    "结构",
    "可读性",
    "事实准确",
    "原创性",
    "平台适配",
]


def _golden_dirs() -> list[Path]:
    return sorted(path for path in GOLDEN.iterdir() if path.is_dir())


def test_twelve_golden_topics():
    assert len(_golden_dirs()) == 12


def test_slugs_are_unique_and_match_dirs():
    slugs = []
    for folder in _golden_dirs():
        meta = json.loads((folder / "topic.json").read_text(encoding="utf-8"))
        assert meta["slug"] == folder.name
        slugs.append(meta["slug"])
    assert len(set(slugs)) == len(slugs)


@pytest.mark.parametrize("folder", _golden_dirs(), ids=lambda path: path.name)
def test_topic_fields(folder: Path):
    meta = json.loads((folder / "topic.json").read_text(encoding="utf-8"))
    for key in ("slug", "title", "angle", "content_type", "audience", "source_hint"):
        assert isinstance(meta.get(key), str) and meta[key].strip(), key
    assert meta["content_type"] in {"ARTICLE", "POST", "VIDEO_SCRIPT", "AUDIO", "OTHER"}
    assert isinstance(meta.get("must_cover"), list) and len(meta["must_cover"]) >= 3


@pytest.mark.parametrize("folder", _golden_dirs(), ids=lambda path: path.name)
def test_expected_fields(folder: Path):
    expected = json.loads((folder / "expected.json").read_text(encoding="utf-8"))
    answers = expected.get("must_answer")
    assert isinstance(answers, list) and len(answers) >= 2
    assert all(isinstance(item, str) and item.strip() for item in answers)
    assert isinstance(expected.get("forbidden_claims"), list) and expected["forbidden_claims"]
    assert isinstance(expected.get("must_cite_min"), int)
    assert 1 <= expected["must_cite_min"] <= 10
    assert isinstance(expected.get("max_chars"), int)
    assert 1400 <= expected["max_chars"] <= 3000


def test_rubric_covers_all_dimensions():
    text = (RUBRICS / "editorial.md").read_text(encoding="utf-8")
    headings = [line for line in text.splitlines() if line.startswith("## ")]
    assert len(headings) >= len(DIMENSIONS)
    for name in DIMENSIONS:
        assert name in text


def test_score_template_header():
    with (RUBRICS / "scores.csv").open(encoding="utf-8", newline="") as fh:
        header = next(csv.reader(fh))
    assert header == ["run_ts", "slug", *DIMENSIONS, "备注"]
