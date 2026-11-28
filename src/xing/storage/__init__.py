"""对象存储。

对外只暴露三样东西：协议、异常、取实例的入口。实现细节（MinIO、S3、以后
可能的本地磁盘）留在子模块里，调用方 ``from xing.storage import get_storage``
就够了。

单例是模块级的，不是 ``lru_cache``：测试需要能在用例之间换掉它
（``set_storage(fake)``），而 ``lru_cache`` 没有公开的失效入口。
"""

from __future__ import annotations

from xing.storage.base import (
    DEFAULT_CONTENT_TYPE,
    ObjectInfo,
    ObjectNotFound,
    Storage,
    StorageError,
    sha256_hex,
)
from xing.storage.minio import MinioStorage

_storage: Storage | None = None


def get_storage() -> Storage:
    """当前存储实例。首次调用时才构造（构造不连网）。"""
    global _storage
    if _storage is None:
        _storage = MinioStorage()
    return _storage


def set_storage(storage: Storage | None) -> None:
    """替换实例。只给测试用，传 ``None`` 恢复「下次调用重新构造」。

    生产代码没有理由调它——两个实现同时存在会让「这个 key 写在哪」变成
    一个需要读调用栈才能回答的问题。
    """
    global _storage
    _storage = storage


__all__ = [
    "DEFAULT_CONTENT_TYPE",
    "MinioStorage",
    "ObjectInfo",
    "ObjectNotFound",
    "Storage",
    "StorageError",
    "get_storage",
    "set_storage",
    "sha256_hex",
]
