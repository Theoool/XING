"""模型 API Key 的对称加密。

数据库里只保存 ``nonce || ciphertext || tag`` 的 base64，不保存明文。
主密钥来自 ``MODEL_CREDENTIAL_KEY``（32 字节，base64）。开发环境没配时
用一个固定派生 key 兜底，生产环境必须显式配置，否则启动/加密直接失败。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from xing.core.config import settings

_DEV_KEY_SEED = b"xing-dev-model-credential-key-v1"
_APP_SECRET_DOMAIN = b"xing-model-credential-from-app-secret-v1"


def _master_key() -> bytes:
    raw = settings.model_credential_key.strip()
    if raw:
        try:
            key = base64.b64decode(raw, validate=True)
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError("MODEL_CREDENTIAL_KEY 必须是 base64 编码的 32 字节密钥") from exc
        if len(key) != 32:
            raise RuntimeError("MODEL_CREDENTIAL_KEY 解码后必须是 32 字节")
        return key
    app_secret = settings.app_secret_key.get_secret_value().strip()
    if app_secret and app_secret != "dev-only-change-me":
        # 未单独配置 MODEL_CREDENTIAL_KEY 时，用应用主密钥做域分离派生。
        # 生产配置校验已保证 APP_SECRET_KEY 不是开发默认值且足够长。
        return hashlib.sha256(_APP_SECRET_DOMAIN + b"\x00" + app_secret.encode()).digest()
    if settings.is_dev:
        return hashlib.sha256(_DEV_KEY_SEED).digest()
    raise RuntimeError("生产环境必须配置 APP_SECRET_KEY 或 MODEL_CREDENTIAL_KEY")


def encrypt_secret(value: str, *, aad: str) -> str:
    """返回可直接存进 text 列的 base64 密文。"""
    nonce = os.urandom(12)
    ciphertext = AESGCM(_master_key()).encrypt(nonce, value.encode("utf-8"), aad.encode("utf-8"))
    return base64.urlsafe_b64encode(nonce + ciphertext).decode("ascii")


def decrypt_secret(value: str, *, aad: str) -> str:
    try:
        blob = base64.urlsafe_b64decode(value.encode("ascii"))
        nonce, ciphertext = blob[:12], blob[12:]
        return AESGCM(_master_key()).decrypt(nonce, ciphertext, aad.encode("utf-8")).decode("utf-8")
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError("模型 API Key 解密失败，可能主密钥已轮换或密文损坏") from exc


def secret_last4(value: str) -> str:
    if len(value) <= 4:
        return "****"
    return value[-4:]


def secret_fingerprint(value: str) -> str:
    """带主密钥的 HMAC，用于去重/审计，不可反推 API Key。"""
    return hmac.new(_master_key(), value.encode("utf-8"), hashlib.sha256).hexdigest()


__all__ = ["decrypt_secret", "encrypt_secret", "secret_fingerprint", "secret_last4"]
