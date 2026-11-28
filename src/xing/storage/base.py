"""对象存储的抽象。

只有协议，没有实现细节 —— 上层（service / handler）不应该知道 S3、MinIO
还是本地磁盘。这层刻意做得很薄：

- **字节进、字节出**。不提供流式接口。理由：真正需要流式的场景是「大文件上传」，
  而那条路走的是预签名直传，字节根本不经过我们；走 ``put`` 的都是已经完整
  落在内存里的东西（解析结果、导出物），再包一层生成器只会让错误处理变复杂。
- **async**。底层客户端（``minio-py``）是同步的，实现里用 ``asyncio.to_thread``
  兜住。签名是 async 的，换 ``aioboto3`` 时调用方一行不用改。
- **找不到就返回 None 或抛 ObjectNotFound**，不返回空字节。空文件和不存在是
  两件事：前者 sha256 有效、后者说明上传没完成。

``presign_put`` 不接收 ``content_type`` 是刻意的：S3 的预签名把 Content-Type
写进签名后，浏览器只要自动补一个 ``application/octet-stream`` 就会 403。
类型校验放到 ``commit`` 阶段用魔数嗅探，那里得到的答案比声明更可信。
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol, runtime_checkable

#: 内容类型缺失时的兜底。S3 的 Content-Type 只是元数据，不影响字节。
DEFAULT_CONTENT_TYPE = "application/octet-stream"


class StorageError(RuntimeError):
    """存储层异常基类。网络、鉴权、桶不存在都归到这里。

    单独一个基类是为了让 handler 能区分「存储挂了」和「业务逻辑错了」：
    前者该重试，后者重试只是烧额度。
    """


class ObjectNotFound(StorageError):
    """对象不存在。

    它不是 ``StorageError`` 之外的错误：调用方通常两种情况都要处理，
    继承下来可以只 ``except StorageError`` 一把捞住，也可以单独分辨。
    """


@dataclass(frozen=True, slots=True)
class ObjectInfo:
    """对象元数据。``etag`` 对单次 PUT 是 MD5，分片上传时带 ``-N`` 后缀，

    所以**不要拿它当内容指纹**——校验完整性用 ``sha256_hex``，两者算法不同，
    ETag 在多段上传时也不是整文件的摘要。
    """

    key: str
    size: int
    etag: str
    content_type: str | None
    last_modified: datetime


def sha256_hex(data: bytes) -> str:
    """内容指纹。用于 ``knowledge_assets.sha256`` 的去重与上传后校验。"""
    return hashlib.sha256(data).hexdigest()


@runtime_checkable
class Storage(Protocol):
    """对象存储协议。"""

    async def put(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str = DEFAULT_CONTENT_TYPE,
    ) -> ObjectInfo:
        """整对象写入。同 key 覆盖写。"""
        ...

    async def get(self, key: str) -> bytes:
        """读全量。不存在抛 :class:`ObjectNotFound`。"""
        ...

    async def stat(self, key: str) -> ObjectInfo | None:
        """存在则返回元数据，不存在返回 None（不抛异常 —— 这是一个常态查询）。"""
        ...

    async def delete(self, key: str) -> None:
        """删除。对象本来就不存在时视为成功（幂等）。"""
        ...

    async def presign_put(self, key: str, *, ttl: int | None = None) -> str:
        """生成前端直传用的 PUT URL。``ttl`` 为空则用配置默认值。"""
        ...

    async def presign_get(self, key: str, *, ttl: int | None = None) -> str:
        """生成临时下载 URL。"""
        ...


__all__ = [
    "DEFAULT_CONTENT_TYPE",
    "ObjectInfo",
    "ObjectNotFound",
    "Storage",
    "StorageError",
    "sha256_hex",
]
