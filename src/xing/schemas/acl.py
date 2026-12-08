"""Resource ACL request/response models."""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

ResourceVisibility = Literal["PRIVATE", "WORKSPACE", "SHARED"]
ResourceCapability = Literal["READ", "WRITE", "MANAGE"]
AclSubjectType = Literal["USER", "ROLE"]


class PermissionGrantIn(BaseModel):
    subject_type: AclSubjectType
    user_id: UUID | None = None
    role: Literal["OWNER", "ADMIN", "EDITOR", "VIEWER"] | None = None
    capability: ResourceCapability


class PermissionsUpdate(BaseModel):
    visibility: ResourceVisibility
    grants: list[PermissionGrantIn] = Field(default_factory=list)


class PermissionGrantOut(BaseModel):
    id: UUID
    subject_type: AclSubjectType
    user_id: UUID | None
    role: str | None
    capability: ResourceCapability
    display_name: str | None = None


class PermissionsOut(BaseModel):
    resource_type: Literal["CONTENT", "COLLECTION"]
    resource_id: UUID
    visibility: ResourceVisibility
    effective_capabilities: list[ResourceCapability]
    grants: list[PermissionGrantOut]


__all__ = [
    "AclSubjectType",
    "PermissionGrantIn",
    "PermissionGrantOut",
    "PermissionsOut",
    "PermissionsUpdate",
    "ResourceCapability",
    "ResourceVisibility",
]
