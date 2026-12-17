"""P0 一致性护栏：任务生成的内容版本不可重复。

content_versions 增加 source_task_id 并建立部分唯一索引。任务租约丢失后重跑时，
同一任务无法再插入第二个版本；旧数据从 metadata.task_id 回填，重复历史记录只回填
最早的一条，保留其余审计记录。

worker 的租户降权角色由 ``scripts/worker_role.sql`` 维护；本迁移不创建登录角色。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0093_p0_integrity_guards"
down_revision: str | None = "0092_rename_skills_to_recipes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE content_versions
            ADD COLUMN source_task_id uuid
            CONSTRAINT content_versions_source_task_id_fkey
                REFERENCES tasks (id) ON DELETE SET NULL
        """
    )
    op.execute(
        """
        UPDATE content_versions AS cv
           SET source_task_id = picked.task_id
          FROM (
                SELECT id,
                       (metadata ->> 'task_id')::uuid AS task_id,
                       row_number() OVER (
                           PARTITION BY metadata ->> 'task_id'
                           ORDER BY created_at, id
                       ) AS rn
                  FROM content_versions
                 WHERE metadata ->> 'task_id'
                       ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
               ) AS picked
         WHERE cv.id = picked.id
           AND picked.rn = 1
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX uq_content_versions_source_task
            ON content_versions (source_task_id)
         WHERE source_task_id IS NOT NULL
        """
    )

    # 旧 knowledge_items FOR ALL policy 在 INSERT 的 WITH CHECK 里用 id 回查
    # 同一张表；新行在同一语句里还不可见，结果任何 xing_app 插入都会被 ACL
    # RESTRICTIVE policy 拒绝。拆成按命令的 policy，INSERT 直接按来源资产校验。
    op.execute("DROP POLICY IF EXISTS knowledge_items_acl_access ON knowledge_items")
    op.execute(
        """
        CREATE POLICY knowledge_items_acl_select
            ON knowledge_items AS RESTRICTIVE FOR SELECT
            USING (
                app.can_read_knowledge_item(id)
                OR (source_asset_id IS NOT NULL
                    AND app.can_write_content(source_asset_id))
                OR (source_asset_id IS NULL
                    AND app.can_write(workspace_id))
            )
        """
    )
    op.execute(
        """
        CREATE POLICY knowledge_items_acl_insert
            ON knowledge_items AS RESTRICTIVE FOR INSERT
            WITH CHECK (
                app.current_user_id() IS NULL
                OR (source_asset_id IS NOT NULL
                    AND app.can_write_content(source_asset_id))
                OR (source_asset_id IS NULL
                    AND app.can_write(workspace_id))
            )
        """
    )
    op.execute(
        """
        CREATE POLICY knowledge_items_acl_update
            ON knowledge_items AS RESTRICTIVE FOR UPDATE
            USING (app.can_write_knowledge_item(id))
            WITH CHECK (app.can_write_knowledge_item(id))
        """
    )
    op.execute(
        """
        CREATE POLICY knowledge_items_acl_delete
            ON knowledge_items AS RESTRICTIVE FOR DELETE
            USING (app.can_write_knowledge_item(id))
        """
    )

    # worker handler 会切到 xing_worker_scoped。旧迁移里不少表只有 SELECT policy，
    # 因为历史上 worker 用 BYPASSRLS 蒙混过关；切到受 RLS 约束的角色后，写入
    # recipe_runs/tool_calls 等表必须也有明确的租户范围内写 policy。
    # 条件固定检查 current_user，所以只对 SET LOCAL ROLE 后的 scoped 角色生效。
    op.execute(
        """
        DO $$
        DECLARE
            item record;
        BEGIN
            FOR item IN
                SELECT c.relname
                  FROM pg_class c
                  JOIN pg_namespace n ON n.oid = c.relnamespace
                 WHERE n.nspname = 'public'
                   AND c.relkind = 'r'
                   AND c.relrowsecurity
                   AND EXISTS (
                       SELECT 1
                         FROM information_schema.columns col
                        WHERE col.table_schema = 'public'
                          AND col.table_name = c.relname
                          AND col.column_name = 'workspace_id'
                   )
            LOOP
                EXECUTE format(
                    'DROP POLICY IF EXISTS %I ON public.%I',
                    item.relname || '_worker_scoped_access',
                    item.relname
                );
                EXECUTE format(
                    'CREATE POLICY %I ON public.%I FOR ALL '
                    'USING (current_user = ''xing_worker_scoped'' '
                    'AND workspace_id = app.current_workspace_id()) '
                    'WITH CHECK (current_user = ''xing_worker_scoped'' '
                    'AND workspace_id = app.current_workspace_id())',
                    item.relname || '_worker_scoped_access',
                    item.relname
                );
            END LOOP;
        END
        $$
        """
    )


def downgrade() -> None:
    for policy in (
        "knowledge_items_acl_select",
        "knowledge_items_acl_insert",
        "knowledge_items_acl_update",
        "knowledge_items_acl_delete",
    ):
        op.execute(f"DROP POLICY IF EXISTS {policy} ON knowledge_items")
    op.execute("DROP POLICY IF EXISTS knowledge_items_acl_access ON knowledge_items")
    op.execute(
        """
        CREATE POLICY knowledge_items_acl_access
            ON knowledge_items AS RESTRICTIVE FOR ALL
            USING (app.can_read_knowledge_item(id))
            WITH CHECK (app.can_write_knowledge_item(id))
        """
    )
    op.execute(
        """
        DO $$
        DECLARE
            item record;
        BEGIN
            FOR item IN
                SELECT c.relname
                  FROM pg_class c
                  JOIN pg_namespace n ON n.oid = c.relnamespace
                 WHERE n.nspname = 'public'
                   AND c.relkind = 'r'
                   AND EXISTS (
                       SELECT 1 FROM pg_policies p
                        WHERE p.schemaname = 'public'
                          AND p.tablename = c.relname
                          AND p.policyname = c.relname || '_worker_scoped_access'
                   )
            LOOP
                EXECUTE format(
                    'DROP POLICY IF EXISTS %I ON public.%I',
                    item.relname || '_worker_scoped_access',
                    item.relname
                );
            END LOOP;
        END
        $$
        """
    )
    op.execute("DROP INDEX IF EXISTS uq_content_versions_source_task")
    op.execute(
        "ALTER TABLE content_versions "
        "DROP CONSTRAINT IF EXISTS content_versions_source_task_id_fkey"
    )
    op.execute("ALTER TABLE content_versions DROP COLUMN IF EXISTS source_task_id")
