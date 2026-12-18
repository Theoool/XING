"""本地 Browser Worker 设备配对、令牌认证与平台账号绑定。"""

from __future__ import annotations

import base64
import os
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.errors import ApiError
from xing.core.security import generate_token, hash_token
from xing.db.session import SessionLocal
from xing.models.browser import (
    BrowserDevice,
    BrowserDeviceStatus,
    PlatformAccount,
    PlatformAccountStatus,
)
from xing.schemas.browser_publishing import (
    BrowserAgentHeartbeatIn,
    BrowserAgentPairIn,
    BrowserAgentPairOut,
    PairingCodeCreateIn,
    PairingCodeOut,
    PlatformAccountCreateIn,
)

PAIRING_TTL = timedelta(minutes=10)
_DEVICE_AUTH_CONFIG = text("select set_config('app.browser_device_token_hash', :hash, true)")
_PAIRING_CONFIG = text("select set_config('app.browser_pairing_code_hash', :hash, true)")


@dataclass(frozen=True, slots=True)
class BrowserDeviceContext:
    device_id: UUID
    workspace_id: UUID
    name: str


def normalize_pairing_code(code: str) -> str:
    compact = "".join(ch for ch in code.upper() if ch.isalnum())
    if len(compact) != 12:
        raise ApiError(401, "PAIRING_CODE_INVALID", "配对码无效或已过期")
    return compact


def generate_pairing_code() -> str:
    compact = base64.b32encode(os.urandom(8)).decode("ascii").rstrip("=")[:12]
    return f"{compact[:4]}-{compact[4:8]}-{compact[8:12]}"


async def create_pairing_code(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    payload: PairingCodeCreateIn,
) -> PairingCodeOut:
    raw = generate_pairing_code()
    expires_at = datetime.now(UTC) + PAIRING_TTL
    name = (payload.device_name_hint or "待配对设备").strip() or "待配对设备"
    code_hash = hash_token(normalize_pairing_code(raw))
    device = None
    if payload.installation_id:
        device = await session.scalar(
            select(BrowserDevice).where(
                BrowserDevice.workspace_id == workspace_id,
                BrowserDevice.installation_id == payload.installation_id,
            )
        )
    if device is not None:
        # 同一台电脑重复配对：复用原设备行和已绑定账号，旧 token 立即失效。
        device.name = name
        device.status = BrowserDeviceStatus.PENDING
        device.token_hash = None
        device.token_prefix = None
        device.pairing_code_hash = code_hash
        device.pairing_expires_at = expires_at
        device.paired_at = None
        device.revoked_at = None
    else:
        device = BrowserDevice(
            workspace_id=workspace_id,
            name=name,
            installation_id=payload.installation_id,
            status=BrowserDeviceStatus.PENDING,
            pairing_code_hash=code_hash,
            pairing_expires_at=expires_at,
            created_by=user_id,
        )
        session.add(device)
    await session.commit()
    await session.refresh(device)
    return PairingCodeOut(device_id=device.id, code=raw, expires_at=expires_at)


async def list_browser_devices(session: AsyncSession, workspace_id: UUID) -> list[BrowserDevice]:
    return list(
        (
            await session.execute(
                select(BrowserDevice)
                .where(BrowserDevice.workspace_id == workspace_id)
                .order_by(BrowserDevice.created_at.desc(), BrowserDevice.id.desc())
            )
        ).scalars()
    )


async def revoke_browser_device(
    session: AsyncSession, *, workspace_id: UUID, device_id: UUID
) -> BrowserDevice:
    device = await session.scalar(
        select(BrowserDevice).where(
            BrowserDevice.workspace_id == workspace_id, BrowserDevice.id == device_id
        )
    )
    if device is None:
        raise ApiError(404, "BROWSER_DEVICE_NOT_FOUND", "浏览器设备不存在")
    if device.status == BrowserDeviceStatus.ACTIVE:
        device.status = BrowserDeviceStatus.REVOKED
        device.revoked_at = datetime.now(UTC)
        accounts = list(
            (
                await session.execute(
                    select(PlatformAccount).where(PlatformAccount.device_id == device.id)
                )
            ).scalars()
        )
        for account in accounts:
            account.status = PlatformAccountStatus.DISABLED
    await session.commit()
    await session.refresh(device)
    return device


async def exchange_pairing_code(payload: BrowserAgentPairIn) -> BrowserAgentPairOut:
    normalized = normalize_pairing_code(payload.code)
    code_hash = hash_token(normalized)
    token = generate_token()
    token_hash = hash_token(token)
    token_prefix = token[:10]

    async with SessionLocal() as session:
        try:
            await session.execute(_PAIRING_CONFIG, {"hash": code_hash})
            await session.execute(_DEVICE_AUTH_CONFIG, {"hash": token_hash})
            device = await session.scalar(
                select(BrowserDevice)
                .where(BrowserDevice.pairing_code_hash == code_hash)
                .with_for_update()
            )
            now = datetime.now(UTC)
            if (
                device is None
                or device.status != BrowserDeviceStatus.PENDING
                or device.pairing_expires_at is None
                or device.pairing_expires_at <= now
            ):
                raise ApiError(401, "PAIRING_CODE_INVALID", "配对码无效或已过期")

            if payload.installation_id:
                if device.installation_id and device.installation_id != payload.installation_id:
                    raise ApiError(409, "PAIRING_DEVICE_MISMATCH", "配对码不属于当前本机安装")
                device.installation_id = payload.installation_id
            device.name = payload.device_name.strip() or device.name
            device.status = BrowserDeviceStatus.ACTIVE
            device.token_hash = token_hash
            device.token_prefix = token_prefix
            device.agent_version = payload.agent_version
            device.os = payload.os
            device.capabilities = payload.capabilities
            device.paired_at = now
            device.last_seen_at = now
            device.pairing_code_hash = None
            device.pairing_expires_at = None
            await session.commit()
            return BrowserAgentPairOut(
                device_id=device.id,
                workspace_id=device.workspace_id,
                token=token,
                token_prefix=token_prefix,
            )
        except Exception:
            await session.rollback()
            raise


async def authenticate_device_token(token: str) -> BrowserDeviceContext:
    if not token:
        raise ApiError(401, "BROWSER_AGENT_UNAUTHENTICATED", "缺少设备令牌")
    token_hash = hash_token(token)
    async with SessionLocal() as session:
        await session.execute(_DEVICE_AUTH_CONFIG, {"hash": token_hash})
        device = await session.scalar(
            select(BrowserDevice).where(
                BrowserDevice.token_hash == token_hash,
                BrowserDevice.status == BrowserDeviceStatus.ACTIVE,
            )
        )
        if device is None:
            raise ApiError(401, "BROWSER_AGENT_UNAUTHENTICATED", "设备令牌无效或已被撤销")
        return BrowserDeviceContext(
            device_id=device.id,
            workspace_id=device.workspace_id,
            name=device.name,
        )


async def heartbeat_device(
    session: AsyncSession, device: BrowserDeviceContext, payload: BrowserAgentHeartbeatIn
) -> datetime:
    row = await session.get(BrowserDevice, device.device_id)
    if row is None:
        raise ApiError(404, "BROWSER_DEVICE_NOT_FOUND", "浏览器设备不存在")
    now = datetime.now(UTC)
    row.last_seen_at = now
    if payload.agent_version:
        row.agent_version = payload.agent_version
    if payload.os:
        row.os = payload.os
    if payload.capabilities:
        row.capabilities = payload.capabilities
    await session.commit()
    return now


async def create_platform_account(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    payload: PlatformAccountCreateIn,
) -> PlatformAccount:
    device = await session.scalar(
        select(BrowserDevice).where(
            BrowserDevice.workspace_id == workspace_id,
            BrowserDevice.id == payload.device_id,
            BrowserDevice.status == BrowserDeviceStatus.ACTIVE,
        )
    )
    if device is None:
        raise ApiError(422, "BROWSER_DEVICE_NOT_ACTIVE", "请先完成设备配对")
    normalized_profile_key = payload.profile_key.strip()
    existing = await session.scalar(
        select(PlatformAccount).where(
            PlatformAccount.device_id == payload.device_id,
            PlatformAccount.platform == payload.platform,
            PlatformAccount.profile_key == normalized_profile_key,
        )
    )
    if existing is not None:
        raise ApiError(
            409,
            "PLATFORM_ACCOUNT_ALREADY_BOUND",
            f"这个 Profile 已经绑定为「{existing.display_name}」，无需重复绑定",
        )
    account = PlatformAccount(
        workspace_id=workspace_id,
        device_id=payload.device_id,
        platform=payload.platform,
        profile_key=normalized_profile_key,
        display_name=payload.display_name.strip(),
        status=PlatformAccountStatus.UNKNOWN,
    )
    session.add(account)
    await session.commit()
    await session.refresh(account)
    return account


async def list_platform_accounts(
    session: AsyncSession, workspace_id: UUID
) -> list[PlatformAccount]:
    return list(
        (
            await session.execute(
                select(PlatformAccount)
                .where(PlatformAccount.workspace_id == workspace_id)
                .order_by(PlatformAccount.created_at.desc(), PlatformAccount.id.desc())
            )
        ).scalars()
    )


__all__ = [
    "BrowserDeviceContext",
    "authenticate_device_token",
    "create_pairing_code",
    "create_platform_account",
    "exchange_pairing_code",
    "generate_pairing_code",
    "heartbeat_device",
    "list_browser_devices",
    "list_platform_accounts",
    "normalize_pairing_code",
    "revoke_browser_device",
]
