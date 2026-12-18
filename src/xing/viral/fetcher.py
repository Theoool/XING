"""真实爆款链接抓取：SSRF 安全抓取 + 平台适配解析。

设计取舍：

- **抓取**：用户给的 URL 是外部输入，服务端不能当开放代理。这里复用 RSS 抓取器
  的「解析 → 校验公网 IP → 固定 IP 发请求 + 保留 Host/SNI」策略，逐跳校验重定向，
  流式读响应并限制 10MB；
- **解析**：先走平台适配（小红书 __INITIAL_STATE__、B 站 __INITIAL_STATE__、
  公众号 #js_content），没命中再退回通用网页抽取（trafilatura + og/meta）；
- **诚实**：小红书/抖音这类需要登录或强反爬的页面很可能拿不到数据，此时抛
  ``ViralLinkError`` 让前端提示「请手动粘贴正文」，不假装成功；
- 纯解析函数（``parse_viral_html``）与网络（``fetch_viral_html``）分开，可离线单测。
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import re
import socket
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx

from xing.core.config import settings

MAX_VIRAL_HTML_BYTES = 10 * 1024 * 1024
MAX_REDIRECTS = 5

_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
_ACCEPT = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
_ACCEPT_LANGUAGE = "zh-CN,zh;q=0.9,en;q=0.6"

_PLATFORM_HOSTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("xiaohongshu", ("xiaohongshu.com", "xhslink.com")),
    ("wechat", ("mp.weixin.qq.com",)),
    ("douyin", ("douyin.com", "iesdouyin.com")),
    ("zhihu", ("zhihu.com",)),
    ("bilibili", ("bilibili.com", "b23.tv")),
)

_JS_UNDEFINED_RE = re.compile(r"([:\[,]\s*)undefined\b")
_COUNT_RE = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*([万wW亿千kK]?)\s*\+?\s*$")
_COUNT_UNITS = {"万": 1e4, "w": 1e4, "W": 1e4, "亿": 1e8, "千": 1e3, "k": 1e3, "K": 1e3}
_ISO_DATE_ONLY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_CHARSET_RE = re.compile(rb"charset\s*=\s*[\"']?\s*([a-zA-Z0-9_-]+)", re.IGNORECASE)
_WECHAT_CT_RE = re.compile(r"var\s+ct\s*=\s*[\"']?(\d{10})")
_WECHAT_CREATE_RE = re.compile(r"create_time\s*[:=]\s*[\"']?(\d{10})")
_WECHAT_PUB_TIME_RE = re.compile(r"publish_time\s*[:=]\s*[\"']?(\d{10})")
_WHITESPACE_RE = re.compile(r"[ \t\r\f\v]+")
_MULTI_NEWLINE_RE = re.compile(r"\n{3,}")
_EMPTY_LINE_RE = re.compile(r"\n\s*\n+")


class ViralLinkError(RuntimeError):
    """链接抓取/解析失败。``code`` 直接作为 API problem 的 code。"""

    def __init__(self, message: str, *, code: str = "VIRAL_FETCH_FAILED") -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class FetchedViralLink:
    """一条爆款链接的解析结果（足以直接创建 viral_report）。"""

    platform: str
    source_url: str
    final_url: str
    title: str
    body: str
    author: str | None = None
    metrics: dict[str, Any] = field(default_factory=dict)
    published_at: str | None = None
    confidence: str = "LOW"
    warnings: tuple[str, ...] = ()
    adapter: str = "generic"


# ---------------------------------------------------------------------------
# 通用小工具
# ---------------------------------------------------------------------------


def normalize_url(raw: str) -> str:
    """去空白、补 https://；只接受 http/https 且带主机名的 URL。"""
    value = (raw or "").strip()
    if not value:
        raise ViralLinkError("链接不能为空", code="VIRAL_URL_INVALID")
    if "://" not in value and "." in value.split("/", 1)[0]:
        value = "https://" + value
    try:
        parsed = urlsplit(value)
    except ValueError as exc:
        raise ViralLinkError("链接格式不正确", code="VIRAL_URL_INVALID") from exc
    if parsed.scheme not in {"http", "https"}:
        raise ViralLinkError("只支持 http / https 链接", code="VIRAL_URL_INVALID")
    if not parsed.hostname:
        raise ViralLinkError("链接缺少主机名", code="VIRAL_URL_INVALID")
    if parsed.username is not None or parsed.password is not None:
        raise ViralLinkError("链接不能包含用户名或密码", code="VIRAL_URL_INVALID")
    if len(value) > 2000:
        raise ViralLinkError("链接过长", code="VIRAL_URL_INVALID")
    return value


def detect_platform(url: str) -> str:
    """按域名判断平台；未知域名归 generic。"""
    host = (urlsplit(url).hostname or "").lower()
    for platform, suffixes in _PLATFORM_HOSTS:
        if any(host == suffix or host.endswith("." + suffix) for suffix in suffixes):
            return platform
    return "generic"


def parse_count(value: Any) -> int | None:
    """把 1200 / 1.2万 / 3.4k / 10万+ 统一成整数；无法识别返回 None。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return max(0, int(value)) if value >= 0 else None
    text = str(value).strip().replace(",", "").replace("，", "")
    match = _COUNT_RE.match(text)
    if match is None:
        return None
    number = float(match.group(1))
    unit = match.group(2)
    return int(round(number * _COUNT_UNITS.get(unit, 1.0)))


def _clean_text(value: Any) -> str | None:
    if value is None:
        return None
    text = _WHITESPACE_RE.sub(" ", str(value)).strip().strip("\u200b").strip()
    return text or None


def _normalize_body(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\u00a0", " ")
    lines = [_WHITESPACE_RE.sub(" ", line).strip() for line in text.split("\n")]
    merged = "\n".join(line for line in lines if line)
    return _MULTI_NEWLINE_RE.sub("\n\n", merged).strip()


def _iso_from_epoch(value: Any) -> str | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if num <= 0:
        return None
    if num > 1e12:  # 毫秒时间戳
        num = num / 1000.0
    try:
        dt = datetime.fromtimestamp(num, tz=UTC)
    except (OverflowError, OSError, ValueError):
        return None
    now = datetime.now(UTC)
    if dt.year < 2000 or dt > now + timedelta(days=2):
        return None
    return dt.isoformat()


def _normalize_date_text(value: Any) -> str | None:
    """trafilatura 的 date 可能是纯日期或 ISO 时间；统一成可解析字符串。"""
    text = _clean_text(value)
    if not text:
        return None
    if _ISO_DATE_ONLY_RE.match(text):
        return text
    candidate = text.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(candidate)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.isoformat()


def age_hours_from_published(published_at: str | None) -> float | None:
    """从完整 ISO 时间估算发布小时数；纯日期或过旧/未来时间返回 None。"""
    if not published_at or "T" not in published_at:
        return None
    try:
        dt = datetime.fromisoformat(published_at.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    delta = (datetime.now(UTC) - dt).total_seconds() / 3600.0
    if delta <= 0 or delta > 24 * 365:
        return None
    return round(delta, 2)


def _compact_metrics(**raw: Any) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in raw.items():
        if value is not None:
            out[key] = value
    return out


# ---------------------------------------------------------------------------
# SSRF 安全抓取（与 rss/fetcher.py 同一套 pinned-IP 策略）
# ---------------------------------------------------------------------------


def _is_public_ip(value: str) -> bool:
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return False
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return bool(
        address.is_global
        and not address.is_private
        and not address.is_loopback
        and not address.is_link_local
        and not address.is_reserved
        and not address.is_multicast
        and not address.is_unspecified
    )


def _resolve_public_address_sync(host: str) -> str:
    literal = host.strip("[]")
    try:
        ipaddress.ip_address(literal)
    except ValueError:
        try:
            infos = socket.getaddrinfo(literal, None, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise ViralLinkError(f"无法解析域名：{host}", code="VIRAL_URL_INVALID") from exc
        resolved = [str(info[4][0]) for info in infos]
    else:
        resolved = [literal]

    addresses: list[str] = []
    for raw in resolved:
        if not _is_public_ip(raw):
            raise ViralLinkError(f"不允许抓取内网地址：{host}", code="VIRAL_URL_UNSAFE")
        addresses.append(raw)
    if not addresses:
        raise ViralLinkError(f"域名没有可用地址：{host}", code="VIRAL_URL_INVALID")
    return addresses[0]


async def _resolve_public_address(host: str) -> str:
    return await asyncio.to_thread(_resolve_public_address_sync, host)


def _validate_target(url: str) -> tuple[str, str, str]:
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"}:
        raise ViralLinkError("只支持 http / https 链接", code="VIRAL_URL_INVALID")
    if not parsed.hostname:
        raise ViralLinkError("链接缺少主机名", code="VIRAL_URL_INVALID")
    if parsed.username is not None or parsed.password is not None:
        raise ViralLinkError("链接不能包含用户名或密码", code="VIRAL_URL_INVALID")
    hostname = parsed.hostname.lower()
    host_header = f"[{hostname}]" if ":" in hostname else hostname
    if parsed.port is not None and not (
        (parsed.scheme == "http" and parsed.port == 80)
        or (parsed.scheme == "https" and parsed.port == 443)
    ):
        host_header = f"{host_header}:{parsed.port}"
    return hostname, host_header, parsed.scheme


async def _pinned_target(url: str) -> tuple[str, str, str]:
    hostname, host_header, scheme = _validate_target(url)
    if settings.rss_allow_private_hosts:
        return hostname, url, host_header
    address = await _resolve_public_address(hostname)
    parsed = urlsplit(url)
    pinned_host = f"[{address}]" if ":" in address else address
    port = f":{parsed.port}" if parsed.port is not None else ""
    pinned = urlunsplit((scheme, f"{pinned_host}{port}", parsed.path, parsed.query, ""))
    return hostname, pinned, host_header


def _decode_html(data: bytes) -> str:
    match = _CHARSET_RE.search(data[:4096])
    encodings: list[str] = ["utf-8"]
    if match is not None:
        declared = match.group(1).decode("ascii", errors="ignore").lower()
        if declared in {"gb2312", "gbk", "gb_2312-80"}:
            declared = "gb18030"
        if declared:
            encodings.insert(0, declared)
    for encoding in encodings:
        try:
            return data.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", errors="replace")


async def fetch_viral_html(url: str, *, timeout: float = 12.0) -> tuple[str, str]:
    """抓取网页 HTML，返回 ``(html_text, final_url)``。

    逐跳跟随重定向并重新做 SSRF 校验；流式读取并在下载过程中执行 10MB 上限。
    """
    current = normalize_url(url)
    max_mb = MAX_VIRAL_HTML_BYTES // (1024 * 1024)
    base_headers = {
        "User-Agent": _USER_AGENT,
        "Accept": _ACCEPT,
        "Accept-Language": _ACCEPT_LANGUAGE,
    }
    try:
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
            for _ in range(MAX_REDIRECTS + 1):
                hostname, pinned, host_header = await _pinned_target(current)
                headers = {**base_headers, "Host": host_header}
                extensions = {"sni_hostname": hostname} if current.startswith("https://") else None
                request = client.build_request(
                    "GET", pinned, headers=headers, extensions=extensions
                )
                response = await client.send(request, stream=True)
                if response.status_code in {301, 302, 303, 307, 308}:
                    location = response.headers.get("location")
                    await response.aclose()
                    if not location:
                        raise ViralLinkError("重定向响应缺少 Location", code="VIRAL_FETCH_FAILED")
                    current = urljoin(current, location)
                    continue
                if response.status_code >= 400:
                    status = response.status_code
                    await response.aclose()
                    code = (
                        "VIRAL_FETCH_BLOCKED" if status in {401, 403, 429} else "VIRAL_FETCH_FAILED"
                    )
                    raise ViralLinkError(
                        f"目标站点返回 {status}（可能需要登录或拒绝抓取）", code=code
                    )
                content_type = response.headers.get("content-type", "")
                data = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(data) + len(chunk) > MAX_VIRAL_HTML_BYTES:
                        await response.aclose()
                        raise ViralLinkError(f"页面超过 {max_mb}MB 上限", code="VIRAL_FETCH_FAILED")
                    data.extend(chunk)
                await response.aclose()
                lowered = content_type.lower()
                if lowered and "html" not in lowered and "text/" not in lowered:
                    raise ViralLinkError(
                        f"链接不是网页内容（{content_type.split(';')[0]}）",
                        code="VIRAL_FETCH_FAILED",
                    )
                return _decode_html(bytes(data)), current
            raise ViralLinkError("重定向次数过多", code="VIRAL_FETCH_FAILED")
    except httpx.TimeoutException as exc:
        raise ViralLinkError("抓取超时，请检查链接或稍后重试", code="VIRAL_FETCH_FAILED") from exc
    except httpx.HTTPError as exc:
        raise ViralLinkError(f"抓取失败：{exc}", code="VIRAL_FETCH_FAILED") from exc


# ---------------------------------------------------------------------------
# HTML 解析（纯函数）
# ---------------------------------------------------------------------------


def _html_doc(html_text: str) -> Any | None:
    try:
        from lxml import html as lxml_html

        return lxml_html.fromstring(html_text)
    except Exception:  # noqa: BLE001 - 解析失败交给通用路径
        return None


def _meta_content(doc: Any, *keys: str) -> str | None:
    for key in keys:
        try:
            nodes = doc.xpath(
                f'//meta[@property="{key}" or @name="{key}" or @itemprop="{key}"]/@content'
            )
        except Exception:  # noqa: BLE001
            nodes = []
        for node in nodes:
            text = _clean_text(node)
            if text:
                return text
    return None


def _first_text(doc: Any, xpath: str) -> str | None:
    try:
        nodes = doc.xpath(xpath)
    except Exception:  # noqa: BLE001
        return None
    for node in nodes:
        if isinstance(node, str):
            raw = node
        elif hasattr(node, "itertext"):
            raw = "".join(node.itertext())
        else:
            raw = str(node)
        text = _clean_text(raw)
        if text:
            return text
    return None


def _extract_js_object(html_text: str, marker: str) -> dict[str, Any] | None:
    idx = html_text.find(marker)
    if idx < 0:
        return None
    start = html_text.find("{", idx + len(marker))
    if start < 0:
        return None
    chunk = html_text[start : start + 6_000_000]
    for candidate in (chunk, _JS_UNDEFINED_RE.sub(r"\1null", chunk)):
        try:
            obj, _end = json.JSONDecoder().raw_decode(candidate)
        except ValueError:
            continue
        if isinstance(obj, dict):
            return obj
    return None


def _parse_xiaohongshu(html_text: str) -> dict[str, Any] | None:
    state = _extract_js_object(html_text, "window.__INITIAL_STATE__")
    if not isinstance(state, dict):
        return None
    note_section = state.get("note")
    if not isinstance(note_section, dict):
        return None
    detail_map = note_section.get("noteDetailMap")
    note: dict[str, Any] | None = None
    if isinstance(detail_map, dict):
        for entry in detail_map.values():
            if not isinstance(entry, dict):
                continue
            raw_note = entry.get("note")
            candidate: dict[str, Any] = raw_note if isinstance(raw_note, dict) else entry
            if candidate.get("title") or candidate.get("desc"):
                note = candidate
                break
    if note is None:
        return None
    raw_interact = note.get("interactInfo")
    interact: dict[str, Any] = raw_interact if isinstance(raw_interact, dict) else {}
    raw_user = note.get("user")
    user: dict[str, Any] = raw_user if isinstance(raw_user, dict) else {}
    published = note.get("time") or note.get("lastUpdateTime") or note.get("publishTime")
    metrics = _compact_metrics(
        likes=parse_count(interact.get("likedCount") or interact.get("liked")),
        comments=parse_count(interact.get("commentCount") or interact.get("comment")),
        shares=parse_count(interact.get("shareCount") or interact.get("share")),
        saves=parse_count(interact.get("collectedCount") or interact.get("collected")),
    )
    return {
        "title": _clean_text(note.get("title")) or "",
        "body": str(note.get("desc") or "").strip(),
        "author": _clean_text(user.get("nickname") or user.get("nickName") or user.get("name")),
        "metrics": metrics,
        "published_at": _iso_from_epoch(published),
        "adapter": "xiaohongshu",
    }


def _parse_bilibili(html_text: str) -> dict[str, Any] | None:
    state = _extract_js_object(html_text, "window.__INITIAL_STATE__")
    if not isinstance(state, dict):
        return None
    video = state.get("videoData")
    if not isinstance(video, dict):
        return None
    raw_stat = video.get("stat")
    stat: dict[str, Any] = raw_stat if isinstance(raw_stat, dict) else {}
    raw_owner = video.get("owner")
    owner: dict[str, Any] = raw_owner if isinstance(raw_owner, dict) else {}
    metrics = _compact_metrics(
        likes=parse_count(stat.get("like")),
        comments=parse_count(stat.get("reply")),
        shares=parse_count(stat.get("share")),
        saves=parse_count(stat.get("favorite")),
        views=parse_count(stat.get("view")),
    )
    return {
        "title": _clean_text(video.get("title")) or "",
        "body": str(video.get("desc") or "").strip(),
        "author": _clean_text(owner.get("name")),
        "metrics": metrics,
        "published_at": _iso_from_epoch(video.get("pubdate")),
        "adapter": "bilibili",
    }


def _parse_wechat(html_text: str) -> dict[str, Any] | None:
    doc = _html_doc(html_text)
    if doc is None:
        return None
    title = _first_text(doc, '//*[@id="activity-name"]') or _meta_content(doc, "og:title")
    body = ""
    try:
        nodes = doc.xpath('//*[@id="js_content"]')
    except Exception:  # noqa: BLE001
        nodes = []
    if nodes:
        node = nodes[0]
        try:
            import trafilatura
            from lxml import html as lxml_html

            fragment = lxml_html.tostring(node, encoding="unicode")
            body = (
                trafilatura.extract(
                    fragment,
                    include_comments=False,
                    include_tables=True,
                    favor_recall=True,
                )
                or ""
            )
        except Exception:  # noqa: BLE001
            body = ""
        if not body.strip():
            try:
                body = node.text_content()
            except Exception:  # noqa: BLE001
                body = ""
    author = (
        _first_text(doc, '//*[@id="js_name"]')
        or _meta_content(doc, "author")
        or _first_text(doc, '//*[@id="js_author_name"]')
    )
    published: str | None = None
    for pattern in (_WECHAT_CT_RE, _WECHAT_CREATE_RE, _WECHAT_PUB_TIME_RE):
        match = pattern.search(html_text)
        if match is not None:
            published = _iso_from_epoch(match.group(1))
            if published:
                break
    if not published:
        published = _normalize_date_text(_meta_content(doc, "article:published_time"))
    if not title and not body:
        return None
    return {
        "title": title or "",
        "body": _normalize_body(body),
        "author": author,
        "metrics": {},
        "published_at": published,
        "adapter": "wechat",
    }


def _generic_extract(html_text: str, url: str) -> dict[str, Any]:
    title: str | None = None
    author: str | None = None
    published: str | None = None
    body = ""
    try:
        import trafilatura

        metadata = trafilatura.extract_metadata(html_text, default_url=url)
        if metadata is not None:
            title = _clean_text(metadata.title)
            author = _clean_text(metadata.author)
            published = _normalize_date_text(metadata.date)
        body = (
            trafilatura.extract(
                html_text,
                include_comments=False,
                include_tables=True,
                favor_recall=True,
            )
            or ""
        )
    except Exception:  # noqa: BLE001 - 抽取失败走 meta 兜底
        body = ""
    doc = _html_doc(html_text)
    if doc is not None:
        title = (
            title
            or _meta_content(doc, "og:title", "twitter:title")
            or _first_text(doc, "//title")
            or _first_text(doc, "//h1")
        )
        author = author or _meta_content(doc, "author", "article:author", "og:article:author")
        meta_published = _normalize_date_text(
            _meta_content(doc, "article:published_time", "og:published_time", "datePublished")
        )
        if meta_published and (not published or len(meta_published) > len(published)):
            published = meta_published
    return {
        "title": title or "",
        "body": _normalize_body(body),
        "author": author,
        "metrics": {},
        "published_at": published,
        "adapter": "generic",
    }


def parse_viral_html(html_text: str, *, url: str) -> FetchedViralLink:
    """把 HTML 解析成 FetchedViralLink。纯函数、不联网。"""
    platform = detect_platform(url)
    warnings: list[str] = []
    data: dict[str, Any] | None = None

    if platform == "xiaohongshu":
        data = _parse_xiaohongshu(html_text)
    elif platform == "bilibili":
        data = _parse_bilibili(html_text)
    elif platform == "wechat":
        data = _parse_wechat(html_text)

    if data is None:
        if platform in {"xiaohongshu", "bilibili", "wechat"}:
            warnings.append("平台专属解析未命中，已按通用网页抽取")
        data = _generic_extract(html_text, url)
    else:
        # 平台适配给的正文太薄时，用通用抽底再试一次
        if len(str(data.get("body") or "")) < 20:
            generic_body = _generic_extract(html_text, url).get("body") or ""
            if len(generic_body) > len(str(data.get("body") or "")):
                data["body"] = generic_body

    title = _clean_text(data.get("title")) or ""
    body = _normalize_body(str(data.get("body") or ""))
    author = _clean_text(data.get("author"))
    metrics = dict(data.get("metrics") or {})
    published_at = data.get("published_at")

    if published_at:
        age = age_hours_from_published(str(published_at))
        if age is not None:
            metrics["age_hours"] = age

    if not body:
        raise ViralLinkError(
            "没有提取到正文（可能需要登录或由脚本渲染），请手动粘贴正文",
            code="VIRAL_FETCH_EMPTY",
        )
    if not title:
        first_line = body.split("\n", 1)[0].strip()
        title = (first_line[:120] or urlsplit(url).hostname or "未命名爆款").strip()
        warnings.append("未取到标题，已用正文开头代替")

    if not metrics:
        warnings.append("未取到互动指标（点赞/收藏等），爆款分会显示为未评分")
    elif "age_hours" not in metrics:
        warnings.append("未取到发布时间，爆款分只按互动量与作者基线估算")

    has_metrics = any(key in metrics for key in ("likes", "comments", "shares", "saves", "views"))
    if has_metrics and len(body) >= 50:
        confidence = "HIGH"
    elif has_metrics or len(body) >= 50:
        confidence = "MEDIUM"
    else:
        confidence = "LOW"

    return FetchedViralLink(
        platform=platform,
        source_url=url,
        final_url=url,
        title=title[:300],
        body=body[:30000],
        author=author,
        metrics=metrics,
        published_at=str(published_at) if published_at else None,
        confidence=confidence,
        warnings=tuple(warnings),
        adapter=str(data.get("adapter") or "generic"),
    )


async def fetch_viral_link(url: str, *, timeout: float = 12.0) -> FetchedViralLink:
    """抓取并解析一条爆款链接。网络/解析失败统一抛 ViralLinkError。"""
    normalized = normalize_url(url)
    html_text, final_url = await fetch_viral_html(normalized, timeout=timeout)
    result = parse_viral_html(html_text, url=final_url)
    return FetchedViralLink(
        platform=result.platform,
        source_url=normalized,
        final_url=result.final_url,
        title=result.title,
        body=result.body,
        author=result.author,
        metrics=result.metrics,
        published_at=result.published_at,
        confidence=result.confidence,
        warnings=result.warnings,
        adapter=result.adapter,
    )


__all__ = [
    "MAX_VIRAL_HTML_BYTES",
    "FetchedViralLink",
    "ViralLinkError",
    "age_hours_from_published",
    "detect_platform",
    "fetch_viral_html",
    "fetch_viral_link",
    "normalize_url",
    "parse_count",
    "parse_viral_html",
]
