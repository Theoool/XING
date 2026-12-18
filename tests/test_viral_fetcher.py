"""真实爆款链接抓取（xing.viral.fetcher）：纯解析 + SSRF 安全抓取契约。"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from xing.viral import fetcher
from xing.viral.fetcher import (
    MAX_VIRAL_HTML_BYTES,
    ViralLinkError,
    detect_platform,
    fetch_viral_html,
    normalize_url,
    parse_count,
    parse_viral_html,
)


def _xhs_html(now: datetime, *, with_undefined: bool = False) -> str:
    state = {
        "note": {
            "noteDetailMap": {
                "65f0": {
                    "note": {
                        "title": "为什么你收藏了几百个方法，却一个都没用上？",
                        "desc": (
                            "你收藏了几百个方法，却一个都没用上。不是因为方法不好，"
                            "而是因为收藏本身让你误以为自己在进步。\n\n#成长 #效率"
                        ),
                        "user": {"nickname": "林深"},
                        "interactInfo": {
                            "likedCount": "1.2万",
                            "collectedCount": "3500",
                            "commentCount": "86",
                            "shareCount": "420",
                        },
                        "time": int((now - timedelta(hours=12)).timestamp() * 1000),
                    }
                }
            }
        }
    }
    payload = json.dumps(state, ensure_ascii=False)
    if with_undefined:
        payload = payload.replace('"shareCount": "420"', '"shareCount": undefined')
    return "<html><body><script>window.__INITIAL_STATE__=" + payload + "</script></body></html>"


def _bili_html(now: datetime) -> str:
    state = {
        "videoData": {
            "title": "【硬核】为什么你总是坚持不下来？",
            "desc": "一条讲习惯养成的视频，三分钟讲清楚。",
            "owner": {"name": "阿星"},
            "stat": {
                "view": 520000,
                "like": 32000,
                "reply": 1800,
                "share": 900,
                "favorite": 12000,
            },
            "pubdate": int((now - timedelta(hours=6)).timestamp()),
        }
    }
    return (
        "<html><body><script>window.__INITIAL_STATE__="
        + json.dumps(state, ensure_ascii=False)
        + "</script></body></html>"
    )


WECHAT_HTML = """<html><head>
<meta property="og:title" content="公众号标题">
<meta name="author" content="某公众号">
</head><body>
<h1 id="activity-name">公众号标题</h1>
<a id="js_name">某公众号</a>
<div id="js_content">
<p>第一段：很多人收藏了几百个方法，却一个都没用上。</p>
<p>第二段：问题不在方法，而在收藏让你误以为自己在进步。</p>
<section><p>第三段：真正需要的是开始做一件小事，然后复盘。</p></section>
</div>
<script>var ct = "1766000000";</script>
</body></html>"""

GENERIC_HTML = """<html><head>
<title>通用标题</title>
<meta property="og:title" content="通用标题">
<meta name="author" content="作者甲">
<meta property="article:published_time" content="2026-12-17T10:00:00Z">
</head><body><article>
<h1>通用标题</h1>
<p>这是一篇关于内容创作的长文章。作者认为，好的选题来自真实的问题，而不是凭空想出来的标题。</p>
<p>第二段继续展开：创作者需要建立自己的素材库，把日常观察到的问题记录下来，再从中挑选值得写的内容。</p>
<p>第三段：最后，不要只看阅读量，还要看有多少人愿意把内容转发给身边的朋友。</p>
</article></body></html>"""


def test_platform_detection_and_url_normalization():
    assert detect_platform("https://www.xiaohongshu.com/explore/abc") == "xiaohongshu"
    assert detect_platform("https://xhslink.com/a/bc") == "xiaohongshu"
    assert detect_platform("https://mp.weixin.qq.com/s/abc") == "wechat"
    assert detect_platform("https://www.bilibili.com/video/BV1xx") == "bilibili"
    assert detect_platform("https://b23.tv/abc") == "bilibili"
    assert detect_platform("https://www.zhihu.com/question/1") == "zhihu"
    assert detect_platform("https://www.douyin.com/video/1") == "douyin"
    assert detect_platform("https://blog.example.com/post") == "generic"

    assert normalize_url("example.com/post") == "https://example.com/post"
    assert normalize_url(" https://example.com/a ") == "https://example.com/a"
    with pytest.raises(ViralLinkError) as exc:
        normalize_url("ftp://example.com/a")
    assert exc.value.code == "VIRAL_URL_INVALID"
    with pytest.raises(ViralLinkError) as exc2:
        normalize_url("https://user:pass@example.com/a")
    assert exc2.value.code == "VIRAL_URL_INVALID"


def test_parse_count_handles_chinese_units():
    assert parse_count("1.2万") == 12000
    assert parse_count("10万+") == 100000
    assert parse_count("3.4k") == 3400
    assert parse_count("1,234") == 1234
    assert parse_count(88) == 88
    assert parse_count("nan") is None
    assert parse_count(None) is None
    assert parse_count(True) is None


def test_parse_xiaohongshu_state():
    now = datetime.now(UTC)
    result = parse_viral_html(_xhs_html(now), url="https://www.xiaohongshu.com/explore/65f0")
    assert result.platform == "xiaohongshu"
    assert result.adapter == "xiaohongshu"
    assert result.title == "为什么你收藏了几百个方法，却一个都没用上？"
    assert result.author == "林深"
    assert result.metrics["likes"] == 12000
    assert result.metrics["saves"] == 3500
    assert result.metrics["comments"] == 86
    assert result.metrics["shares"] == 420
    assert 11 <= result.metrics["age_hours"] <= 13
    assert result.confidence == "HIGH"
    assert result.warnings == ()


def test_parse_xiaohongshu_tolerates_js_undefined():
    now = datetime.now(UTC)
    result = parse_viral_html(
        _xhs_html(now, with_undefined=True),
        url="https://www.xiaohongshu.com/explore/65f0",
    )
    assert result.title.startswith("为什么你收藏了")
    assert "shares" not in result.metrics
    assert result.metrics["likes"] == 12000


def test_parse_bilibili_state():
    now = datetime.now(UTC)
    result = parse_viral_html(_bili_html(now), url="https://www.bilibili.com/video/BV1xx411c7mD")
    assert result.platform == "bilibili"
    assert result.adapter == "bilibili"
    assert result.title == "【硬核】为什么你总是坚持不下来？"
    assert result.author == "阿星"
    assert result.metrics["views"] == 520000
    assert result.metrics["likes"] == 32000
    assert result.metrics["comments"] == 1800
    assert result.metrics["shares"] == 900
    assert result.metrics["saves"] == 12000
    assert 5 <= result.metrics["age_hours"] <= 7
    assert result.confidence == "MEDIUM"


def test_parse_wechat_html():
    result = parse_viral_html(WECHAT_HTML, url="https://mp.weixin.qq.com/s/abc")
    assert result.platform == "wechat"
    assert result.adapter == "wechat"
    assert result.title == "公众号标题"
    assert result.author == "某公众号"
    assert "第一段" in result.body and "第三段" in result.body
    assert result.published_at is not None
    assert result.confidence == "MEDIUM"
    assert any("互动指标" in item for item in result.warnings)


def test_parse_generic_html_uses_metadata():
    result = parse_viral_html(GENERIC_HTML, url="https://blog.example.com/post/1")
    assert result.platform == "generic"
    assert result.adapter == "generic"
    assert result.title == "通用标题"
    assert result.author == "作者甲"
    assert result.published_at == "2026-12-17T10:00:00+00:00"
    assert "内容创作" in result.body
    assert "likes" not in result.metrics
    assert result.metrics.get("age_hours", 0) > 0
    assert result.confidence == "MEDIUM"


def test_parse_empty_page_raises_with_actionable_code():
    html = "<html><body><div id='app'></div><script>render()</script></body></html>"
    with pytest.raises(ViralLinkError) as exc:
        parse_viral_html(html, url="https://www.xiaohongshu.com/explore/abc")
    assert exc.value.code == "VIRAL_FETCH_EMPTY"
    assert "手动粘贴" in str(exc.value)


async def test_fetch_viral_html_pins_ip_and_keeps_host(monkeypatch):
    seen: list[httpx.Request] = []
    real_client = httpx.AsyncClient

    async def fake_resolve(host: str) -> str:
        assert host == "example.com"
        return "93.184.216.34"

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            content=b"<html><body>hello</body></html>",
            headers={"content-type": "text/html; charset=utf-8"},
        )

    monkeypatch.setattr(fetcher, "_resolve_public_address", fake_resolve)
    monkeypatch.setattr(fetcher.settings, "rss_allow_private_hosts", False)
    monkeypatch.setattr(
        fetcher.httpx,
        "AsyncClient",
        lambda *args, **kwargs: real_client(
            *args, transport=httpx.MockTransport(handler), **kwargs
        ),
    )

    html, final_url = await fetch_viral_html("https://example.com/note/1")

    assert "hello" in html
    assert final_url == "https://example.com/note/1"
    assert seen[0].url == httpx.URL("https://93.184.216.34/note/1")
    assert seen[0].headers["host"] == "example.com"
    assert seen[0].extensions.get("sni_hostname") == "example.com"


async def test_fetch_viral_html_follows_redirect_and_revalidates(monkeypatch):
    seen: list[httpx.Request] = []
    real_client = httpx.AsyncClient
    ips = {"short.example.com": "93.184.216.34", "final.example.com": "93.184.216.35"}

    async def fake_resolve(host: str) -> str:
        return ips[host]

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.headers["host"] == "short.example.com":
            return httpx.Response(302, headers={"location": "https://final.example.com/post"})
        return httpx.Response(
            200, content=b"<html><body>ok</body></html>", headers={"content-type": "text/html"}
        )

    monkeypatch.setattr(fetcher, "_resolve_public_address", fake_resolve)
    monkeypatch.setattr(fetcher.settings, "rss_allow_private_hosts", False)
    monkeypatch.setattr(
        fetcher.httpx,
        "AsyncClient",
        lambda *args, **kwargs: real_client(
            *args, transport=httpx.MockTransport(handler), **kwargs
        ),
    )

    _html, final_url = await fetch_viral_html("https://short.example.com/a")
    assert final_url == "https://final.example.com/post"
    assert [req.headers["host"] for req in seen] == [
        "short.example.com",
        "final.example.com",
    ]


async def test_fetch_viral_html_rejects_redirect_to_private_host(monkeypatch):
    real_client = httpx.AsyncClient

    async def fake_resolve(host: str) -> str:
        if host == "short.example.com":
            return "93.184.216.34"
        raise ViralLinkError("不允许抓取内网地址", code="VIRAL_URL_UNSAFE")

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "https://internal.example.com/secret"})

    monkeypatch.setattr(fetcher, "_resolve_public_address", fake_resolve)
    monkeypatch.setattr(fetcher.settings, "rss_allow_private_hosts", False)
    monkeypatch.setattr(
        fetcher.httpx,
        "AsyncClient",
        lambda *args, **kwargs: real_client(
            *args, transport=httpx.MockTransport(handler), **kwargs
        ),
    )

    with pytest.raises(ViralLinkError) as exc:
        await fetch_viral_html("https://short.example.com/a")
    assert exc.value.code == "VIRAL_URL_UNSAFE"


async def test_fetch_viral_html_rejects_private_resolution(monkeypatch):
    monkeypatch.setattr(
        fetcher.socket,
        "getaddrinfo",
        lambda *_args, **_kwargs: [
            (
                fetcher.socket.AF_INET,
                fetcher.socket.SOCK_STREAM,
                6,
                "",
                ("127.0.0.1", 0),
            )
        ],
    )
    monkeypatch.setattr(fetcher.settings, "rss_allow_private_hosts", False)
    with pytest.raises(ViralLinkError) as exc:
        await fetch_viral_html("http://rebind.example/post")
    assert exc.value.code == "VIRAL_URL_UNSAFE"


async def test_fetch_viral_html_rejects_oversized_and_non_html(monkeypatch):
    real_client = httpx.AsyncClient

    async def fake_resolve(_host: str) -> str:
        return "93.184.216.34"

    monkeypatch.setattr(fetcher, "_resolve_public_address", fake_resolve)
    monkeypatch.setattr(fetcher.settings, "rss_allow_private_hosts", False)

    def oversized(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=b"x" * (MAX_VIRAL_HTML_BYTES + 1),
            headers={"content-type": "text/html"},
        )

    monkeypatch.setattr(
        fetcher.httpx,
        "AsyncClient",
        lambda *args, **kwargs: real_client(
            *args, transport=httpx.MockTransport(oversized), **kwargs
        ),
    )
    with pytest.raises(ViralLinkError, match="超过"):
        await fetch_viral_html("https://example.com/big")

    def pdf(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"%PDF-1.7", headers={"content-type": "application/pdf"})

    monkeypatch.setattr(
        fetcher.httpx,
        "AsyncClient",
        lambda *args, **kwargs: real_client(*args, transport=httpx.MockTransport(pdf), **kwargs),
    )
    with pytest.raises(ViralLinkError, match="不是网页内容"):
        await fetch_viral_html("https://example.com/file.pdf")
