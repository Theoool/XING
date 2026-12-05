"""Add additive collection membership for assets."""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0040_content_collection_items"
down_revision: str | None = "0039_article_draft"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE content_collection_items (
            id              uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id    uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
            collection_id   uuid NOT NULL REFERENCES content_collections(id) ON DELETE CASCADE,
            content_id      uuid NOT NULL REFERENCES contents(id) ON DELETE CASCADE,
            added_at        timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT content_collection_items_collection_content_key
                UNIQUE (collection_id, content_id)
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_content_collection_items_collection "
        "ON content_collection_items (collection_id, content_id)"
    )
    op.execute(
        "CREATE INDEX idx_content_collection_items_content "
        "ON content_collection_items (content_id)"
    )
    op.execute(
        "COMMENT ON TABLE content_collection_items IS "
        "'Additive collection membership; one asset can join many collections.'"
    )
    op.execute("ALTER TABLE content_collection_items ENABLE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY content_collection_items_workspace_policy
        ON content_collection_items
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
                GRANT SELECT, INSERT, DELETE ON content_collection_items TO xing_app;
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker') THEN
                GRANT SELECT ON content_collection_items TO xing_worker;
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS content_collection_items")
