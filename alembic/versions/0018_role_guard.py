"""权限的第二道防线：RLS 也认角色，以及邀请的原子接受。

## 为什么现在还动 RLS

阶段 A 只让应用层 ``require()`` 生效。应用层漏写是**必然会发生的**（新增路由时
最容易忘），而「VIEWER 写穿了数据」是不可逆的事故。让数据库也认角色，等于把
「忘了加 require」的后果从数据事故降级成一次 403。

## 为什么用 RESTRICTIVE 而不是再加一条 permissive policy

PostgreSQL 里同表的 permissive policy 之间是 **OR** 关系：再加一条
``FOR ALL USING (can_write)`` 不会收紧任何东西，反而会把读也放开。
RESTRICTIVE 是 **AND**，与现有的 ``FOR ALL USING (member)`` 叠加才真正收窄。

拆成两条（写 / 删）是因为 policy 的 ``WITH CHECK`` 不作用于 DELETE，而
``FOR ALL`` 的 ``USING`` 又会被 SELECT 用到。拆开之后：

    t_write_guard   FOR ALL      USING (true)                      WITH CHECK (可写)
    t_delete_guard  FOR DELETE   USING (可写)

SELECT 只看第一条的 ``USING (true)``（不收紧），DELETE 看第二条，INSERT/UPDATE
看第一条的 ``WITH CHECK``。

## current_user_id() IS NULL 时放行

``xing_app`` 在管理员连接、迁移、健康检查这些场景没有绑租户上下文。此时
permissive policy 的 ``workspace_id = app.current_workspace_id()`` 本身就匹配不上
（NULL = NULL 是 NULL，不是 true），读和写都进不去 —— 所以这里放行不会开洞。
worker 用 ``xing_worker``（BYPASSRLS），根本不走 policy。
"""
from collections.abc import Sequence

from alembic import op

revision: str = "0018_role_guard"
down_revision: str | None = "0017_auth"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: 与库里 pg_class.relrowsecurity 的实际列表一致。写死而不是运行时查：
#: 迁移必须可重复，且「这次改了哪些表」应当能在文件里一眼读完。
RLS_TABLES = (
    "agent_runs",
    "approvals",
    "content_versions",
    "contents",
    "conversation_messages",
    "conversations",
    "decision_traces",
    "decisions",
    "external_events",
    "feedback",
    "ip_content_pillars",
    "ip_profile_versions",
    "ip_profiles",
    "knowledge_assets",
    "knowledge_chunks",
    "knowledge_items",
    "llm_calls",
    "opinion_stances",
    "performance_snapshots",
    "productions",
    "publications",
    "retrieval_traces",
    "strategies",
    "strategy_versions",
    "tasks",
    # topic_events 没有 workspace_id：它通过 topic_id 关联租户。
    # 要给它加写守卫就得在 policy 里子查询 topics，而 policy 的子查询会以
    # 调用者身份再走一遍 topics 的 RLS —— 一次写入变成两次策略求值，
    # 收益（它只由应用层追加）远小于代价。跳过，由应用层负责。
    "topic_stances",
    "topics",
    "workspace_invites",
)


def upgrade() -> None:
    for table in RLS_TABLES:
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
                OR app.can_write(workspace_id)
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
                OR app.can_write(workspace_id)
            )
            """
        )

    # ==============================================================
    # 邀请接受：必须在「还不是成员」时也能读到邀请
    # ==============================================================
    # 走普通会话按 token 查会撞上 workspace_invites 的 RLS（此时用户还不是成员，
    # is_workspace_member 为 false）。用 SECURITY DEFINER 把「校验 token + 加成员」
    # 收进一个函数：应用层拿不到裸的 BYPASSRLS 连接，判定逻辑也不散在两处。
    op.execute(
        """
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
    )
    op.execute("REVOKE ALL ON FUNCTION app.accept_invite(text, uuid, text) FROM PUBLIC")
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_app') THEN
                EXECUTE 'GRANT EXECUTE ON FUNCTION app.accept_invite(text, uuid, text) TO xing_app';
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    # 两个签名都删：早期版本（不带 email 参数）可能在开发库上残留，
    # 而 DROP FUNCTION 只按精确签名匹配，漏一个就会留下一个「看起来还在、
    # 实际不校验邮箱」的旧函数。
    op.execute("DROP FUNCTION IF EXISTS app.accept_invite(text, uuid, text)")
    op.execute("DROP FUNCTION IF EXISTS app.accept_invite(text, uuid)")
    for table in RLS_TABLES:
        op.execute(f"DROP POLICY IF EXISTS {table}_delete_guard ON {table}")
        op.execute(f"DROP POLICY IF EXISTS {table}_write_guard ON {table}")
