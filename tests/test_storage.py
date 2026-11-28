"""对象存储测试。

跑的是**真实 MinIO**，不是 mock。这一层的价值全在「协议真的按 S3 走」：
预签名的 Host 是否算进签名、20MB 的 PUT 会不会被截断、``release_conn`` 少了
会不会在第 101 次卡死——mock 掉之后这些一条都测不到。

没有 MinIO 时整体 skip 并说明怎么起，不假装通过：

    docker compose up -d minio
"""

from __future__ import annotations

import contextlib
import os
import socket
from collections.abc import AsyncIterator
from urllib.parse import urlparse
from uuid import uuid4

import httpx
import pytest

from xing.core.config import settings
from xing.storage import (
    ObjectNotFound,
    get_storage,
    sha256_hex,
)


def _minio_reachable() -> bool:
    host, _, port = settings.s3_endpoint.partition(":")
    try:
        with socket.create_connection((host, int(port or 9000)), timeout=1.0):
            return True
    except OSError:
        return False


pytestmark = pytest.mark.skipif(
    not _minio_reachable(),
    reason=f"MinIO 不可达（{settings.s3_endpoint}）：docker compose up -d minio",
)


@pytest.fixture
async def prefix() -> AsyncIterator[str]:
    """每个用例一个独立前缀，结束时清掉自己写的东西。"""
    value = f"pytest/{uuid4()}"
    yield value

    storage = get_storage()
    # 清不掉也不该让用例失败——那是清理的事，不是被测行为的事。
    for key in ("blob.bin", "direct.bin", "typed.txt"):
        with contextlib.suppress(Exception):
            await storage.delete(f"{value}/{key}")


async def test_put_get_roundtrip_of_20mb(prefix: str) -> None:
    """验收项：PUT 一个 20MB 文件 → 取回 sha256 一致。

    20MB 不是为了压力测试，是为了跨过 urllib3 的单次读缓冲与 multipart 阈值，
    让「大文件被截断」这类问题在测试里就能出现。
    """
    storage = get_storage()
    data = os.urandom(20 * 1024 * 1024)
    key = f"{prefix}/blob.bin"

    info = await storage.put(key, data, content_type="application/octet-stream")
    assert info.size == len(data)
    assert info.key == key

    back = await storage.get(key)
    assert sha256_hex(back) == sha256_hex(data)


async def test_stat_distinguishes_missing_from_empty(prefix: str) -> None:
    """不存在返回 None，空文件返回 size=0。两者不能混为一谈。"""
    storage = get_storage()
    key = f"{prefix}/typed.txt"

    assert await storage.stat(key) is None

    await storage.put(key, b"", content_type="text/plain")
    info = await storage.stat(key)
    assert info is not None
    assert info.size == 0


async def test_content_type_is_preserved(prefix: str) -> None:
    storage = get_storage()
    key = f"{prefix}/typed.txt"
    await storage.put(key, "中文内容".encode(), content_type="text/plain")

    info = await storage.stat(key)
    assert info is not None
    assert info.content_type == "text/plain"


async def test_delete_is_idempotent_and_get_then_404(prefix: str) -> None:
    storage = get_storage()
    key = f"{prefix}/typed.txt"
    await storage.put(key, b"gone soon")

    await storage.delete(key)
    # 第二次删除必须成功：重试删除、并发删除都会走到这里。
    await storage.delete(key)

    with pytest.raises(ObjectNotFound):
        await storage.get(key)


async def test_presigned_put_url_actually_works(prefix: str) -> None:
    """预签名 URL 真的能被一个「外部客户端」用掉。

    这是最容易假过的一条：URL 生成成功、签名却因为 Host 或时间偏移被拒，
    只有在真发一次 PUT 时才暴露。这里用 httpx 扮演浏览器。
    """
    storage = get_storage()
    key = f"{prefix}/direct.bin"
    payload = b"uploaded directly by the browser"

    url = await storage.presign_put(key, ttl=300)
    # 签名里包含 Host，所以 URL 必须指向对外地址而不是容器内网地址。
    # 本机直跑时 s3_public_endpoint 留空（等于 s3_endpoint），所以两种都接受。
    expected_host = settings.s3_public_endpoint or settings.s3_endpoint
    assert urlparse(url).netloc == expected_host

    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.put(url, content=payload)
    assert response.status_code == 200, response.text

    assert await storage.get(key) == payload


async def test_presigned_get_url_actually_works(prefix: str) -> None:
    storage = get_storage()
    key = f"{prefix}/direct.bin"
    payload = b"read me back"
    await storage.put(key, payload)

    url = await storage.presign_get(key, ttl=300)
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.get(url)
    assert response.status_code == 200
    assert response.content == payload
