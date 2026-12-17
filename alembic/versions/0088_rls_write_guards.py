"""补齐租户表的角色写守卫，并让接受邀请拒绝归档工作区。

背景：0018 只给当时已存在的租户表加了 ``*_write_guard`` / ``*_delete_guard``，
0023 之后新建的大部分表只有 permissive 的 ``*_workspace_policy``。RLS 的
permissive policy 之间是 OR，缺少 RESTRICTIVE 守卫意味着 VIEWER 也能写穿数据；
应用层 ``require()`` 一旦漏写就没有第二道防线。

这里按 0018 的模板把缺守卫的表补齐：

    t_write_guard   FOR ALL     USING (true)                       WITH CHECK (可写)
    t_delete_guard  FOR DELETE  USING (可写)

大多数表用 ``app.can_write(workspace_id)`` 即可，三个特例在常量里写清原因：

- ``model_connections``：USER 分支的 ``workspace_id`` 为 NULL，按
  ``owner_user_id = app.current_user_id()`` 判定；
- ``daily_digests``：每行属于单个用户，0056 的 WITH CHECK 已强制
  ``user_id = app.current_user_id()``；允许用户写自己的摘要，避免 VIEWER
  连自己的摘要重建都做不了；
- ``query_records``：GET /knowledge/search 属于只读入口，但会记一条
  ``actor_id = 当前用户`` 的查询台账；允许写自己的台账，不放开别人的。

``recommendation_events``（0087）建表时漏了 RLS，这里一并开启并加策略/守卫/授权。
只读表（``skills`` / ``tools`` / 版本表 / ``skill_runs`` / ``tool_calls``）只有
FOR SELECT policy，写操作本来就被 RLS 拒绝，不再重复加守卫。

另外更新 ``app.accept_invite``：归档工作区不能再加入，且不消费邀请
（工作区恢复后同一张邀请仍然有效）。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0088_rls_write_guards"
down_revision: str | None = "0087_recommendation_events"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: 需要补标准写/删守卫的表（workspace_id NOT NULL，且有 permissive 的 workspace policy）。
GUARD_TABLES = (
    "activity_events",
    "agent_run_notes",
    "claim_evidence",
    "claims",
    "content_collection_items",
    "creative_ideas",
    "creative_sessions",
    "creative_signals",
    "creator_voice_versions",
    "creator_voices",
    "daily_digests",
    "editorial_runs",
    "evidence_spans",
    "illustration_candidates",
    "illustration_slots",
    "import_job_items",
    "import_jobs",
    "ip_insight_snapshots",
    "knowledge_item_tags",
    "knowledge_templates",
    "knowledge_usage_daily",
    "knowledge_usage_events",
    "lead_verdicts",
    "media_assets",
    "memory_items",
    "model_connections",
    "query_records",
    "recommendation_events",
    "resource_acl",
    "rss_fetch_runs",
    "rss_sources",
    "style_exemplars",
    "style_feedback_events",
    "task_retries",
    "topic_knowledge",
    "workspace_briefs",
    "workspace_model_settings",
)

_MODEL_CONNECTION_CHECK = (
    "(owner_type = 'USER' AND owner_user_id = app.current_user_id())"
    " OR (owner_type = 'WORKSPACE' AND app.can_write(workspace_id))"
)

#: 表名 -> (write_check, delete_check)；delete_check 缺省同 write_check。
GUARD_CHECKS: dict[str, tuple[str, str]] = {
    "model_connections": (_MODEL_CONNECTION_CHECK, _MODEL_CONNECTION_CHECK),
    "daily_digests": (
        "app.can_write(workspace_id) OR user_id = app.current_user_id()",
        "app.can_write(workspace_id)",
    ),
    "query_records": (
        "app.can_write(workspace_id) OR actor_id = app.current_user_id()",
        "app.can_write(workspace_id)",
    ),
}

_ACCEPT_INVITE_UPGRADE = """
CREATE OR REPLACE FUNCTION app.accept_invite(
    p_token_hash text, p_user_id uuid, p_user_email text
)
RETURNS TABLE (workspace_id uuid, role text, outcome text)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE
    inv public.workspace_invites%ROWTYPE;
    existing_role text;
    workspace_status text;
BEGIN
    -- FOR UPDATE：同一张邀请被两个请求同时接受时，只能有一个成功插入成员。
    SELECT * INTO inv
      FROM public.workspace_invites
     WHERE token_hash = p_token_hash
     FOR UPDATE;

    IF NOT FOUND THEN
        RETURN QUERY SELECT NULL::uuid, NULL::text, 'NOT_FOUND'::text;
        RETURN;
    END IF;
    -- 邮箱必须匹配：链接可能被转发，凭 token 就能进工作区等于邀请函乱送。
    -- 校验必须在函数里：调用方此时还不是成员，直接 select 会被 RLS 挡成 0 行，
    -- 结果看起来是「邀请不存在」。
    IF lower(inv.email) <> lower(p_user_email) THEN
        RETURN QUERY SELECT NULL::uuid, NULL::text, 'EMAIL_MISMATCH'::text;
        RETURN;
    END IF;
    IF inv.revoked_at IS NOT NULL THEN
        RETURN QUERY SELECT NULL::uuid, NULL::text, 'REVOKED'::text;
        RETURN;
    END IF;
    IF inv.accepted_at IS NOT NULL THEN
        RETURN QUERY SELECT inv.workspace_id, inv.role, 'ALREADY_ACCEPTED'::text;
        RETURN;
    END IF;
    IF inv.expires_at <= now() THEN
        RETURN QUERY SELECT NULL::uuid, NULL::text, 'EXPIRED'::text;
        RETURN;
    END IF;

    -- 归档工作区不能再加入；不标记 accepted，恢复 ACTIVE 后邀请仍可用。
    SELECT w.status INTO workspace_status
      FROM public.workspaces w
     WHERE w.id = inv.workspace_id;
    IF workspace_status = 'ARCHIVED' THEN
        RETURN QUERY SELECT NULL::uuid, NULL::text, 'WORKSPACE_ARCHIVED'::text;
        RETURN;
    END IF;

    SELECT wm.role INTO existing_role
      FROM public.workspace_members wm
     WHERE wm.workspace_id = inv.workspace_id
       AND wm.user_id = p_user_id;

    UPDATE public.workspace_invites
       SET accepted_at = now(), accepted_by = p_user_id
     WHERE id = inv.id;

    IF existing_role IS NOT NULL THEN
        -- 已经是成员：不降级、不升级，只把邀请标记为已用。
        RETURN QUERY SELECT inv.workspace_id, existing_role, 'ALREADY_MEMBER'::text;
        RETURN;
    END IF;

    INSERT INTO public.workspace_members (workspace_id, user_id, role)
    VALUES (inv.workspace_id, p_user_id, inv.role);

    RETURN QUERY SELECT inv.workspace_id, inv.role, 'JOINED'::text;
END;
$$;
"""

_ACCEPT_INVITE_DOWNGRADE = """
CREATE OR REPLACE FUNCTION app.accept_invite(
    p_token_hash text, p_user_id uuid, p_user_email text
)
RETURNS TABLE (workspace_id uuid, role text, outcome text)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE
    inv public.workspace_invites%ROWTYPE;
    existing_role text;
BEGIN
    SELECT * INTO inv
      FROM public.workspace_invites
     WHERE token_hash = p_token_hash
     FOR UPDATE;

    IF NOT FOUND THEN
        RETURN QUERY SELECT NULL::uuid, NULL::text, 'NOT_FOUND'::text;
        RETURN;
    END IF;
    IF lower(inv.email) <> lower(p_user_email) THEN
        RETURN QUERY SELECT NULL::uuid, NULL::text, 'EMAIL_MISMATCH'::text;
        RETURN;
    END IF;
    IF inv.revoked_at IS NOT NULL THEN
        RETURN QUERY SELECT NULL::uuid, NULL::text, 'REVOKED'::text;
        RETURN;
    END IF;
    IF inv.accepted_at IS NOT NULL THEN
        RETURN QUERY SELECT inv.workspace_id, inv.role, 'ALREADY_ACCEPTED'::text;
        RETURN;
    END IF;
    IF inv.expires_at <= now() THEN
        RETURN QUERY SELECT NULL::uuid, NULL::text, 'EXPIRED'::text;
        RETURN;
    END IF;

    SELECT wm.role INTO existing_role
      FROM public.workspace_members wm
     WHERE wm.workspace_id = inv.workspace_id
       AND wm.user_id = p_user_id;

    UPDATE public.workspace_invites
       SET accepted_at = now(), accepted_by = p_user_id
     WHERE id = inv.id;

    IF existing_role IS NOT NULL THEN
        RETURN QUERY SELECT inv.workspace_id, existing_role, 'ALREADY_MEMBER'::text;
        RETURN;
    END IF;

    INSERT INTO public.workspace_members (workspace_id, user_id, role)
    VALUES (inv.workspace_id, p_user_id, inv.role);

    RETURN QUERY SELECT inv.workspace_id, inv.role, 'JOINED'::text;
END;
$$;
"""


def _create_guards(table: str) -> None:
    write_check, delete_check = GUARD_CHECKS.get(
        table, ("app.can_write(workspace_id)", "app.can_write(workspace_id)")
    )
    op.execute(f"DROP POLICY IF EXISTS {table}_write_guard ON {table}")
    op.execute(
        f"""
        CREATE POLICY {table}_write_guard
        ON {table}
        AS RESTRICTIVE
        FOR ALL
        USING (true)
        WITH CHECK (
            app.current_user_id() IS NULL
            OR {write_check}
        )
        """
    )
    op.execute(f"DROP POLICY IF EXISTS {table}_delete_guard ON {table}")
    op.execute(
        f"""
        CREATE POLICY {table}_delete_guard
        ON {table}
        AS RESTRICTIVE
        FOR DELETE
        USING (
            app.current_user_id() IS NULL
            OR {delete_check}
        )
        """
    )


def _drop_guards(table: str) -> None:
    op.execute(f"DROP POLICY IF EXISTS {table}_delete_guard ON {table}")
    op.execute(f"DROP POLICY IF EXISTS {table}_write_guard ON {table}")


def upgrade() -> None:
    # 0087 的推荐埋点表建表时漏了 RLS；补上 workspace policy 与守卫。
    op.execute("ALTER TABLE recommendation_events ENABLE ROW LEVEL SECURITY")
    op.execute(
        "DROP POLICY IF EXISTS recommendation_events_workspace_policy ON recommendation_events"
    )
    op.execute(
        """
        CREATE POLICY recommendation_events_workspace_policy
        ON recommendation_events
        FOR ALL
        USING (
            workspace_id = app.current_workspace_id()
            AND app.is_workspace_member(workspace_id)
        )
        WITH CHECK (
            workspace_id = app.current_workspace_id()
            AND app.is_workspace_member(workspace_id)
        )
        """
    )
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_app') THEN
                GRANT SELECT, INSERT ON recommendation_events TO xing_app;
                REVOKE UPDATE, DELETE, TRUNCATE ON recommendation_events FROM xing_app;
            END IF;
        END
        $$
        """
    )

    for table in GUARD_TABLES:
        _create_guards(table)

    op.execute(_ACCEPT_INVITE_UPGRADE)
    op.execute("REVOKE ALL ON FUNCTION app.accept_invite(text, uuid, text) FROM PUBLIC")
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_app') THEN
                EXECUTE 'GRANT EXECUTE ON FUNCTION app.accept_invite(text, uuid, text) TO xing_app';
            END IF;
        END
        $$
        """
    )


def downgrade() -> None:
    op.execute(_ACCEPT_INVITE_DOWNGRADE)
    op.execute("REVOKE ALL ON FUNCTION app.accept_invite(text, uuid, text) FROM PUBLIC")
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_app') THEN
                EXECUTE 'GRANT EXECUTE ON FUNCTION app.accept_invite(text, uuid, text) TO xing_app';
            END IF;
        END
        $$
        """
    )

    for table in GUARD_TABLES:
        _drop_guards(table)

    # recommendation_events 由 0087 拥有，这里只撤掉本次加的 RLS/policy。
    op.execute(
        "DROP POLICY IF EXISTS recommendation_events_workspace_policy ON recommendation_events"
    )
    op.execute("ALTER TABLE recommendation_events DISABLE ROW LEVEL SECURITY")
