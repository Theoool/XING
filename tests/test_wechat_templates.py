"""公众号模板渲染的纯函数契约：不依赖数据库。"""

from __future__ import annotations

import pytest

from xing.core.errors import ApiError
from xing.services import wechat_templates

BODY = (
    "## 先说结论\n\n"
    "这是**加粗**和[链接](https://example.com)的一段，行内 `code`。\n\n"
    "- 第一条\n- 第二条\n\n"
    "1. 第一步\n2. 第二步\n\n"
    "> 引用一句。\n\n"
    "### 小标题\n\n"
    "---\n\n"
    "```text\ncode fence\n```\n\n"
    "最后一段。"
)


@pytest.mark.parametrize("row", wechat_templates.catalog(), ids=lambda row: row["id"])
def test_every_template_renders_inline_html(row: dict) -> None:
    html = wechat_templates.render_wechat_html(
        title="模板测试",
        summary="摘要",
        body=BODY,
        template=row["id"],
    )
    assert 'data-xing-export="wechat-html"' in html
    assert f'data-template="{row["id"]}"' in html
    assert "font-size:16px" in html
    assert "<h1" in html and "<h2" in html and "<h3" in html
    assert "<blockquote" in html and "<ul" in html and "<ol" in html
    assert "<pre" in html
    assert "<script" not in html.lower()
    assert "onclick=" not in html.lower()


def test_template_escapes_title_and_inline_html() -> None:
    html = wechat_templates.render_wechat_html(
        title="<script>alert(1)</script>",
        summary="**摘要**",
        body="## 标题\n\n**正文加粗**",
        template="paper",
    )
    assert "<script>" not in html
    assert "&lt;script&gt;" in html
    assert "<strong" in html and "正文加粗" in html


def test_unknown_template_is_a_business_error() -> None:
    with pytest.raises(ApiError) as caught:
        wechat_templates.render_wechat_html(
            title="x", summary=None, body="正文", template="nope"
        )
    assert caught.value.status_code == 400
    assert caught.value.code == "UNKNOWN_WECHAT_TEMPLATE"
    assert "paper" in caught.value.details["templates"]
