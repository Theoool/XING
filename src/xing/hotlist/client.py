"""newsnow 客户端。

上游契约（已核对 newsnow 源码）：

    GET /api/s?id=weibo
    200 {"status":"success"|"cache","id":"weibo","updatedTime":1765...,
         "items":[{"id":"...","title":"...","url":"...","pubDate":...,"extra":{...}}]}

单次最多 30 条；``status=cache`` 表示上游返回的是缓存，对消费方没有区别。
这里只读标题、链接、热度与发布时间，**不抓正文** —— 热榜页只需要这些，
抓正文既慢又越过合规边界。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime

import httpx
from pydantic import BaseModel, ConfigDict, Field

_UNIT = {"万": 10_000, "w": 10_000, "W": 10_000, "亿": 100_000_000, "k": 1_000, "K": 1_000}
_NUMBER = re.compile(r"^([0-9]+(?:[.,][0-9]+)?)\s*([万wW亿kK]?)$")

#: newsnow 的公共实例挂在 Cloudflare 后面，默认 httpx UA 会被挡。
_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36 XING-Hotlist/0.1"
)


class NewsnowError(RuntimeError):
    """上游不可用或返回不合约。

    ``transient`` 表示「整个 newsnow 服务不可达/过载」，而不是某个源坏了：
    前者不该累计单源失败次数，否则 newsnow 重启一次会把全部源自动停用。
    """

    def __init__(self, message: str, *, transient: bool = False) -> None:
        super().__init__(message)
        self.transient = transient


class _RawItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str | int
    title: str = ""
    url: str = ""
    mobileUrl: str | None = None
    pubDate: int | float | str | None = None
    extra: dict | None = None


class _RawResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    status: str = "success"
    id: str = ""
    updatedTime: int | float | str | None = None
    items: list[_RawItem] = Field(default_factory=list)


@dataclass(frozen=True, slots=True)
class NewsnowItem:
    key: str
    title: str
    url: str
    heat_text: str | None = None
    published_at: datetime | None = None


def parse_heat(value: object) -> int | None:
    """把 "123.4万" / "1.2亿" / "1,234" 解成整数。解析不了返回 None。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value).strip().replace(",", "")
    match = _NUMBER.match(text)
    if not match:
        return None
    number = float(match.group(1))
    unit = match.group(2)
    return int(number * _UNIT.get(unit, 1))


def parse_published_at(value: object) -> datetime | None:
    """newsnow 的 pubDate 可能是毫秒、秒或 ISO 字符串。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        seconds = float(value)
        if seconds > 10_000_000_000:  # 毫秒
            seconds /= 1000
        try:
            return datetime.fromtimestamp(seconds, tz=UTC)
        except (OverflowError, OSError, ValueError):
            return None
    text = str(value).strip()
    if text.isdigit():
        return parse_published_at(int(text))
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


class NewsnowClient:
    def __init__(self, base: str, *, timeout: float = 10.0) -> None:
        self.base = base.rstrip("/")
        self.timeout = timeout

    async def fetch(self, platform: str) -> list[NewsnowItem]:
        if not self.base:
            raise NewsnowError("未配置 newsnow 地址")
        try:
            async with httpx.AsyncClient(
                timeout=self.timeout,
                headers={"Accept": "application/json", "User-Agent": _USER_AGENT},
            ) as client:
                response = await client.get(f"{self.base}/api/s", params={"id": platform})
                response.raise_for_status()
                payload = _RawResponse.model_validate(response.json())
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code
            raise NewsnowError(
                f"newsnow 返回 {code}", transient=code >= 500 or code == 429
            ) from exc
        except httpx.HTTPError as exc:
            raise NewsnowError(f"newsnow 请求失败：{exc}", transient=True) from exc
        except ValueError as exc:  # JSON / 模型校验失败
            raise NewsnowError(f"newsnow 返回格式不合约：{exc}") from exc

        items: list[NewsnowItem] = []
        seen: set[str] = set()
        for raw in payload.items:
            key = str(raw.id).strip()
            title = raw.title.strip()
            url = (raw.url or raw.mobileUrl or "").strip()
            if not key or not title or not url or key in seen:
                continue
            seen.add(key)
            heat_text = None
            if raw.extra and isinstance(raw.extra.get("info"), str):
                heat_text = raw.extra["info"].strip() or None
            items.append(
                NewsnowItem(
                    key=key,
                    title=title,
                    url=url,
                    heat_text=heat_text,
                    published_at=parse_published_at(raw.pubDate),
                )
            )
        return items
