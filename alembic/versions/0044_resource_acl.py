"""Content/collection ACL with private/shared/workspace visibility."""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0044_resource_acl"
down_revision: str | None = "0043_profile_evidence"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Collections become first-class resources: they need an owner and a
    # visibility mode before per-resource grants can mean anything.
    op.execute(
        "ALTER TABLE content_collections "
        "ADD COLUMN visibility text NOT NULL DEFAULT 'WORKSPACE', "
        "ADD COLUMN created_by uuid"
    )
    op.execute(
        "UPDATE content_collections cc SET created_by = w.created_by "
        "FROM workspaces w WHERE cc.workspace_id = w.id"
    )
    op.execute("ALTER TABLE content_collections ALTER COLUMN created_by SET NOT NULL")
    op.execute(
        "ALTER TABLE content_collections "
        "ADD CONSTRAINT content_collections_created_by_fkey "
        "FOREIGN KEY (created_by) REFERENCES users(id) ON DELETE RESTRICT, "
        "ADD CONSTRAINT content_collections_visibility_check "
        "CHECK (visibility IN ('PRIVATE','WORKSPACE','SHARED'))"
    )

    op.execute(
        """
        CREATE TABLE resource_acl (
            id              uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id    uuid NOT NULL
                            REFERENCES workspaces(id) ON DELETE CASCADE,
            resource_type   text NOT NULL,
            resource_id     uuid NOT NULL,
            subject_type    text NOT NULL,
            subject_user_id uuid REFERENCES users(id) ON DELETE CASCADE,
            subject_role    text,
            capability      text NOT NULL,
            created_by      uuid NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
            created_at      timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT resource_acl_resource_check
                CHECK (resource_type IN ('CONTENT','COLLECTION')),
            CONSTRAINT resource_acl_subject_check
                CHECK (
                    (subject_type = 'USER'
                     AND subject_user_id IS NOT NULL
                     AND subject_role IS NULL)
                    OR
                    (subject_type = 'ROLE'
                     AND subject_user_id IS NULL
                     AND subject_role IN ('OWNER','ADMIN','EDITOR','VIEWER'))
                ),
            CONSTRAINT resource_acl_capability_check
                CHECK (capability IN ('READ','WRITE','MANAGE'))
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX resource_acl_unique "
        "ON resource_acl ("
        "resource_type, resource_id, subject_type, "
        "COALESCE(subject_user_id, '00000000-0000-0000-0000-000000000000'::uuid), "
        "COALESCE(subject_role, ''), capability)"
    )
    op.execute(
        "CREATE INDEX idx_resource_acl_workspace "
        "ON resource_acl (workspace_id, resource_type, resource_id)"
    )
    op.execute(
        "CREATE INDEX idx_resource_acl_user "
        "ON resource_acl (workspace_id, subject_user_id) "
        "WHERE subject_user_id IS NOT NULL"
    )
    op.execute("ALTER TABLE resource_acl ENABLE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY resource_acl_workspace_policy
        ON resource_acl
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

    # ---- Permission helpers -------------------------------------------------
    op.execute(
        """
        CREATE OR REPLACE FUNCTION app.current_workspace_role(target_workspace_id uuid)
        RETURNS text
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, public, pg_temp
        AS $$
            SELECT wm.role
              FROM public.workspace_members wm
             WHERE wm.workspace_id = target_workspace_id
               AND wm.user_id = app.current_user_id()
        $$
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION app.has_resource_acl(
            target_workspace_id uuid,
            target_resource_type text,
            target_resource_id uuid,
            target_capability text
        )
        RETURNS boolean
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, public, pg_temp
        AS $$
            SELECT EXISTS (
                SELECT 1
                  FROM public.resource_acl acl
                 WHERE acl.workspace_id = target_workspace_id
                   AND acl.resource_type = target_resource_type
                   AND acl.resource_id = target_resource_id
                   AND acl.capability = target_capability
                   AND (
                        (acl.subject_type = 'USER'
                         AND acl.subject_user_id = app.current_user_id())
                        OR
                        (acl.subject_type = 'ROLE'
                         AND acl.subject_role = app.current_workspace_role(target_workspace_id))
                   )
            )
        $$
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION app.can_read_content(target_content_id uuid)
        RETURNS boolean
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, public, pg_temp
        AS $$
            SELECT COALESCE((
                SELECT CASE
                    WHEN app.current_user_id() IS NULL THEN true
                    WHEN NOT app.is_workspace_member(c.workspace_id) THEN false
                    WHEN app.current_workspace_role(c.workspace_id) IN ('OWNER','ADMIN') THEN true
                    WHEN c.created_by = app.current_user_id() THEN true
                    WHEN c.visibility = 'WORKSPACE' THEN true
                    WHEN c.visibility = 'PRIVATE' THEN false
                    WHEN c.visibility = 'SHARED' THEN
                        app.has_resource_acl(c.workspace_id, 'CONTENT', c.id, 'READ')
                        OR app.has_resource_acl(c.workspace_id, 'CONTENT', c.id, 'WRITE')
                        OR app.has_resource_acl(
                               c.workspace_id, 'CONTENT', c.id, 'MANAGE'
                           )
                        OR EXISTS (
                            SELECT 1
                              FROM public.content_collection_items i
                              JOIN public.content_collections col ON col.id = i.collection_id
                             WHERE i.workspace_id = c.workspace_id
                               AND i.content_id = c.id
                               AND col.visibility = 'SHARED'
                               AND (
                                   app.has_resource_acl(
                                       col.workspace_id, 'COLLECTION', col.id, 'READ'
                                   )
                                   OR app.has_resource_acl(
                                       col.workspace_id, 'COLLECTION', col.id, 'WRITE'
                                   )
                                   OR app.has_resource_acl(
                                       col.workspace_id, 'COLLECTION', col.id, 'MANAGE'
                                   )
                               )
                        )
                    ELSE false
                END
                  FROM public.contents c
                 WHERE c.id = target_content_id
            ), false)
        $$
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION app.can_write_content(target_content_id uuid)
        RETURNS boolean
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, public, pg_temp
        AS $$
            SELECT COALESCE((
                SELECT CASE
                    WHEN app.current_user_id() IS NULL THEN true
                    WHEN NOT app.is_workspace_member(c.workspace_id) THEN false
                    WHEN app.current_workspace_role(c.workspace_id) IN ('OWNER','ADMIN') THEN true
                    WHEN c.created_by = app.current_user_id() THEN true
                    WHEN c.visibility = 'WORKSPACE' THEN app.can_write(c.workspace_id)
                    WHEN c.visibility = 'PRIVATE' THEN false
                    WHEN c.visibility = 'SHARED' THEN
                        app.has_resource_acl(c.workspace_id, 'CONTENT', c.id, 'WRITE')
                        OR app.has_resource_acl(
                               c.workspace_id, 'CONTENT', c.id, 'MANAGE'
                           )
                        OR EXISTS (
                            SELECT 1
                              FROM public.content_collection_items i
                              JOIN public.content_collections col ON col.id = i.collection_id
                             WHERE i.workspace_id = c.workspace_id
                               AND i.content_id = c.id
                               AND col.visibility = 'SHARED'
                               AND (
                                   app.has_resource_acl(
                                       col.workspace_id, 'COLLECTION', col.id, 'WRITE'
                                   )
                                   OR app.has_resource_acl(
                                       col.workspace_id, 'COLLECTION', col.id, 'MANAGE'
                                   )
                               )
                        )
                    ELSE false
                END
                  FROM public.contents c
                 WHERE c.id = target_content_id
            ), false)
        $$
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION app.can_manage_content(target_content_id uuid)
        RETURNS boolean
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, public, pg_temp
        AS $$
            SELECT COALESCE((
                SELECT CASE
                    WHEN app.current_user_id() IS NULL THEN true
                    WHEN NOT app.is_workspace_member(c.workspace_id) THEN false
                    WHEN app.current_workspace_role(c.workspace_id) IN ('OWNER','ADMIN') THEN true
                    WHEN c.created_by = app.current_user_id() THEN true
                    WHEN c.visibility = 'SHARED'
                         AND app.has_resource_acl(
                               c.workspace_id, 'CONTENT', c.id, 'MANAGE'
                           ) THEN true
                    ELSE false
                END
                  FROM public.contents c
                 WHERE c.id = target_content_id
            ), false)
        $$
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION app.can_read_collection(target_collection_id uuid)
        RETURNS boolean
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, public, pg_temp
        AS $$
            SELECT COALESCE((
                SELECT CASE
                    WHEN app.current_user_id() IS NULL THEN true
                    WHEN NOT app.is_workspace_member(col.workspace_id) THEN false
                    WHEN app.current_workspace_role(col.workspace_id) IN ('OWNER','ADMIN') THEN true
                    WHEN col.created_by = app.current_user_id() THEN true
                    WHEN col.visibility = 'WORKSPACE' THEN true
                    WHEN col.visibility = 'SHARED' THEN
                        app.has_resource_acl(
                                       col.workspace_id, 'COLLECTION', col.id, 'READ'
                                   )
                        OR app.has_resource_acl(
                                       col.workspace_id, 'COLLECTION', col.id, 'WRITE'
                                   )
                        OR app.has_resource_acl(
                                       col.workspace_id, 'COLLECTION', col.id, 'MANAGE'
                                   )
                    ELSE false
                END
                  FROM public.content_collections col
                 WHERE col.id = target_collection_id
            ), false)
        $$
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION app.can_manage_collection(target_collection_id uuid)
        RETURNS boolean
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, public, pg_temp
        AS $$
            SELECT COALESCE((
                SELECT CASE
                    WHEN app.current_user_id() IS NULL THEN true
                    WHEN NOT app.is_workspace_member(col.workspace_id) THEN false
                    WHEN app.current_workspace_role(col.workspace_id) IN ('OWNER','ADMIN') THEN true
                    WHEN col.created_by = app.current_user_id() THEN true
                    WHEN col.visibility = 'SHARED'
                         AND app.has_resource_acl(
                                       col.workspace_id, 'COLLECTION', col.id, 'MANAGE'
                                   ) THEN true
                    ELSE false
                END
                  FROM public.content_collections col
                 WHERE col.id = target_collection_id
            ), false)
        $$
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION app.can_read_knowledge_item(target_item_id uuid)
        RETURNS boolean
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, public, pg_temp
        AS $$
            SELECT COALESCE((
                SELECT CASE
                    WHEN app.current_user_id() IS NULL THEN true
                    WHEN NOT app.is_workspace_member(i.workspace_id) THEN false
                    WHEN i.source_asset_id IS NULL THEN true
                    ELSE app.can_read_content(i.source_asset_id)
                END
                  FROM public.knowledge_items i
                 WHERE i.id = target_item_id
            ), false)
        $$
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION app.can_write_knowledge_item(target_item_id uuid)
        RETURNS boolean
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, public, pg_temp
        AS $$
            SELECT COALESCE((
                SELECT CASE
                    WHEN app.current_user_id() IS NULL THEN true
                    WHEN NOT app.is_workspace_member(i.workspace_id) THEN false
                    WHEN i.source_asset_id IS NULL THEN app.can_write(i.workspace_id)
                    ELSE app.can_write_content(i.source_asset_id)
                END
                  FROM public.knowledge_items i
                 WHERE i.id = target_item_id
            ), false)
        $$
        """
    )

    # ---- Restrictive policies ----------------------------------------------
    op.execute(
        "CREATE POLICY contents_acl_select ON contents AS RESTRICTIVE "
        "FOR SELECT USING (app.can_read_content(id))"
    )
    op.execute(
        "CREATE POLICY contents_acl_insert ON contents AS RESTRICTIVE "
        "FOR INSERT WITH CHECK (app.current_user_id() IS NULL "
        "OR created_by = app.current_user_id())"
    )
    op.execute(
        "CREATE POLICY contents_acl_update ON contents AS RESTRICTIVE "
        "FOR UPDATE USING (app.can_write_content(id)) "
        "WITH CHECK (app.can_write_content(id))"
    )
    op.execute(
        "CREATE POLICY contents_acl_delete ON contents AS RESTRICTIVE "
        "FOR DELETE USING (app.can_manage_content(id))"
    )

    for table, content_column in (
        ("content_versions", "content_id"),
        ("content_chunks", "content_id"),
        ("asset_events", "content_id"),
        ("approvals", "content_id"),
    ):
        op.execute(
            f"CREATE POLICY {table}_acl_access ON {table} AS RESTRICTIVE "
            f"FOR ALL USING (app.can_read_content({content_column})) "
            f"WITH CHECK (app.can_write_content({content_column}))"
        )

    op.execute(
        "CREATE POLICY knowledge_items_acl_access ON knowledge_items AS RESTRICTIVE "
        "FOR ALL USING (app.can_read_knowledge_item(id)) "
        "WITH CHECK (app.can_write_knowledge_item(id))"
    )
    op.execute(
        "CREATE POLICY knowledge_chunks_acl_access ON knowledge_chunks AS RESTRICTIVE "
        "FOR ALL USING (app.can_read_knowledge_item(item_id)) "
        "WITH CHECK (app.can_write_knowledge_item(item_id))"
    )

    op.execute(
        "CREATE POLICY content_collections_acl_select ON content_collections AS RESTRICTIVE "
        "FOR SELECT USING (app.can_read_collection(id))"
    )
    op.execute(
        "CREATE POLICY content_collections_acl_insert ON content_collections AS RESTRICTIVE "
        "FOR INSERT WITH CHECK (app.current_user_id() IS NULL "
        "OR (created_by = app.current_user_id() AND app.can_write(workspace_id)))"
    )
    op.execute(
        "CREATE POLICY content_collections_acl_update ON content_collections AS RESTRICTIVE "
        "FOR UPDATE USING (app.can_manage_collection(id)) "
        "WITH CHECK (app.can_manage_collection(id))"
    )
    op.execute(
        "CREATE POLICY content_collections_acl_delete ON content_collections AS RESTRICTIVE "
        "FOR DELETE USING (app.can_manage_collection(id))"
    )
    op.execute(
        "CREATE POLICY content_collection_items_acl_select ON content_collection_items "
        "AS RESTRICTIVE FOR SELECT USING ("
        "app.can_read_collection(collection_id) AND app.can_read_content(content_id))"
    )
    op.execute(
        "CREATE POLICY content_collection_items_acl_write ON content_collection_items "
        "AS RESTRICTIVE FOR ALL USING ("
        "app.can_manage_collection(collection_id) OR app.can_write_content(content_id)) "
        "WITH CHECK ("
        "app.can_manage_collection(collection_id) OR app.can_write_content(content_id))"
    )

    # ACL rows must disappear when their polymorphic resource is deleted.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION app.cleanup_resource_acl()
        RETURNS trigger
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = pg_catalog, public, pg_temp
        AS $$
        BEGIN
            DELETE FROM public.resource_acl
             WHERE resource_type = TG_ARGV[0]
               AND resource_id = OLD.id;
            RETURN OLD;
        END;
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER trg_contents_cleanup_acl AFTER DELETE ON contents "
        "FOR EACH ROW EXECUTE FUNCTION app.cleanup_resource_acl('CONTENT')"
    )
    op.execute(
        "CREATE TRIGGER trg_content_collections_cleanup_acl AFTER DELETE ON content_collections "
        "FOR EACH ROW EXECUTE FUNCTION app.cleanup_resource_acl('COLLECTION')"
    )

    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_app') THEN
                GRANT SELECT, INSERT, UPDATE, DELETE ON resource_acl TO xing_app;
                GRANT EXECUTE ON FUNCTION app.current_workspace_role(uuid) TO xing_app;
                GRANT EXECUTE ON FUNCTION app.has_resource_acl(uuid,text,uuid,text) TO xing_app;
                GRANT EXECUTE ON FUNCTION app.can_read_content(uuid) TO xing_app;
                GRANT EXECUTE ON FUNCTION app.can_write_content(uuid) TO xing_app;
                GRANT EXECUTE ON FUNCTION app.can_manage_content(uuid) TO xing_app;
                GRANT EXECUTE ON FUNCTION app.can_read_collection(uuid) TO xing_app;
                GRANT EXECUTE ON FUNCTION app.can_manage_collection(uuid) TO xing_app;
                GRANT EXECUTE ON FUNCTION app.can_read_knowledge_item(uuid) TO xing_app;
                GRANT EXECUTE ON FUNCTION app.can_write_knowledge_item(uuid) TO xing_app;
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker') THEN
                GRANT SELECT ON resource_acl TO xing_worker;
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_content_collections_cleanup_acl ON content_collections")
    op.execute("DROP TRIGGER IF EXISTS trg_contents_cleanup_acl ON contents")
    op.execute("DROP FUNCTION IF EXISTS app.cleanup_resource_acl()")
    for table in (
        "content_collection_items",
        "content_collections",
        "knowledge_chunks",
        "knowledge_items",
        "approvals",
        "asset_events",
        "content_chunks",
        "content_versions",
        "contents",
    ):
        op.execute(f"DROP POLICY IF EXISTS {table}_acl_select ON {table}")
        op.execute(f"DROP POLICY IF EXISTS {table}_acl_insert ON {table}")
        op.execute(f"DROP POLICY IF EXISTS {table}_acl_update ON {table}")
        op.execute(f"DROP POLICY IF EXISTS {table}_acl_delete ON {table}")
        op.execute(f"DROP POLICY IF EXISTS {table}_acl_access ON {table}")
        op.execute(f"DROP POLICY IF EXISTS {table}_acl_write ON {table}")
    op.execute("DROP FUNCTION IF EXISTS app.can_write_knowledge_item(uuid)")
    op.execute("DROP FUNCTION IF EXISTS app.can_read_knowledge_item(uuid)")
    op.execute("DROP FUNCTION IF EXISTS app.can_manage_collection(uuid)")
    op.execute("DROP FUNCTION IF EXISTS app.can_read_collection(uuid)")
    op.execute("DROP FUNCTION IF EXISTS app.can_manage_content(uuid)")
    op.execute("DROP FUNCTION IF EXISTS app.can_write_content(uuid)")
    op.execute("DROP FUNCTION IF EXISTS app.can_read_content(uuid)")
    op.execute("DROP FUNCTION IF EXISTS app.has_resource_acl(uuid,text,uuid,text)")
    op.execute("DROP FUNCTION IF EXISTS app.current_workspace_role(uuid)")
    op.execute("DROP TABLE IF EXISTS resource_acl")
    op.execute(
        "ALTER TABLE content_collections "
        "DROP CONSTRAINT IF EXISTS content_collections_visibility_check, "
        "DROP CONSTRAINT IF EXISTS content_collections_created_by_fkey, "
        "DROP COLUMN IF EXISTS created_by, DROP COLUMN IF EXISTS visibility"
    )
