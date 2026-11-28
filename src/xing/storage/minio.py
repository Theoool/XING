"""MinIO / S3 兼容实现。

三件必须说清楚的事：

**1. 两个客户端，不是一次 host 替换。**
S3 SigV4 的签名把 Host 算进 canonical request。所以「先用内网地址签，再把 URL
里的 host 换成公网域名」必然 403——这不是实现细节，是协议。正确做法是用对外
地址建第二个客户端专门签 URL：容器里 API 用 ``minio:9000`` 读写，浏览器拿到的
是 ``localhost:9000/公网域名``，两边各自签各自的。

**2. 同步客户端必须搬出事件循环。**
``minio-py`` 是同步阻塞的。一次 20MB 的 ``put_object`` 直接 ``await`` 会卡住整个
API 进程的其它请求——包括健康检查，于是编排层会认为这个 Pod 挂了。所有真正
发网络请求的调用都过 ``asyncio.to_thread``。预签名是纯本地计算，不走线程。

**3. 桶名自己建，不等部署脚本。**
``make_bucket`` 是幂等的（已存在时抛 ``BucketAlreadyOwnedByYou``，被吞掉）。
不在启动时建：MinIO 没起来时 API 应该还能提供除上传以外的所有功能，而不是
进程起不来。首次用到存储时才连，一次成功之后置标志位。
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from io import BytesIO

from minio import Minio
from minio.error import S3Error

from xing.core.config import settings
from xing.storage.base import (
    DEFAULT_CONTENT_TYPE,
    ObjectInfo,
    ObjectNotFound,
    StorageError,
)

#: stat 时这些错误码代表「对象/桶不存在」，属于常态而不是故障。
_NOT_FOUND_CODES = frozenset({"NoSuchKey", "NoSuchObject", "NoSuchBucket"})

#: 建桶时这些错误码代表「已经有了」，幂等路径。
_BUCKET_EXISTS_CODES = frozenset({"BucketAlreadyOwnedByYou", "BucketAlreadyExists"})


def _to_info(key: str, stat: object) -> ObjectInfo:
    """``ObjectStat`` -> ``ObjectInfo``。

    用 ``getattr`` 而不是直接取属性：minio-py 在不同版本里把 ``content_type``
    放在 ``stat.content_type`` 与 ``stat.metadata`` 里都出现过，硬编码一个会在
    升级时炸在线上而不是测试里。
    """
    return ObjectInfo(
        key=key,
        size=int(getattr(stat, "size", 0)),
        etag=str(getattr(stat, "etag", "")),
        content_type=getattr(stat, "content_type", None),
        last_modified=getattr(stat, "last_modified", datetime.now(UTC)),
    )


class MinioStorage:
    """``Storage`` 协议的 MinIO 实现。"""

    def __init__(
        self,
        *,
        endpoint: str | None = None,
        public_endpoint: str | None = None,
        access_key: str | None = None,
        secret_key: str | None = None,
        bucket: str | None = None,
        region: str | None = None,
        secure: bool | None = None,
        presign_ttl: int | None = None,
    ) -> None:
        cfg = settings
        self.endpoint = endpoint or cfg.s3_endpoint
        self.bucket = bucket or cfg.s3_bucket
        self.presign_ttl = presign_ttl if presign_ttl is not None else cfg.s3_presign_ttl
        self._secure = cfg.s3_secure if secure is None else secure

        key = access_key or cfg.s3_access_key
        secret = secret_key or cfg.s3_secret_key
        region_name = region or cfg.s3_region or None

        self._client = Minio(
            self.endpoint,
            access_key=key,
            secret_key=secret,
            secure=self._secure,
            region=region_name,
        )

        # 对外客户端只在地址不同时创建。相同时共用一个实例，省一份连接池。
        public = public_endpoint if public_endpoint is not None else cfg.s3_public_endpoint
        public = public or self.endpoint
        self.public_endpoint = public
        if public == self.endpoint:
            self._public = self._client
        else:
            self._public = Minio(
                public,
                access_key=key,
                secret_key=secret,
                secure=self._secure,
                region=region_name,
            )

        self._bucket_ready = False

    # ---------------- 内部 ----------------

    async def _ensure_bucket(self) -> None:
        """确保桶存在。成功一次之后不再发请求。

        不用 ``asyncio.Lock``：锁会把自己绑定到第一个事件循环上，而测试里每个
        用例都新建 loop，复用到第二个用例就会报 "attached to a different loop"。
        两个协程同时建桶是安全的——一个成功，另一个撞 ``BucketAlreadyOwnedByYou``。
        """
        if self._bucket_ready:
            return
        try:
            await asyncio.to_thread(self._client.make_bucket, self.bucket)
        except S3Error as exc:
            if exc.code not in _BUCKET_EXISTS_CODES:
                raise StorageError(f"建桶失败 {self.bucket}: {exc.code} {exc.message}") from exc
        self._bucket_ready = True

    def _ttl(self, ttl: int | None) -> timedelta:
        seconds = self.presign_ttl if ttl is None else ttl
        # S3 预签名上限 7 天。超过会被服务端拒绝，不如在这里就截断，
        # 让「配错了」表现为「拿到 7 天链接」而不是 500。
        return timedelta(seconds=max(1, min(int(seconds), 7 * 24 * 3600)))

    # ---------------- 协议实现 ----------------

    async def put(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str = DEFAULT_CONTENT_TYPE,
    ) -> ObjectInfo:
        await self._ensure_bucket()
        try:
            await asyncio.to_thread(
                self._client.put_object,
                self.bucket,
                key,
                BytesIO(data),
                len(data),
                content_type,
            )
            stat = await asyncio.to_thread(self._client.stat_object, self.bucket, key)
        except S3Error as exc:
            raise StorageError(f"写入失败 {key}: {exc.code} {exc.message}") from exc

        info = _to_info(key, stat)
        # 写入完整性：size 对不上说明这次 PUT 被截断或被同名覆盖。
        # 光看「没抛异常」不够——S3 允许部分写入后仍返回 200 的场景存在
        # （分片上传中断、中间代理截流），而一个缺一半的解密文件会让解析
        # 阶段报一个完全无关的错误。
        if info.size != len(data):
            raise StorageError(f"写入长度不符 {key}: 期望 {len(data)}，实际 {info.size}")
        return info

    async def get(self, key: str) -> bytes:
        try:
            response = await asyncio.to_thread(self._client.get_object, self.bucket, key)
        except S3Error as exc:
            if exc.code in _NOT_FOUND_CODES:
                raise ObjectNotFound(f"对象不存在: {key}") from exc
            raise StorageError(f"读取失败 {key}: {exc.code} {exc.message}") from exc

        try:
            # read() 也是网络调用（urllib3 的 body 是流），必须一起搬出循环。
            return await asyncio.to_thread(response.read)
        except Exception as exc:  # noqa: BLE001 - 底层是 urllib3，错误类型不稳定
            raise StorageError(f"读取正文失败 {key}: {exc}") from exc
        finally:
            # 不 release_conn 会把连接一直占着，池子几十次之后耗尽，
            # 表现为「前 100 次正常、第 101 次永久挂起」。
            response.close()
            response.release_conn()

    async def stat(self, key: str) -> ObjectInfo | None:
        try:
            stat = await asyncio.to_thread(self._client.stat_object, self.bucket, key)
        except S3Error as exc:
            if exc.code in _NOT_FOUND_CODES:
                return None
            raise StorageError(f"查询失败 {key}: {exc.code} {exc.message}") from exc
        return _to_info(key, stat)

    async def delete(self, key: str) -> None:
        try:
            await asyncio.to_thread(self._client.remove_object, self.bucket, key)
        except S3Error as exc:
            # 删不存在的对象是幂等成功：重试删除、并发删除都会走到这里，
            # 抛错只会让调用方多写一个 try。
            if exc.code in _NOT_FOUND_CODES:
                return
            raise StorageError(f"删除失败 {key}: {exc.code} {exc.message}") from exc

    async def presign_put(self, key: str, *, ttl: int | None = None) -> str:
        await self._ensure_bucket()
        return await asyncio.to_thread(
            self._public.presigned_put_object,
            self.bucket,
            key,
            self._ttl(ttl),
        )

    async def presign_get(self, key: str, *, ttl: int | None = None) -> str:
        return await asyncio.to_thread(
            self._public.presigned_get_object,
            self.bucket,
            key,
            self._ttl(ttl),
        )


__all__ = ["MinioStorage"]
