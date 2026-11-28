"""把上传的文件读成纯文本。

五个分支（PDF / DOCX / Markdown / 纯文本 / 网页），每个都用现成的开源库，
没有一段是手写的格式解析：

    PDF       pypdf         纯 Python，BSD；版面还原一般，但文字流是对的
    DOCX      python-docx   只读段落与表格，不做样式
    Markdown  原文直出      语法本身是内容的一部分（标题层级、列表）
    纯文本    自己解码      utf-8 → gbk 回退，中文用户的老文件多是 GBK
    网页      trafilatura   正文抽取 + 去导航/评论，比 BeautifulSoup 手写规则可靠

**不做的三件事**，都是刻意的：

1. 不 OCR。扫描版 PDF 抽出来是空文本，这时报 ``ParseFailed`` 让人重传，
   比返回一份看起来成功、实际是空白知识库的资产好。
2. 不还原排版。知识条目最终要进提示词，空白多少不重要；表格按行拼成
   ``列 | 列`` 就够了。
3. 不做语言检测。文本进的是 ``to_tsvector('simple')`` 与向量，语言标签没有
   消费方。
"""

from __future__ import annotations

import io
import ipaddress
import re
import socket
from dataclasses import dataclass
from urllib.parse import urlparse
from zipfile import BadZipFile, ZipFile

import httpx

#: 单个文件的上限。和 presign 的校验共用，避免「预签名放行、解析时炸内存」。
MAX_BYTES = 50 * 1024 * 1024

#: 网页正文抓取的上限。一个 HTML 超过 5MB 基本不是文章。
MAX_HTML_BYTES = 5 * 1024 * 1024

#: 抓网页时的 UA。默认 UA 会被大量站点直接 403。
_USER_AGENT = (
    "Mozilla/5.0 (compatible; XING/1.0; +https://example.invalid/bot) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)


class ParseFailed(RuntimeError):
    """这份文件读不出文本。

    调用方（handler）把它转成 ``NonRetryableError``：同一个文件重试一百次
    还是同样的结果，重试只是烧额度并让队列里多一堆噪音。
    """


class UnsupportedFormat(ParseFailed):
    """认不出格式，或认出来了但没有对应的解析分支。"""


@dataclass(frozen=True, slots=True)
class ParsedDocument:
    """解析结果。``text`` 是唯一会被存进 ``knowledge_items.body`` 的东西。"""

    text: str
    title: str | None
    #: PDF / DOCX / MARKDOWN / TEXT / HTML —— 用来在日志与响应里说明「怎么读的」。
    kind: str


def _normalize(text: str) -> str:
    """统一换行、去掉行尾空白、把三个以上空行压成两个。

    不压成一个：段落边界是正文结构的一部分，全压平之后「一句话一段」和
    「三段合成一段」读起来是一样的，而前者常常是作者的写法。
    """
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = "\n".join(line.rstrip() for line in text.split("\n"))
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _decode_text(data: bytes) -> str:
    """按顺序试三种编码。

    不引 ``charset-normalizer``：它按统计猜，一两百字的短文件经常猜错，
    而猜错的表现是满屏乱码的「成功解析」。这里宁可明确失败。
    """
    for encoding in ("utf-8-sig", "utf-16", "gb18030"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise UnsupportedFormat("文件不是文本，也无法识别编码")


def sniff(data: bytes, filename: str, declared_mime: str = "") -> str:
    """判断这份字节到底是什么。

    先看魔数，再看扩展名，最后才信声明的 MIME —— 声明是最不可信的一环：
    浏览器给的 ``application/octet-stream`` 什么信息都没有，而把 .docx 改名成
    .pdf 也很常见。
    """
    if data.startswith(b"%PDF-"):
        return "PDF"
    if data.startswith(b"PK\x03\x04"):
        try:
            with ZipFile(io.BytesIO(data)) as archive:
                names = set(archive.namelist())
        except BadZipFile as exc:
            raise UnsupportedFormat("压缩包损坏，无法读取") from exc
        if "word/document.xml" in names:
            return "DOCX"
        raise UnsupportedFormat("这是压缩包，不是文档；请先解压再上传")

    suffix = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if suffix in {"md", "markdown", "mdx"}:
        return "MARKDOWN"
    if suffix in {"html", "htm"}:
        return "HTML"
    if suffix in {"txt", "text", "log"}:
        return "TEXT"

    head = data[:512].lstrip().lower()
    if head.startswith(b"<html") or head.startswith(b"<!doctype html"):
        return "HTML"
    if declared_mime.startswith("text/"):
        return "TEXT"
    raise UnsupportedFormat(f"不支持的文件类型：{suffix or declared_mime or '未知'}")


def _parse_pdf(data: bytes) -> tuple[str, str | None]:
    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            # 空密码能打开的加密 PDF 很常见（只是禁止编辑），试一次。
            try:
                reader.decrypt("")
            except Exception as exc:  # noqa: BLE001 - pypdf 抛的异常类型很多
                raise ParseFailed("PDF 有密码，无法读取") from exc
        pages = [page.extract_text() or "" for page in reader.pages]
    except ParseFailed:
        raise
    except Exception as exc:  # noqa: BLE001 - 损坏的 PDF 会抛各种底层异常
        raise ParseFailed(f"PDF 解析失败：{exc}") from exc

    text = _normalize("\n\n".join(pages))
    if not text:
        raise ParseFailed("PDF 里没有可提取的文字（可能是扫描件，需要先 OCR）")

    title = None
    try:
        meta = reader.metadata
        if meta is not None and meta.title:
            title = str(meta.title).strip() or None
    except Exception:  # noqa: BLE001 - 元数据缺失不该让整份文件失败
        title = None
    return text, title


def _parse_docx(data: bytes) -> tuple[str, str | None]:
    from docx import Document

    try:
        document = Document(io.BytesIO(data))
    except Exception as exc:  # noqa: BLE001
        raise ParseFailed(f"DOCX 解析失败：{exc}") from exc

    blocks: list[str] = [p.text for p in document.paragraphs]
    # 表格按行拼：单元格用 " | " 连起来。还原列宽没有意义，保住「同行是同一行」即可。
    for table in document.tables:
        for row in table.rows:
            cells = [cell.text.strip() for cell in row.cells]
            if any(cells):
                blocks.append(" | ".join(cells))

    text = _normalize("\n".join(blocks))
    if not text:
        raise ParseFailed("DOCX 里没有文字")

    title = (document.core_properties.title or "").strip() or None
    if not title:
        # 第一段通常是标题；太长就不是标题了，交给上层用文件名兜底。
        first = next((p.text.strip() for p in document.paragraphs if p.text.strip()), "")
        title = first if 0 < len(first) <= 120 else None
    return text, title


def _parse_html(html: str, *, url: str | None = None) -> tuple[str, str | None]:
    import trafilatura

    title = None
    try:
        meta = trafilatura.extract_metadata(html, default_url=url)
        if meta is not None and meta.title:
            title = meta.title.strip() or None
    except Exception:  # noqa: BLE001 - 元数据抽取失败不影响正文
        title = None

    # include_comments=False：评论不是作者的内容，混进知识库会污染「我的观点」。
    # include_tables=True：文章里的表格常常就是数据本身。
    text = trafilatura.extract(
        html,
        include_comments=False,
        include_tables=True,
        favor_recall=True,
    )
    if not text:
        raise ParseFailed("这个页面没有可提取的正文（可能需要登录，或是纯脚本渲染的页面）")
    return _normalize(text), title


def parse_document(data: bytes, *, filename: str, mime: str = "") -> ParsedDocument:
    """按魔数分派。``filename`` 只用于判断扩展名与兜底标题。"""
    if not data:
        raise ParseFailed("文件是空的")
    if len(data) > MAX_BYTES:
        raise ParseFailed(f"文件超过 {MAX_BYTES // 1024 // 1024}MB")

    kind = sniff(data, filename, mime)
    if kind == "PDF":
        text, title = _parse_pdf(data)
    elif kind == "DOCX":
        text, title = _parse_docx(data)
    elif kind == "HTML":
        # 本地 HTML 文件没有基地址，相对链接不去解析。
        text, title = _parse_html(_decode_text(data))
    else:
        text = _normalize(_decode_text(data))
        title = None
        if not text:
            raise ParseFailed("文件里没有文字")

    return ParsedDocument(
        text=text,
        title=title or _title_from_filename(filename),
        kind=kind,
    )


def _title_from_filename(filename: str) -> str:
    stem = filename.rsplit("/", 1)[-1]
    if "." in stem:
        stem = stem.rsplit(".", 1)[0]
    return stem.strip() or "未命名"


# ---------------------------------------------------------------- 网页


def _ensure_public_host(url: str) -> None:
    """拒绝指向内网的 URL。

    没有这一步，``POST /knowledge/url`` 就是一个从服务器发起、由用户指定目标
    的请求器：``http://169.254.169.254/latest/meta-data/`` 能读到云主机的临时
    凭证，``http://db:5432`` 能探内网端口。解析域名后逐个地址检查，比字符串
    黑名单可靠（``http://127.0.0.1`` 与 ``http://2130706433`` 是同一台机器）。
    """
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        raise ParseFailed("只支持 http / https 链接")
    host = parsed.hostname
    if not host:
        raise ParseFailed("链接里没有主机名")

    try:
        infos = socket.getaddrinfo(host, None)
    except OSError as exc:
        raise ParseFailed(f"无法解析域名：{host}") from exc

    for info in infos:
        address = ipaddress.ip_address(info[4][0])
        if (
            address.is_private
            or address.is_loopback
            or address.is_link_local
            or address.is_reserved
            or address.is_multicast
            or address.is_unspecified
        ):
            raise ParseFailed(f"不允许抓取内网地址：{host}")


@dataclass(frozen=True, slots=True)
class FetchedPage:
    """抓回来的网页。存原始 HTML 而不是正文：解析失败要能重试，而重试不该
    重新打扰对方站点 —— 字节已经在对象存储里了。"""

    html: bytes
    final_url: str


async def fetch_html(url: str, *, timeout: float = 20.0) -> FetchedPage:
    """抓一个网页的原始 HTML。

    重定向会被跟随，但跟随之后**重新校验**最终地址 —— 一个公网 URL 302 到
    ``http://169.254.169.254`` 是绕过初次检查的标准手法。
    """
    _ensure_public_host(url)

    try:
        async with httpx.AsyncClient(
            timeout=timeout,
            follow_redirects=True,
            headers={"User-Agent": _USER_AGENT, "Accept-Language": "zh-CN,zh;q=0.9"},
        ) as client:
            response = await client.get(url)
            response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        raise ParseFailed(f"目标站点返回 {exc.response.status_code}") from exc
    except httpx.HTTPError as exc:
        # 网络类失败：重试有意义，所以归到 ParseFailed 而不是 UnsupportedFormat。
        raise ParseFailed(f"抓取失败：{exc}") from exc

    if len(response.content) > MAX_HTML_BYTES:
        raise ParseFailed("页面过大")

    _ensure_public_host(str(response.url))
    return FetchedPage(html=response.content, final_url=str(response.url))


async def parse_url(url: str, *, timeout: float = 20.0) -> ParsedDocument:
    """抓一个网页并抽正文。给「只要文本、不要资产」的调用方用。"""
    page = await fetch_html(url, timeout=timeout)
    text, title = _parse_html(page.html.decode("utf-8", errors="replace"), url=page.final_url)
    parsed_url = urlparse(page.final_url)
    return ParsedDocument(
        text=text,
        title=title or parsed_url.path.rsplit("/", 1)[-1] or parsed_url.netloc,
        kind="HTML",
    )


__all__ = [
    "MAX_BYTES",
    "FetchedPage",
    "ParsedDocument",
    "ParseFailed",
    "UnsupportedFormat",
    "fetch_html",
    "parse_document",
    "parse_url",
    "sniff",
]
