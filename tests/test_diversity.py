"""写作多样性：负样例与生成后重复检查。"""

from __future__ import annotations

from xing.creative import diversity


def test_similarity_exact_duplicate_is_one() -> None:
    text = "周末去超市，挑了一块不错的五花肉。回家切好、焯水、炒糖色。"
    assert diversity.similarity(text, text) == 1.0


def test_similarity_ignores_unrelated_sentences() -> None:
    left = "周末去超市，挑了一块不错的五花肉。"
    right = "地铁里听到两个女生聊天，一个说前男友天天发朋友圈。"
    assert diversity.similarity(left, right) == 0.0


def test_most_similar_returns_matching_title() -> None:
    text = "周末去超市，挑了一块不错的五花肉。回家切好、焯水、炒糖色。"
    score, title = diversity.most_similar(
        text,
        [
            ("红烧肉", text),
            ("地铁", "地铁里听到两个女生聊天，一个说前男友天天发朋友圈。"),
        ],
    )
    assert score == 1.0
    assert title == "红烧肉"


def test_replace_first_and_last_paragraph() -> None:
    body = "第一段。\n\n第二段。\n\n第三段。"
    assert diversity.replace_first_paragraph(body, "新开头。") == "新开头。\n\n第二段。\n\n第三段。"
    assert diversity.replace_last_paragraph(body, "新结尾。") == "第一段。\n\n第二段。\n\n新结尾。"


def test_render_recent_works_sets_negative_constraint() -> None:
    works = [
        diversity.RecentWork("A", "开头 A", "", "结尾 A"),
        diversity.RecentWork("B", "开头 B", "", "结尾 B"),
        diversity.RecentWork("C", "开头 C", "", "结尾 C"),
        diversity.RecentWork("D", "开头 D", "", "结尾 D"),
    ]
    text = diversity.render_recent_works_block(works)
    assert "只列标题" in text
    assert "《A》" in text and "《C》" in text
    assert "《D》" not in text
    # 只给标题：旧稿的开头/结尾/正文不得再进提示词
    assert "开头 A" not in text and "结尾 A" not in text


def test_normalize_voice_rules_softens_fixed_template() -> None:
    do, ending = diversity.normalize_voice_rules(
        {
            "do": [
                "用一个具体的小事开头，不用议论开头",
                "第一人称，写自己的失败、幼稚、固执、尴尬",
            ],
            "ending": "落回一个动作、一个画面或一句大白话。不总结，不升华，不喊口号。",
        }
    )
    assert "开头必须具体，但形式要轮换" in do[0]
    assert "第一人称或近距离观察" in do[1]
    assert "不要每篇都用同一种" in ending


def test_render_recent_works_drops_structure_and_body() -> None:
    works = [
        diversity.RecentWork(
            "A",
            "开头 A",
            "",
            "结尾 A",
            shape={
                "headings": ["一、为什么会这样"],
                "paragraph_kinds": ["M", "S"],
                "opening": "QUESTION",
                "closing": "CLOSURE",
            },
        )
    ]
    text = diversity.render_recent_works_block(works)
    assert "小标题" not in text
    assert "段落节律" not in text
    assert "开头 A" not in text


def test_shape_similarity_flags_the_same_structure() -> None:
    from xing.style import shape as shape_tools

    body = (
        "## 一、为什么会这样\n\n"
        "第一段正文，细节多一些，写成中等长度的段落，刚好超过四十个字的分档线。\n\n"
        "## 二、怎么办\n\n第二段讲做法。"
    )
    work = diversity.RecentWork("旧文", "开头", "", "结尾", shape=shape_tools.signature(body))
    assert diversity.shape_similarity(body, [work]) == (1.0, "旧文")
    other = "上周去医院，父亲把水杯放回了床头。\n\n护工来了以后，他不再伸手。"
    score, label = diversity.shape_similarity(other, [work])
    assert 0.0 <= score < 1.0
    assert label == "旧文"
    assert diversity.shape_similarity(other, []) == (0.0, "")
