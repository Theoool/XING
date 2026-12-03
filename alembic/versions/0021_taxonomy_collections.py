"""P1 内容组织：标签体系、资产标签、集合。"""

from collections.abc import Sequence

from alembic import op

revision: str = "0021_taxonomy_collections"
down_revision: str | None = "0020_ask_conversation"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE content_collections (
            id           uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id uuid NOT NULL,
            name         text NOT NULL,
            description  text,
            kind         text NOT NULL DEFAULT 'SERIES',
            status       text NOT NULL DEFAULT 'ACTIVE',
            created_at   timestamptz NOT NULL DEFAULT now(),
            updated_at   timestamptz NOT NULL DEFAULT now(),

            CONSTRAINT content_collections_workspace_id_fkey
                FOREIGN KEY (workspace_id) REFERENCES workspaces (id) ON DELETE CASCADE,
            CONSTRAINT content_collections_workspace_name_key UNIQUE (workspace_id, name),
            CONSTRAINT content_collections_kind_check
                CHECK (kind IN ('SERIES','PROJECT','CLIENT','TOPIC')),
            CONSTRAINT content_collections_status_check
                CHECK (status IN ('ACTIVE','ARCHIVED'))
        )
        """
    )
    op.execute(
        "COMMENT ON TABLE content_collections IS "
        "'Named containers for assets: series, project, client, topic.'"
    )
    op.execute(
        "CREATE INDEX idx_content_collections_workspace "
        "ON content_collections (workspace_id, status)"
    )
    op.execute(
        """
        CREATE TRIGGER trg_content_collections_updated_at
        BEFORE UPDATE ON content_collections
        FOR EACH ROW EXECUTE FUNCTION set_updated_at()
        """
    )

    op.execute(
        """
        CREATE TABLE content_tags (
            id           uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id uuid NOT NULL,
            dimension    text NOT NULL,
            name         text NOT NULL,
            description  text,
            parent_id    uuid,
            status       text NOT NULL DEFAULT 'ACTIVE',
            created_at   timestamptz NOT NULL DEFAULT now(),
            updated_at   timestamptz NOT NULL DEFAULT now(),

            CONSTRAINT content_tags_workspace_id_fkey
                FOREIGN KEY (workspace_id) REFERENCES workspaces (id) ON DELETE CASCADE,
            CONSTRAINT content_tags_parent_id_fkey
                FOREIGN KEY (parent_id) REFERENCES content_tags (id) ON DELETE SET NULL,
            CONSTRAINT content_tags_workspace_dimension_name_key
                UNIQUE (workspace_id, dimension, name),
            CONSTRAINT content_tags_dimension_check
                CHECK (dimension IN ('TOPIC','AUDIENCE','FUNNEL','GENRE','CHANNEL','SENSITIVITY')),
            CONSTRAINT content_tags_status_check
                CHECK (status IN ('ACTIVE','ARCHIVED'))
        )
        """
    )
    op.execute(
        "COMMENT ON TABLE content_tags IS "
        "'Controlled vocabulary. One row per dimension value.'"
    )
    op.execute(
        "CREATE INDEX idx_content_tags_workspace_dimension "
        "ON content_tags (workspace_id, dimension, status)"
    )
    op.execute(
        """
        CREATE TRIGGER trg_content_tags_updated_at
        BEFORE UPDATE ON content_tags
        FOR EACH ROW EXECUTE FUNCTION set_updated_at()
        """
    )

    op.execute(
        """
        CREATE TABLE content_asset_tags (
            id           uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id uuid NOT NULL,
            content_id   uuid NOT NULL,
            tag_id       uuid NOT NULL,
            confidence   numeric(4,3) NOT NULL DEFAULT 1.0,
            source       text NOT NULL DEFAULT 'HUMAN',
            created_at   timestamptz NOT NULL DEFAULT now(),

            CONSTRAINT content_asset_tags_workspace_id_fkey
                FOREIGN KEY (workspace_id) REFERENCES workspaces (id) ON DELETE CASCADE,
            CONSTRAINT content_asset_tags_content_id_fkey
                FOREIGN KEY (content_id) REFERENCES contents (id) ON DELETE CASCADE,
            CONSTRAINT content_asset_tags_tag_id_fkey
                FOREIGN KEY (tag_id) REFERENCES content_tags (id) ON DELETE CASCADE,
            CONSTRAINT content_asset_tags_content_tag_key UNIQUE (content_id, tag_id),
            CONSTRAINT content_asset_tags_source_check CHECK (source IN ('AI','HUMAN')),
            CONSTRAINT content_asset_tags_confidence_check
                CHECK (confidence >= 0 AND confidence <= 1)
        )
        """
    )
    op.execute(
        "COMMENT ON TABLE content_asset_tags IS "
        "'Multi-label relation between assets and controlled tags.'"
    )
    op.execute("CREATE INDEX idx_content_asset_tags_content ON content_asset_tags (content_id)")
    op.execute(
        "CREATE INDEX idx_content_asset_tags_tag ON content_asset_tags (workspace_id, tag_id)"
    )

    op.execute("ALTER TABLE contents ADD COLUMN collection_id uuid")
    op.execute(
        """
        ALTER TABLE contents
            ADD CONSTRAINT contents_collection_id_fkey
            FOREIGN KEY (collection_id) REFERENCES content_collections (id) ON DELETE SET NULL
        """
    )
    op.execute("CREATE INDEX idx_contents_collection ON contents (collection_id)")

    for table in ("content_collections", "content_tags", "content_asset_tags"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"""
            CREATE POLICY {table}_workspace_policy
            ON {table}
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

    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_app') THEN
                GRANT SELECT, INSERT, UPDATE, DELETE ON content_collections TO xing_app;
                GRANT SELECT, INSERT, UPDATE, DELETE ON content_tags TO xing_app;
                GRANT SELECT, INSERT, UPDATE, DELETE ON content_asset_tags TO xing_app;
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker') THEN
                GRANT SELECT ON content_collections TO xing_worker;
                GRANT SELECT ON content_tags TO xing_worker;
                GRANT SELECT, INSERT, DELETE ON content_asset_tags TO xing_worker;
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_contents_collection")
    op.execute("ALTER TABLE contents DROP CONSTRAINT IF EXISTS contents_collection_id_fkey")
    op.execute("ALTER TABLE contents DROP COLUMN IF EXISTS collection_id")

    for table in ("content_asset_tags", "content_tags", "content_collections"):
        op.execute(f"DROP POLICY IF EXISTS {table}_delete_guard ON {table}")
        op.execute(f"DROP POLICY IF EXISTS {table}_write_guard ON {table}")
        op.execute(f"DROP POLICY IF EXISTS {table}_workspace_policy ON {table}")

    op.execute("DROP TRIGGER IF EXISTS trg_content_tags_updated_at ON content_tags")
    op.execute(
        "DROP TRIGGER IF EXISTS trg_content_collections_updated_at ON content_collections"
    )
    op.execute("DROP TABLE IF EXISTS content_asset_tags")
    op.execute("DROP TABLE IF EXISTS content_tags")
    op.execute("DROP TABLE IF EXISTS content_collections")
