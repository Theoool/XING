"""公众号排版模板。

微信编辑器在粘贴时会丢掉 ``<style>``、class 选择器和外部字体，所以模板
只能把样式全部内联到元素上。这里的七套模板对应现在公众号里最常见的几类
版式：纸感编辑、极简杂志、商务深蓝、科技夜航、暖调生活、国潮朱红、
notion 知识卡片。约束：

- 只用系统字体，不依赖 web font；
- 不依赖 flex / grid / position，复制到微信编辑器后不跑版；
- 图片 ``max-width:100%``，正文宽度随手机屏自适应；
- 每个模板都带 ``data-template``，方便导出链路与埋点区分。
"""

from __future__ import annotations

import html as html_lib
import re
from dataclasses import dataclass
from typing import Any

from xing.core.errors import ApiError

SANS = "-apple-system,BlinkMacSystemFont,'PingFang SC','Microsoft YaHei',sans-serif"
SERIF = "'Songti SC','Noto Serif SC','STSong',SimSun,serif"
MONO = "Menlo,Consolas,'Courier New',monospace"


@dataclass(frozen=True, slots=True)
class WechatTemplate:
    id: str
    name: str
    tagline: str
    description: str
    tags: tuple[str, ...]
    accent: str
    paper: str
    wrap: str
    title: str
    summary: str
    h2: str
    h2_number: str | None
    h3: str
    p: str
    strong: str
    em: str
    link: str
    quote: str
    quote_text: str
    ul: str
    ol: str
    li: str
    bullet: str | None
    divider: str
    image: str
    code: str
    pre: str

    def meta(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "tagline": self.tagline,
            "description": self.description,
            "tags": list(self.tags),
            "accent": self.accent,
            "paper": self.paper,
        }


def _hr(style: str) -> str:
    return f'<hr style="{style}">'


_PAPER_HR = "border:0;border-top:1px solid #e2ddd3;margin:28px 0;"
_BUSINESS_HR = "border:0;border-top:1px solid #e2e8f0;margin:28px 0;"
_TECH_HR = "border:0;border-top:1px dashed #cbd5e1;margin:28px 0;"
_WARM_HR = "border:0;border-top:1px solid #f0e2d6;margin:28px 0;"
_NOTES_HR = "border:0;border-top:1px solid #e9e9e7;margin:26px 0;"

TEMPLATES: dict[str, WechatTemplate] = {
    "paper": WechatTemplate(
        id="paper",
        name="纸感编辑",
        tagline="米白纸面 · 朱红判断线",
        description="XING 默认版式。衬线标题、纸眉线分节、朱红只标记重点，适合深度分析与长文。",
        tags=("深度长文", "品牌稿", "分析"),
        accent="#bf4327",
        paper="#f7f3ea",
        wrap=f"font-family:{SANS};font-size:16px;line-height:1.9;color:#2b2621;letter-spacing:0.3px;",
        title=(
            f"font-family:{SERIF};font-size:26px;line-height:1.45;font-weight:700;"
            "color:#17130f;margin:0 0 12px;letter-spacing:0.5px;"
        ),
        summary="margin:0 0 24px;color:#776e62;font-size:15px;line-height:1.8;",
        h2=(
            f"font-family:{SERIF};font-size:20px;line-height:1.5;font-weight:700;color:#17130f;"
            "margin:36px 0 16px;padding-top:14px;border-top:1px solid #17130f;"
        ),
        h2_number=(
            f"font-family:{SERIF};font-size:13px;color:#bf4327;margin-right:8px;"
            "letter-spacing:1px;font-weight:400;"
        ),
        h3=(
            "font-size:17px;line-height:1.6;font-weight:700;color:#17130f;margin:26px 0 10px;"
            "padding-left:9px;border-left:3px solid #bf4327;"
        ),
        p="margin:0 0 18px;text-align:justify;",
        strong="font-weight:700;color:#17130f;",
        em="font-style:normal;color:#bf4327;",
        link="color:#bf4327;text-decoration:none;border-bottom:1px solid #f0c9be;",
        quote=(
            "margin:20px 0;padding:14px 16px;background:#f7f3ea;border-left:3px solid #bf4327;"
            "border-radius:0 4px 4px 0;"
        ),
        quote_text="margin:4px 0;color:#4a443c;font-size:15px;line-height:1.8;",
        ul="margin:0 0 18px;padding-left:2px;list-style:none;",
        ol="margin:0 0 18px;padding-left:1.5em;",
        li="margin:7px 0;",
        bullet="display:inline-block;width:15px;color:#bf4327;",
        divider=_hr(_PAPER_HR),
        image="max-width:100%;height:auto;display:block;margin:18px auto;border-radius:2px;",
        code=(
            f"background:#f3ede3;color:#8c3a24;padding:2px 5px;border-radius:3px;"
            f"font-family:{MONO};font-size:14px;white-space:nowrap;"
        ),
        pre=(
            f"margin:0 0 20px;padding:14px;background:#f7f3ea;border:1px solid #e2ddd3;"
            f"border-radius:4px;overflow-x:auto;font-size:13px;line-height:1.7;font-family:{MONO};"
        ),
    ),
    "minimal": WechatTemplate(
        id="minimal",
        name="极简杂志",
        tagline="黑白细线 · 大量留白",
        description="居中衬线标题、双线分区、短横线收尾，像一本独立杂志。适合观点、人物与生活方式稿。",
        tags=("观点", "人物", "生活方式"),
        accent="#111111",
        paper="#ffffff",
        wrap=f"font-family:{SANS};font-size:16px;line-height:1.9;color:#333;letter-spacing:0.2px;",
        title=(
            f"font-family:{SERIF};font-size:28px;line-height:1.4;font-weight:700;color:#111;"
            "margin:0 0 14px;letter-spacing:1px;text-align:center;"
        ),
        summary="margin:0 0 34px;color:#888;font-size:14px;line-height:1.8;text-align:center;",
        h2=(
            "font-size:15px;line-height:1.6;font-weight:600;color:#111;margin:38px 0 22px;"
            "padding:9px 0;text-align:center;letter-spacing:2px;border-top:1px solid #111;"
            "border-bottom:1px solid #111;"
        ),
        h2_number=None,
        h3="font-size:17px;font-weight:700;color:#111;margin:26px 0 10px;",
        p="margin:0 0 18px;text-align:justify;color:#333;",
        strong="font-weight:700;color:#000;",
        em="font-style:normal;background:#f2f2f2;padding:0 2px;",
        link="color:#111;text-decoration:none;border-bottom:1px solid #999;",
        quote="margin:24px 0;padding:4px 0 4px 16px;border-left:2px solid #111;",
        quote_text="margin:5px 0;color:#666;font-size:15px;line-height:1.8;",
        ul="margin:0 0 18px;padding-left:2px;list-style:none;",
        ol="margin:0 0 18px;padding-left:1.5em;",
        li="margin:7px 0;",
        bullet="display:inline-block;width:15px;color:#111;",
        divider=_hr("width:36px;border:0;border-top:1px solid #111;margin:34px auto;"),
        image="max-width:100%;height:auto;display:block;margin:20px auto;",
        code=(
            f"background:#f5f5f5;color:#111;padding:2px 5px;font-family:{MONO};"
            "font-size:14px;white-space:nowrap;"
        ),
        pre=(
            f"margin:0 0 20px;padding:14px;background:#fafafa;border:1px solid #eee;"
            f"overflow-x:auto;font-size:13px;line-height:1.7;font-family:{MONO};"
        ),
    ),
    "business": WechatTemplate(
        id="business",
        name="商务深蓝",
        tagline="深蓝编号 · 信息卡片",
        description="蓝灰信息卡分节，01/02 编号让结构一眼可读。适合行业观察、方法论与工作汇报。",
        tags=("行业分析", "方法论", "职场"),
        accent="#1d4ed8",
        paper="#eef4fb",
        wrap=f"font-family:{SANS};font-size:16px;line-height:1.85;color:#334155;letter-spacing:0.2px;",
        title="font-size:24px;line-height:1.45;font-weight:700;color:#0f2a4a;margin:0 0 12px;",
        summary="margin:0 0 24px;color:#64748b;font-size:15px;line-height:1.8;",
        h2=(
            "font-size:19px;line-height:1.5;font-weight:700;color:#0f2a4a;background:#eef4fb;"
            "border-left:4px solid #1d4ed8;border-radius:0 4px 4px 0;padding:10px 14px;"
            "margin:30px 0 16px;"
        ),
        h2_number=(
            "display:inline-block;background:#1d4ed8;color:#ffffff;font-size:12px;line-height:1.4;"
            "padding:1px 6px;border-radius:3px;margin-right:8px;font-weight:700;"
            "letter-spacing:0.5px;"
        ),
        h3="font-size:17px;line-height:1.6;font-weight:700;color:#1d4ed8;margin:24px 0 10px;",
        p="margin:0 0 18px;text-align:justify;",
        strong="color:#0f2a4a;font-weight:700;",
        em="font-style:normal;color:#1d4ed8;",
        link="color:#1d4ed8;text-decoration:none;",
        quote=(
            "margin:20px 0;padding:14px 16px;background:#f8fafc;border:1px solid #dbeafe;"
            "border-left:4px solid #1d4ed8;border-radius:0 4px 4px 0;"
        ),
        quote_text="margin:4px 0;color:#475569;font-size:15px;line-height:1.8;",
        ul="margin:0 0 18px;padding-left:2px;list-style:none;",
        ol="margin:0 0 18px;padding-left:1.5em;",
        li="margin:7px 0;",
        bullet="display:inline-block;width:15px;color:#1d4ed8;",
        divider=_hr(_BUSINESS_HR),
        image="max-width:100%;height:auto;display:block;margin:18px auto;border-radius:4px;",
        code=(
            f"background:#eff6ff;color:#1e40af;padding:2px 5px;border-radius:3px;"
            f"font-family:{MONO};font-size:14px;white-space:nowrap;"
        ),
        pre=(
            f"margin:0 0 20px;padding:14px;background:#f8fafc;border:1px solid #e2e8f0;"
            f"border-radius:6px;overflow-x:auto;font-size:13px;line-height:1.7;font-family:{MONO};"
        ),
    ),
    "tech": WechatTemplate(
        id="tech",
        name="科技夜航",
        tagline="深色章节 · 青色信号",
        description="深色章节条 + 青色编号，代码块直接可读。适合 AI、产品、开发者与科技评论。",
        tags=("AI", "科技", "产品"),
        accent="#06b6d4",
        paper="#0f172a",
        wrap=f"font-family:{SANS};font-size:16px;line-height:1.85;color:#334155;letter-spacing:0.2px;",
        title="font-size:24px;line-height:1.45;font-weight:700;color:#0f172a;margin:0 0 12px;",
        summary=(
            "margin:0 0 24px;padding:12px 14px;background:#f0fdfa;border-left:3px solid #06b6d4;"
            "color:#155e75;font-size:15px;line-height:1.8;"
        ),
        h2=(
            "font-size:18px;line-height:1.5;font-weight:700;color:#f8fafc;background:#0f172a;"
            "padding:10px 14px;border-radius:6px;margin:32px 0 16px;"
        ),
        h2_number=(
            "display:inline-block;background:#22d3ee;color:#0f172a;font-size:12px;line-height:1.4;"
            "padding:1px 6px;border-radius:3px;margin-right:9px;font-weight:700;"
            "letter-spacing:0.5px;"
        ),
        h3=(
            "font-size:17px;line-height:1.6;font-weight:700;color:#0e7490;margin:24px 0 10px;"
            "padding-left:9px;border-left:3px solid #06b6d4;"
        ),
        p="margin:0 0 18px;text-align:justify;",
        strong="color:#0f172a;font-weight:700;",
        em="font-style:normal;color:#0e7490;",
        link="color:#0e7490;text-decoration:none;",
        quote=(
            "margin:20px 0;padding:14px 16px;background:#ecfeff;border:1px solid #a5f3fc;"
            "border-radius:6px;"
        ),
        quote_text="margin:4px 0;color:#155e75;font-size:15px;line-height:1.8;",
        ul="margin:0 0 18px;padding-left:2px;list-style:none;",
        ol="margin:0 0 18px;padding-left:1.5em;",
        li="margin:7px 0;",
        bullet="display:inline-block;width:15px;color:#0891b2;",
        divider=_hr(_TECH_HR),
        image="max-width:100%;height:auto;display:block;margin:18px auto;border-radius:6px;",
        code=(
            f"background:#0f172a;color:#67e8f9;padding:2px 6px;border-radius:4px;"
            f"font-family:{MONO};font-size:14px;white-space:nowrap;"
        ),
        pre=(
            f"margin:0 0 20px;padding:14px;background:#0f172a;color:#e2e8f0;border-radius:8px;"
            f"overflow-x:auto;font-size:13px;line-height:1.7;font-family:{MONO};"
        ),
    ),
    "warm": WechatTemplate(
        id="warm",
        name="暖调生活",
        tagline="奶茶底色 · 圆角卡片",
        description="暖棕标题与奶油色卡片，语气柔软。适合亲子、生活、消费与品牌故事。",
        tags=("生活方式", "亲子", "品牌故事"),
        accent="#a05a3c",
        paper="#fdf6ee",
        wrap=f"font-family:{SANS};font-size:16px;line-height:1.9;color:#4a3a30;letter-spacing:0.3px;",
        title=(
            f"font-family:{SERIF};font-size:26px;line-height:1.5;font-weight:700;"
            "color:#6b3a2a;margin:0 0 14px;"
        ),
        summary=(
            "margin:0 0 26px;padding:12px 15px;background:#fdf6ee;border-radius:8px;"
            "color:#9a7b68;font-size:15px;line-height:1.8;"
        ),
        h2=(
            "font-size:19px;line-height:1.6;font-weight:700;color:#7c3f2c;margin:34px 0 14px;"
            "padding-bottom:8px;border-bottom:2px solid #f3d9c6;"
        ),
        h2_number=None,
        h3="font-size:17px;line-height:1.6;font-weight:700;color:#a05a3c;margin:24px 0 10px;",
        p="margin:0 0 18px;text-align:justify;",
        strong="color:#7c3f2c;font-weight:700;",
        em="font-style:normal;color:#a05a3c;",
        link="color:#b45309;text-decoration:none;",
        quote=(
            "margin:20px 0;padding:16px 18px;background:#fdf3ea;border:1px solid #f3e0d2;"
            "border-radius:10px;"
        ),
        quote_text="margin:4px 0;color:#7a5b47;font-size:15px;line-height:1.85;",
        ul="margin:0 0 18px;padding-left:2px;list-style:none;",
        ol="margin:0 0 18px;padding-left:1.5em;",
        li="margin:7px 0;",
        bullet="display:inline-block;width:15px;color:#d18a63;",
        divider=_hr(_WARM_HR),
        image="max-width:100%;height:auto;display:block;margin:18px auto;border-radius:10px;",
        code=(
            f"background:#fdf3ea;color:#a05a3c;padding:2px 5px;border-radius:4px;"
            f"font-family:{MONO};font-size:14px;white-space:nowrap;"
        ),
        pre=(
            f"margin:0 0 20px;padding:14px;background:#fdf6ee;border:1px solid #f3e0d2;"
            f"border-radius:10px;overflow-x:auto;font-size:13px;line-height:1.7;font-family:{MONO};"
        ),
    ),
    "festival": WechatTemplate(
        id="festival",
        name="国潮朱红",
        tagline="朱红印章 · 双线牌匾",
        description="居中朱红标题、双线牌匾分节、金色菱形分隔，适合节日、节气与品牌节点稿。",
        tags=("节日", "节气", "品牌节点"),
        accent="#a02921",
        paper="#fdf5ec",
        wrap=f"font-family:{SANS};font-size:16px;line-height:1.9;color:#3f2b24;letter-spacing:0.3px;",
        title=(
            f"font-family:{SERIF};font-size:26px;line-height:1.5;font-weight:700;color:#a02921;"
            "margin:0 0 14px;text-align:center;letter-spacing:2px;padding-bottom:12px;"
            "border-bottom:3px double #c9a45c;"
        ),
        summary="margin:0 0 28px;color:#8a6a52;font-size:14px;line-height:1.8;text-align:center;",
        h2=(
            "font-size:18px;line-height:1.6;font-weight:700;color:#a02921;text-align:center;"
            "letter-spacing:1px;background:#fdf5ec;border-top:1px solid #c9a45c;"
            "border-bottom:1px solid #c9a45c;padding:8px 10px;margin:32px 0 16px;"
        ),
        h2_number=None,
        h3="font-size:17px;line-height:1.6;font-weight:700;color:#8c5a2b;margin:24px 0 10px;",
        p="margin:0 0 18px;text-align:justify;",
        strong="color:#a02921;font-weight:700;",
        em="font-style:normal;color:#a02921;",
        link="color:#a02921;text-decoration:none;",
        quote="margin:20px 0;padding:14px 16px;background:#fdf1e6;border-left:3px solid #c9a45c;",
        quote_text="margin:4px 0;color:#7a5544;font-size:15px;line-height:1.85;",
        ul="margin:0 0 18px;padding-left:2px;list-style:none;",
        ol="margin:0 0 18px;padding-left:1.5em;",
        li="margin:7px 0;",
        bullet="display:inline-block;width:15px;color:#c9a45c;",
        divider=(
            '<p style="text-align:center;color:#c9a45c;font-size:12px;letter-spacing:10px;'
            'margin:28px 0;">◆ ◆ ◆</p>'
        ),
        image="max-width:100%;height:auto;display:block;margin:18px auto;border-radius:2px;",
        code=(
            f"background:#fdf1e6;color:#a02921;padding:2px 5px;border-radius:3px;"
            f"font-family:{MONO};font-size:14px;white-space:nowrap;"
        ),
        pre=(
            f"margin:0 0 20px;padding:14px;background:#fdf5ec;border:1px solid #e8d3b5;"
            f"overflow-x:auto;font-size:13px;line-height:1.7;font-family:{MONO};"
        ),
    ),
    "notes": WechatTemplate(
        id="notes",
        name="知识卡片",
        tagline="灰卡分区 · notion 笔记感",
        description="浅灰信息块与编号小节，像一份整理好的知识库。适合清单、教程、读书笔记与干货。",
        tags=("干货", "教程", "清单"),
        accent="#2383e2",
        paper="#f7f7f5",
        wrap=f"font-family:{SANS};font-size:16px;line-height:1.9;color:#37352f;",
        title="font-size:25px;line-height:1.45;font-weight:700;color:#191919;margin:0 0 12px;",
        summary=(
            "margin:0 0 24px;padding:12px 14px;background:#f7f7f5;border-radius:4px;"
            "color:#6b6b6b;font-size:14px;line-height:1.8;"
        ),
        h2=(
            "font-size:18px;line-height:1.5;font-weight:600;color:#191919;margin:32px 0 14px;"
            "padding-bottom:8px;border-bottom:1px solid #e9e9e7;"
        ),
        h2_number=(
            f"display:inline-block;background:#f1f1ef;color:#9b9a97;font-family:{MONO};"
            "font-size:12px;padding:1px 6px;border-radius:3px;margin-right:8px;font-weight:600;"
        ),
        h3="font-size:16px;line-height:1.6;font-weight:600;color:#191919;margin:22px 0 8px;",
        p="margin:0 0 16px;text-align:justify;",
        strong="font-weight:600;color:#191919;",
        em="font-style:normal;background:#f7f7f5;padding:0 2px;",
        link="color:#2383e2;text-decoration:none;",
        quote=(
            "margin:18px 0;padding:12px 14px;background:#f7f7f5;border-left:3px solid #d3d3d1;"
            "border-radius:0 4px 4px 0;"
        ),
        quote_text="margin:4px 0;color:#5f5e5b;font-size:15px;line-height:1.8;",
        ul="margin:0 0 16px;padding-left:2px;list-style:none;",
        ol="margin:0 0 16px;padding-left:1.5em;",
        li="margin:6px 0;",
        bullet="display:inline-block;width:15px;color:#9b9a97;",
        divider=_hr(_NOTES_HR),
        image="max-width:100%;height:auto;display:block;margin:18px auto;border-radius:4px;",
        code=(
            f"background:#f7f7f5;color:#eb5757;padding:2px 5px;border-radius:3px;"
            f"font-family:{MONO};font-size:14px;white-space:nowrap;"
        ),
        pre=(
            f"margin:0 0 20px;padding:14px;background:#f7f7f5;border:1px solid #e9e9e7;"
            f"border-radius:4px;overflow-x:auto;font-size:13px;line-height:1.7;font-family:{MONO};"
        ),
    ),
}

DEFAULT_TEMPLATE = "paper"


def catalog() -> list[dict[str, Any]]:
    return [theme.meta() for theme in TEMPLATES.values()]


def get_template(template_id: str) -> WechatTemplate:
    theme = TEMPLATES.get(template_id)
    if theme is None:
        raise ApiError(
            400,
            "UNKNOWN_WECHAT_TEMPLATE",
            f"未知公众号模板：{template_id}",
            details={"templates": list(TEMPLATES)},
        )
    return theme


def _inline_markdown(text: str, theme: WechatTemplate) -> str:
    escaped = html_lib.escape(text)
    escaped = re.sub(
        r"!\[([^\]]*)\]\((https?://[^)\s]+)\)",
        lambda m: (
            f'<img src="{html_lib.escape(m.group(2), quote=True)}" '
            f'alt="{html_lib.escape(m.group(1), quote=True)}" style="{theme.image}">'
        ),
        escaped,
    )
    escaped = re.sub(
        r"\[([^\]]+)\]\((https?://[^)\s]+)\)",
        lambda m: (
            f'<a href="{html_lib.escape(m.group(2), quote=True)}" style="{theme.link}">'
            f"{m.group(1)}</a>"
        ),
        escaped,
    )
    escaped = re.sub(
        r"`([^`]+)`", rf'<code style="{theme.code}">\1</code>', escaped
    )
    escaped = re.sub(r"\*\*([^*]+)\*\*", rf'<strong style="{theme.strong}">\1</strong>', escaped)
    return re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", rf'<em style="{theme.em}">\1</em>', escaped)


def render_wechat_html(
    *,
    title: str,
    summary: str | None,
    body: str,
    template: str = DEFAULT_TEMPLATE,
    include_title: bool = True,
    include_summary: bool = True,
) -> str:
    """把 Markdown 正文渲染成可粘贴进公众号编辑器的内联样式 HTML。"""
    theme = get_template(template)
    lines = body.replace("\r\n", "\n").split("\n")
    blocks: list[str] = []
    h2_index = 0

    if include_title:
        blocks.append(f'<h1 style="{theme.title}">{html_lib.escape(title)}</h1>')
    if include_summary and summary:
        blocks.append(f'<p style="{theme.summary}">{_inline_markdown(summary, theme)}</p>')

    paragraph: list[str] = []
    list_items: list[str] = []
    list_tag: str | None = None
    quote_lines: list[str] = []
    code_lines: list[str] = []
    in_code = False

    def flush_paragraph() -> None:
        if paragraph:
            content = _inline_markdown(" ".join(paragraph), theme)
            blocks.append(f'<p style="{theme.p}">{content}</p>')
            paragraph.clear()

    def flush_list() -> None:
        nonlocal list_tag
        if not list_items or not list_tag:
            list_items.clear()
            list_tag = None
            return
        if list_tag == "ul":
            items_html = "".join(
                f'<li style="{theme.li}">'
                + (f'<span style="{theme.bullet}">•</span>' if theme.bullet else "")
                + f"{_inline_markdown(item, theme)}</li>"
                for item in list_items
            )
            style = theme.ul
        else:
            items_html = "".join(
                f'<li style="{theme.li}">{_inline_markdown(item, theme)}</li>'
                for item in list_items
            )
            style = theme.ol
        blocks.append(f'<{list_tag} style="{style}">{items_html}</{list_tag}>')
        list_items.clear()
        list_tag = None

    def flush_quote() -> None:
        if quote_lines:
            quote_html = "".join(
                f'<p style="{theme.quote_text}">{_inline_markdown(line, theme)}</p>'
                for line in quote_lines
            )
            blocks.append(f'<blockquote style="{theme.quote}">{quote_html}</blockquote>')
            quote_lines.clear()

    def flush_code() -> None:
        if code_lines:
            code = html_lib.escape("\n".join(code_lines))
            blocks.append(
                f'<pre style="{theme.pre}">'
                f'<code style="font-family:{MONO};background:none;color:inherit;">{code}</code>'
                "</pre>"
            )
            code_lines.clear()

    for raw in lines:
        stripped = raw.rstrip().strip()

        if stripped.startswith("```"):
            if in_code:
                flush_code()
                in_code = False
            else:
                flush_paragraph()
                flush_list()
                flush_quote()
                in_code = True
            continue
        if in_code:
            code_lines.append(raw)
            continue

        if not stripped:
            flush_paragraph()
            flush_list()
            flush_quote()
            continue

        if stripped.startswith("### "):
            flush_paragraph()
            flush_list()
            flush_quote()
            blocks.append(f'<h3 style="{theme.h3}">{_inline_markdown(stripped[4:], theme)}</h3>')
            continue
        if stripped.startswith("## "):
            flush_paragraph()
            flush_list()
            flush_quote()
            h2_index += 1
            inner = _inline_markdown(stripped[3:], theme)
            if theme.h2_number:
                inner = f'<span style="{theme.h2_number}">{h2_index:02d}</span>' + inner
            blocks.append(f'<h2 style="{theme.h2}">{inner}</h2>')
            continue
        if stripped.startswith("# "):
            flush_paragraph()
            flush_list()
            flush_quote()
            h2_index += 1
            inner = _inline_markdown(stripped[2:], theme)
            if theme.h2_number:
                inner = f'<span style="{theme.h2_number}">{h2_index:02d}</span>' + inner
            blocks.append(f'<h2 style="{theme.h2}">{inner}</h2>')
            continue
        if stripped in {"---", "***", "___"}:
            flush_paragraph()
            flush_list()
            flush_quote()
            blocks.append(theme.divider)
            continue
        if stripped.startswith("> "):
            flush_paragraph()
            flush_list()
            quote_lines.append(stripped[2:])
            continue
        if re.match(r"^[-*]\s+", stripped):
            flush_paragraph()
            flush_quote()
            if list_tag not in (None, "ul"):
                flush_list()
            list_tag = "ul"
            list_items.append(re.sub(r"^[-*]\s+", "", stripped))
            continue
        if re.match(r"^\d+\.\s+", stripped):
            flush_paragraph()
            flush_quote()
            if list_tag not in (None, "ol"):
                flush_list()
            list_tag = "ol"
            list_items.append(re.sub(r"^\d+\.\s+", "", stripped))
            continue

        flush_list()
        flush_quote()
        if re.fullmatch(r"!\[[^\]]*\]\(https?://[^)\s]+\)", stripped):
            blocks.append(_inline_markdown(stripped, theme))
        else:
            paragraph.append(stripped)

    flush_paragraph()
    flush_list()
    flush_quote()
    flush_code()

    return (
        f'<section data-xing-export="wechat-html" data-template="{theme.id}" '
        f'style="{theme.wrap}">'
        + "".join(blocks)
        + "</section>"
    )
