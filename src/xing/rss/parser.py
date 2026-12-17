"""RSS 2.0 / RSS 1.0 (RDF) / Atom 解析。

只做采集需要的字段：标题、链接、摘要、发布时间、作者、分类。
**不解析正文**——热点入库的合规要求是只存标题、摘要、链接与时间，
再把 ``content:encoded`` 这类全文当摘要存进去，就等于绕过这条规则。

摘要会去 HTML 并截到 1000 字符；原始正文不会出现在任何返回结构里。
"""

from __future__ import annotations

import hashlib
import html
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse

SUMMARY_MAX_CHARS = 1000
TITLE_MAX_CHARS = 500
AUTHOR_MAX_CHARS = 200
CATEGORY_MAX_COUNT = 10
EXTERNAL_ID_MAX_CHARS = 255

_XML_DECL_ENCODING = re.compile(rb"encoding=[\"']([A-Za-z0-9._-]+)[\"']")
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_WS = re.compile(r"\s+")
_TRACKING_QUERY_PREFIXES = ("utm_",)
_TRACKING_QUERY_KEYS = {"fbclid", "gclid", "spm", "from", "source"}


class FeedParseError(ValueError):
    """feed 不是可识别的 RSS/Atom XML。"""


class OpmlParseError(ValueError):
    """OPML 文件无法解析或没有可用的订阅地址。"""


@dataclass(frozen=True, slots=True)
class OpmlFeed:
    """OPML 里的一条订阅源。"""

    title: str
    feed_url: str
    site_url: str | None
    category: str | None


@dataclass(frozen=True, slots=True)
class ParsedOpml:
    title: str | None
    feeds: tuple[OpmlFeed, ...]


@dataclass(frozen=True, slots=True)
class FeedItem:
    external_id: str
    title: str
    summary: str | None
    url: str | None
    published_at: datetime | None
    author: str | None
    categories: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ParsedFeed:
    title: str | None
    site_url: str | None
    description: str | None
    items: tuple[FeedItem, ...]


class _TextExtractor(HTMLParser):
    """把 HTML 片段变成纯文本；跳过 script/style。"""

    _SKIP = {"script", "style", "noscript"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in self._SKIP:
            self._skip_depth += 1
        elif tag.lower() in {"br", "p", "div", "li", "tr", "h1", "h2", "h3"}:
            self.parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in self._SKIP and self._skip_depth:
            self._skip_depth -= 1

    def handle_data(self, data: str) -> None:
        if not self._skip_depth:
            self.parts.append(data)


def _strip_html(value: str | None) -> str:
    if not value:
        return ""
    if "<" in value and ">" in value:
        parser = _TextExtractor()
        try:
            parser.feed(value)
            parser.close()
            value = "".join(parser.parts)
        except Exception:  # noqa: BLE001 - 坏 HTML 不该让整份 feed 失败
            pass
    value = html.unescape(value)
    return _WS.sub(" ", value).strip()


def _clip(value: str, limit: int) -> str:
    value = value.strip()
    return value if len(value) <= limit else value[: limit - 1].rstrip() + "…"


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _children(element: ET.Element, name: str) -> list[ET.Element]:
    return [child for child in list(element) if _local(child.tag) == name]


def _first_child(element: ET.Element, *names: str) -> ET.Element | None:
    for child in list(element):
        if _local(child.tag) in names:
            return child
    return None


def _element_text(element: ET.Element | None) -> str:
    if element is None:
        return ""
    return _WS.sub(" ", "".join(element.itertext())).strip()


def _first_text(element: ET.Element, *names: str) -> str:
    return _element_text(_first_child(element, *names))


def _decode(data: bytes) -> str:
    if data.startswith((b"\xef\xbb\xbf",)):
        return data.decode("utf-8-sig", errors="replace")
    candidates: list[str] = []
    if match := _XML_DECL_ENCODING.search(data[:200]):
        candidates.append(match.group(1).decode("ascii", errors="ignore"))
    candidates.extend(["utf-8", "gb18030", "latin-1"])
    for encoding in candidates:
        try:
            return data.decode(encoding)
        except (LookupError, UnicodeDecodeError):
            continue
    return data.decode("utf-8", errors="replace")


def _normalize_url(url: str | None, *, base: str | None = None) -> str | None:
    if not url:
        return None
    value = html.unescape(url.strip())
    if base:
        value = urljoin(base, value)
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return None
    query = [
        (key, item)
        for key, item in parse_qsl(parsed.query, keep_blank_values=True)
        if not key.lower().startswith(_TRACKING_QUERY_PREFIXES)
        and key.lower() not in _TRACKING_QUERY_KEYS
    ]
    return urlunparse(
        (parsed.scheme, parsed.netloc.lower(), parsed.path, parsed.params, urlencode(query), "")
    )


def _parse_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    text = value.strip()
    try:
        parsed = parsedate_to_datetime(text)
    except (TypeError, ValueError, OverflowError):
        parsed = None
    if parsed is None:
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _atom_link(entry: ET.Element, *, base: str) -> str | None:
    candidates = _children(entry, "link")
    preferred: list[ET.Element] = []
    for link in candidates:
        rel = (link.attrib.get("rel") or "alternate").lower()
        if rel == "alternate":
            preferred.append(link)
    for link in preferred or candidates:
        href = link.attrib.get("href") or _element_text(link)
        if href:
            return _normalize_url(href, base=base)
    return None


def _stable_id(value: str) -> str:
    """短值原样返回；超长值哈希，避免截断后两条不同链接撞成同一 external_id。"""
    if len(value) <= EXTERNAL_ID_MAX_CHARS:
        return value
    return "sha256:" + hashlib.sha256(value.encode("utf-8")).hexdigest()[:48]

def _item_identity(
    *,
    link: str | None,
    guid: str,
    title: str,
    published_at: datetime | None,
    summary: str | None,
    feed_key: str,
) -> str:
    if link:
        return _stable_id(link)
    if guid:
        # 非 URL 的 guid 只在 feed 内唯一（WordPress 常见 ?p=123）。
        # 加 feed_key 防止不同源的同名 guid 互相覆盖。
        normalized_guid = _normalize_url(guid)
        if normalized_guid:
            return _stable_id(normalized_guid)
        return _stable_id(f"{feed_key}:{guid}")
    published = published_at.isoformat() if published_at else ""
    material = f"{feed_key}|{title}|{published}|{summary or ''}"
    return _stable_id(material)


def _feed_key(feed_url: str | None) -> str:
    return hashlib.sha256((feed_url or "").encode("utf-8")).hexdigest()[:10]


def _parse_rss_items(channel: ET.Element, *, feed_url: str | None) -> list[FeedItem]:
    items: list[FeedItem] = []
    feed_key = _feed_key(feed_url)
    for node in _children(channel, "item"):
        title = _clip(_strip_html(_first_text(node, "title")), TITLE_MAX_CHARS)
        link_node = _first_child(node, "link")
        link = _normalize_url(
            _first_text(node, "link")
            or (link_node.attrib.get("href") if link_node is not None else None),
            base=feed_url,
        )
        guid = _first_text(node, "guid", "id")
        summary_raw = _first_text(node, "description", "summary", "encoded")
        summary = _clip(_strip_html(summary_raw), SUMMARY_MAX_CHARS) or None
        published_at = _parse_datetime(
            _first_text(node, "pubdate", "published", "updated", "date")
        )
        author = _clip(
            _strip_html(_first_text(node, "author", "creator")), AUTHOR_MAX_CHARS
        ) or None
        categories: list[str] = []
        for category in _children(node, "category"):
            value = _clip(
                _strip_html(_element_text(category) or category.attrib.get("term", "")), 60
            )
            if value and value not in categories:
                categories.append(value)
            if len(categories) >= CATEGORY_MAX_COUNT:
                break
        if not title and not link:
            continue
        external_id = _item_identity(
            link=link,
            guid=guid,
            title=title,
            published_at=published_at,
            summary=summary,
            feed_key=feed_key,
        )
        items.append(
            FeedItem(
                external_id=external_id,
                title=title or "(无标题)",
                summary=summary,
                url=link,
                published_at=published_at,
                author=author,
                categories=tuple(categories),
            )
        )
    return items


def _parse_atom_items(feed: ET.Element, *, feed_url: str | None) -> list[FeedItem]:
    items: list[FeedItem] = []
    feed_key = _feed_key(feed_url)
    for node in _children(feed, "entry"):
        title = _clip(_strip_html(_first_text(node, "title")), TITLE_MAX_CHARS)
        link = _atom_link(node, base=feed_url or "")
        guid = _first_text(node, "id")
        summary_raw = _first_text(node, "summary", "content")
        summary = _clip(_strip_html(summary_raw), SUMMARY_MAX_CHARS) or None
        published_at = _parse_datetime(_first_text(node, "published", "updated"))
        author_node = _first_child(node, "author")
        author = (
            _clip(
                _strip_html(
                    _first_text(author_node, "name") if author_node is not None else ""
                ),
                AUTHOR_MAX_CHARS,
            )
            or None
        )
        categories: list[str] = []
        for category in _children(node, "category"):
            value = _clip(
                _strip_html(category.attrib.get("term") or _element_text(category)), 60
            )
            if value and value not in categories:
                categories.append(value)
            if len(categories) >= CATEGORY_MAX_COUNT:
                break
        if not title and not link:
            continue
        external_id = _item_identity(
            link=link,
            guid=guid,
            title=title,
            published_at=published_at,
            summary=summary,
            feed_key=feed_key,
        )
        items.append(
            FeedItem(
                external_id=external_id,
                title=title or "(无标题)",
                summary=summary,
                url=link,
                published_at=published_at,
                author=author,
                categories=tuple(categories),
            )
        )
    return items


def parse_opml(data: bytes) -> ParsedOpml:
    """解析 OPML 订阅列表，返回去重后的 feed 地址。

    只认 ``xmlUrl``（兼容少量导出器使用的 ``url`` + rss/atom 类型）。
    嵌套文件夹（没有 feed 地址的 outline）的文字作为分类传给子订阅。
    """
    if not data or not data.strip():
        raise OpmlParseError("OPML 内容为空")
    text = _CONTROL_CHARS.sub("", _decode(data))
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise OpmlParseError("不是合法的 OPML XML") from exc
    if _local(root.tag) != "opml":
        raise OpmlParseError("无法识别的 OPML 格式")

    head = _first_child(root, "head")
    title = None
    if head is not None:
        title = _clip(_strip_html(_first_text(head, "title")), TITLE_MAX_CHARS) or None
    body = _first_child(root, "body")
    if body is None:
        raise OpmlParseError("OPML 缺少 body")

    feeds: list[OpmlFeed] = []
    seen: set[str] = set()

    def walk(node: ET.Element, category: str | None) -> None:
        for child in list(node):
            if _local(child.tag) != "outline":
                continue
            attrs = {key.lower(): value for key, value in child.attrib.items()}
            raw_feed = (attrs.get("xmlurl") or "").strip()
            if not raw_feed and attrs.get("type", "").strip().lower() in {
                "rss",
                "atom",
                "feed",
            }:
                raw_feed = (attrs.get("url") or "").strip()
            outline_title = _clip(
                _strip_html(attrs.get("text") or attrs.get("title") or ""),
                TITLE_MAX_CHARS,
            )
            if raw_feed:
                feed_url = _normalize_url(raw_feed)
                if not feed_url:
                    raise OpmlParseError(f"OPML 中的订阅地址无效：{raw_feed[:120]}")
                if feed_url not in seen:
                    seen.add(feed_url)
                    site_url = _normalize_url(attrs.get("htmlurl"))
                    feeds.append(
                        OpmlFeed(
                            title=outline_title or feed_url,
                            feed_url=feed_url,
                            site_url=site_url,
                            category=category,
                        )
                    )
                # feed outline 一般不再嵌套，但也兼容：继续向下遍历，
                # 继承它的标题作为子项分类。
                walk(child, outline_title or category)
            else:
                walk(child, outline_title or category)

    walk(body, None)
    if not feeds:
        raise OpmlParseError("OPML 中没有找到订阅源")
    return ParsedOpml(title=title, feeds=tuple(feeds))


def parse_feed(data: bytes, *, feed_url: str | None = None) -> ParsedFeed:
    """解析 feed 字节。失败抛 :class:`FeedParseError`。

    ``feed_url`` 用于解析相对链接，并给非 URL 的 guid 加源级前缀。
    """
    if not data or not data.strip():
        raise FeedParseError("feed 内容为空")
    text = _CONTROL_CHARS.sub("", _decode(data))
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise FeedParseError("不是合法的 RSS/Atom XML") from exc

    root_name = _local(root.tag)
    if root_name == "rss":
        channel = _first_child(root, "channel")
        if channel is None:
            raise FeedParseError("RSS 缺少 channel")
        title = _clip(_strip_html(_first_text(channel, "title")), TITLE_MAX_CHARS) or None
        site_url = _normalize_url(_first_text(channel, "link"), base=feed_url)
        description = _clip(_strip_html(_first_text(channel, "description")), 500) or None
        return ParsedFeed(
            title=title,
            site_url=site_url,
            description=description,
            items=tuple(_parse_rss_items(channel, feed_url=feed_url)),
        )

    if root_name == "rdf":
        channel = _first_child(root, "channel")
        title = (
            _clip(
                _strip_html(_first_text(channel, "title") if channel is not None else ""),
                TITLE_MAX_CHARS,
            )
            or None
        )
        site_url = _normalize_url(
            _first_text(channel, "link") if channel is not None else "", base=feed_url
        )
        description = (
            _clip(
                _strip_html(
                    _first_text(channel, "description") if channel is not None else ""
                ),
                500,
            )
            or None
        )
        # RDF 的 item 在根下，不在 channel 里，所以直接收集根级 item。
        feed_key = _feed_key(feed_url)
        items: list[FeedItem] = []
        for node in (el for el in list(root) if _local(el.tag) == "item"):
            title_value = _clip(_strip_html(_first_text(node, "title")), TITLE_MAX_CHARS)
            link = _normalize_url(_first_text(node, "link"), base=feed_url)
            guid = _first_text(node, "guid", "id") or node.attrib.get(
                "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}about", ""
            )
            summary = (
                _clip(
                    _strip_html(_first_text(node, "description", "encoded")),
                    SUMMARY_MAX_CHARS,
                )
                or None
            )
            published_at = _parse_datetime(
                _first_text(node, "date", "pubdate", "published")
            )
            if not title_value and not link:
                continue
            items.append(
                FeedItem(
                    external_id=_item_identity(
                        link=link,
                        guid=guid,
                        title=title_value,
                        published_at=published_at,
                        summary=summary,
                        feed_key=feed_key,
                    ),
                    title=title_value or "(无标题)",
                    summary=summary,
                    url=link,
                    published_at=published_at,
                    author=None,
                    categories=(),
                )
            )
        return ParsedFeed(
            title=title,
            site_url=site_url,
            description=description,
            items=tuple(items),
        )

    if root_name == "feed":
        title = _clip(_strip_html(_first_text(root, "title")), TITLE_MAX_CHARS) or None
        site_url = _atom_link(root, base=feed_url or "")
        subtitle = _clip(_strip_html(_first_text(root, "subtitle")), 500) or None
        return ParsedFeed(
            title=title,
            site_url=site_url,
            description=subtitle,
            items=tuple(_parse_atom_items(root, feed_url=feed_url)),
        )

    # 少数源直接返回 <channel> 根节点。
    if root_name == "channel":
        title = _clip(_strip_html(_first_text(root, "title")), TITLE_MAX_CHARS) or None
        site_url = _normalize_url(_first_text(root, "link"), base=feed_url)
        return ParsedFeed(
            title=title,
            site_url=site_url,
            description=None,
            items=tuple(_parse_rss_items(root, feed_url=feed_url)),
        )

    raise FeedParseError("无法识别的 feed 格式")


__all__ = [
    "FeedItem",
    "FeedParseError",
    "OpmlFeed",
    "OpmlParseError",
    "ParsedFeed",
    "ParsedOpml",
    "parse_feed",
    "parse_opml",
]
