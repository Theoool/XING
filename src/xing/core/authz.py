"""角色 → 权限的映射，以及路由依赖 ``require()``。

## 为什么不用 casbin / oso

四个固定角色、一张静态表，这就是全部需求。策略引擎解决的是「运行时可配置的
复杂规则 + 多资源树」，这里两者都不存在；引入它们只会让「谁能批准内容」这件事
从一次查表变成一次规则求值，慢、难测、且在日志里看不出来。

## 为什么权限是 (资源:动作) 而不是角色判断

路由里写 ``if role == "ADMIN"`` 会把角色语义散落到几十个地方：想调整
「EDITOR 能不能删稿」就得改所有相关路由，还会漏。写 ``require(Perm.CONTENT_DELETE)``
则只改这一张表。

## 这不是安全边界的全部

应用层权限挡的是「同租户内越权」。跨租户永远由 RLS 挡（见 docs/AUTH_DESIGN.md §2.5）。
两层不重叠，也不互相替代。
"""

from __future__ import annotations

from enum import StrEnum


class Perm(StrEnum):
    WORKSPACE_READ = "workspace:read"
    WORKSPACE_UPDATE = "workspace:update"
    WORKSPACE_DELETE = "workspace:delete"

    MEMBER_INVITE = "member:invite"
    MEMBER_UPDATE_ROLE = "member:update_role"
    MEMBER_REMOVE = "member:remove"

    CONTENT_READ = "content:read"
    CONTENT_WRITE = "content:write"
    CONTENT_DELETE = "content:delete"
    CONTENT_APPROVE = "content:approve"
    CONTENT_PUBLISH = "content:publish"

    STRATEGY_READ = "strategy:read"
    STRATEGY_WRITE = "strategy:write"

    PROFILE_READ = "profile:read"
    PROFILE_WRITE = "profile:write"

    TOPIC_READ = "topic:read"
    TOPIC_WRITE = "topic:write"

    EVENT_WRITE = "event:write"

    KNOWLEDGE_READ = "knowledge:read"
    KNOWLEDGE_WRITE = "knowledge:write"

    ANALYTICS_READ = "analytics:read"
    ANALYTICS_COST = "analytics:cost"

    ACTIVITY_READ = "activity:read"
    DIGEST_READ = "digest:read"
    MEMORY_READ = "memory:read"
    MEMORY_WRITE = "memory:write"
    AGENT_USE = "agent:use"


_VIEWER = frozenset(
    {
        Perm.WORKSPACE_READ,
        Perm.CONTENT_READ,
        Perm.STRATEGY_READ,
        Perm.PROFILE_READ,
        Perm.TOPIC_READ,
        Perm.KNOWLEDGE_READ,
        Perm.ANALYTICS_READ,
        Perm.ACTIVITY_READ,
        Perm.DIGEST_READ,
        Perm.MEMORY_READ,
    }
)

_EDITOR = _VIEWER | {
    Perm.CONTENT_WRITE,
    Perm.CONTENT_DELETE,
    Perm.PROFILE_WRITE,
    Perm.TOPIC_WRITE,
    Perm.EVENT_WRITE,
    Perm.KNOWLEDGE_WRITE,
    Perm.MEMORY_WRITE,
    Perm.AGENT_USE,
}

_ADMIN = _EDITOR | {
    Perm.WORKSPACE_UPDATE,
    Perm.MEMBER_INVITE,
    Perm.MEMBER_UPDATE_ROLE,
    Perm.MEMBER_REMOVE,
    Perm.CONTENT_APPROVE,
    Perm.CONTENT_PUBLISH,
    Perm.STRATEGY_WRITE,
    Perm.ANALYTICS_COST,
}

_OWNER = _ADMIN | {Perm.WORKSPACE_DELETE}


ROLE_PERMISSIONS: dict[str, frozenset[Perm]] = {
    "OWNER": frozenset(_OWNER),
    "ADMIN": frozenset(_ADMIN),
    "EDITOR": frozenset(_EDITOR),
    "VIEWER": frozenset(_VIEWER),
}

#: 可被邀请/分配的角色。OWNER 不在其中：所有权转移是单独动作，
#: 不该和「邀请一个人」共用一个下拉框。
ASSIGNABLE_ROLES = ("ADMIN", "EDITOR", "VIEWER")


def permissions_for(role: str | None) -> frozenset[Perm]:
    if not role:
        return frozenset()
    return ROLE_PERMISSIONS.get(role, frozenset())


def has_permission(role: str | None, permission: Perm) -> bool:
    return permission in permissions_for(role)


def permission_names(role: str | None) -> list[str]:
    """给 ``/auth/me`` 用：前端不需要复制一张权限表，也就不会与服务端漂移。"""
    return sorted(str(p) for p in permissions_for(role))
