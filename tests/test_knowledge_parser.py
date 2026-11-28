"""解析器的纯函数测试。

没有一份 fixture 是二进制文件：PDF 用 fpdf2 现生成，DOCX 用 python-docx 现生成 ——
仓库里塞二进制，改一次内容就再也看不懂 diff 里变的是什么。

验收口径直接写成断言：**抽出来的字数与原文字数误差 < 2%**。不写「大约相等」，
因为「大约」在 PDF 断行、表格拆分这些地方会悄悄放宽到不可用。
"""

from __future__ import annotations

import io

import pytest
from docx import Document
from fpdf import FPDF

from xing.knowledge.parser import (
    ParseFailed,
    UnsupportedFormat,
    parse_document,
    parse_url,
    sniff,
)

MD = """# 定价的三种错觉

按席位收费在工具型产品里成立，在平台型产品里不成立。

## 一、成本错觉

边际成本接近零，不等于价格应该接近零。
"""


def _docx_bytes(paragraphs: list[str], *, title: str = "季度复盘") -> bytes:
    document = Document()
    document.core_properties.title = title
    for text in paragraphs:
        document.add_paragraph(text)
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "渠道"
    table.cell(0, 1).text = "转化"
    table.cell(1, 0).text = "搜索"
    table.cell(1, 1).text = "3.1%"
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _pdf_bytes(lines: list[str]) -> bytes:
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", size=12)
    for line in lines:
        pdf.multi_cell(0, 8, line, new_x="LMARGIN", new_y="NEXT")
    return bytes(pdf.output())


def test_markdown_keeps_structure() -> None:
    """Markdown 不做语法剥离：标题层级、列表符号是内容结构，剥掉反而丢信息。"""
    parsed = parse_document(MD.encode(), filename="pricing.md")

    assert parsed.kind == "MARKDOWN"
    assert parsed.text == MD.strip()
    assert parsed.title == "pricing"  # 文件名兜底，md 自己不带元数据
    assert "## 一、成本错觉" in parsed.text


def test_charset_fallback_reads_gbk() -> None:
    """中文用户的老 .txt 多是 GBK。只试 utf-8 会得到一份乱码的「成功解析」。"""
    text = "这是二〇一六年的旧笔记，当时还在用 GBK。"
    parsed = parse_document(text.encode("gb18030"), filename="old.txt")

    assert parsed.kind == "TEXT"
    assert parsed.text == text


def test_pdf_char_count_within_two_percent() -> None:
    lines = [
        "Pricing is a signal, not a number.",
        "Seat based pricing works for tools, not for platforms.",
        "Marginal cost near zero does not imply price near zero.",
    ]
    original = "\n".join(lines)
    parsed = parse_document(_pdf_bytes(lines), filename="pricing.pdf")

    assert parsed.kind == "PDF"
    assert abs(len(parsed.text) - len(original)) / len(original) < 0.02
    assert "signal, not a number" in parsed.text


def test_docx_reads_paragraphs_and_tables() -> None:
    body = ["这一季度复盘的结论只有一句：转化率的提升来自文案，不来自投放。"]
    parsed = parse_document(
        _docx_bytes(body), filename="review.docx", mime="application/vnd.openxmlformats"
    )

    assert parsed.kind == "DOCX"
    assert parsed.title == "季度复盘"  # core_properties.title 优先于首段
    assert body[0] in parsed.text
    # 表格按行拼，同行用 " | " 连起来：列宽不重要，同行的关系重要。
    assert "渠道 | 转化" in parsed.text
    assert "搜索 | 3.1%" in parsed.text


def test_docx_renamed_to_pdf_is_detected_by_magic() -> None:
    """把 .docx 改名成 .pdf 很常见。信扩展名会得到一份「PDF 解析失败」的误导。"""
    data = _docx_bytes(["正文"])
    assert sniff(data, "renamed.pdf", "application/pdf") == "DOCX"


def test_plain_zip_is_rejected_with_actionable_message() -> None:
    import zipfile

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("a.txt", "hi")

    with pytest.raises(UnsupportedFormat) as exc:
        parse_document(buffer.getvalue(), filename="bundle.zip")
    assert "解压" in str(exc.value)


def test_empty_and_binary_files_fail_loudly() -> None:
    with pytest.raises(ParseFailed):
        parse_document(b"", filename="empty.txt")
    with pytest.raises(UnsupportedFormat):
        parse_document(b"\x00\x01\x02\x03" * 100, filename="blob.bin")


def test_blank_pdf_reports_scan_instead_of_empty_success() -> None:
    """扫描件抽出来是空的。返回一条空知识比报错更糟：知识库看起来有内容。"""
    pdf = FPDF()
    pdf.add_page()
    data = bytes(pdf.output())

    with pytest.raises(ParseFailed) as exc:
        parse_document(data, filename="scan.pdf")
    assert "扫描" in str(exc.value)


async def test_url_rejects_private_and_link_local_hosts() -> None:
    """SSRF 防护：没有这一步，这个端点就是「以服务器身份访问任意内网地址」。"""
    for url in ("http://127.0.0.1/admin", "http://169.254.169.254/latest/meta-data/"):
        with pytest.raises(ParseFailed) as exc:
            await parse_url(url)
        assert "内网" in str(exc.value)


async def test_url_rejects_non_http_scheme() -> None:
    with pytest.raises(ParseFailed):
        await parse_url("file:///etc/passwd")
