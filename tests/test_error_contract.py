"""数据库 SQLSTATE 错误映射：RLS 拒绝与角色缺权限不能混为一谈。"""

from __future__ import annotations

import json

from sqlalchemy.exc import DBAPIError

from xing.core.errors import _dbapi_handler


class _PgError(Exception):
    def __init__(self, message: str, *, sqlstate: str = "42501") -> None:
        super().__init__(message)
        self.sqlstate = sqlstate


def _db_error(message: str) -> DBAPIError:
    return DBAPIError("select 1", {}, _PgError(message))


async def test_missing_role_grant_is_a_server_configuration_error() -> None:
    response = await _dbapi_handler(
        None,  # type: ignore[arg-type]
        _db_error('permission denied for table "agent_runs"'),
    )

    assert response.status_code == 500
    payload = json.loads(response.body)
    assert payload["code"] == "DATABASE_PERMISSION_DENIED"
    assert "工作区" not in payload["detail"]


async def test_rls_rejection_remains_workspace_forbidden() -> None:
    response = await _dbapi_handler(
        None,  # type: ignore[arg-type]
        _db_error('new row violates row-level security policy for table "agent_runs"'),
    )

    assert response.status_code == 403
    payload = json.loads(response.body)
    assert payload["code"] == "WORKSPACE_FORBIDDEN"
