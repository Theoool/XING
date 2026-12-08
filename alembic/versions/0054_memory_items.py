"""Bi-temporal memory kernel."""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0054_memory_items"
down_revision: str | None = "0053_daily_digests"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE memory_items (
            id                  uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id        uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
            user_id             uuid REFERENCES users(id) ON DELETE SET NULL,
            scope               text NOT NULL,
            kind                text NOT NULL,
            title               text NOT NULL,
            content             text NOT NULL,
            content_hash        text NOT NULL,
            content_tokens      text,
            tsv                 tsvector GENERATED ALWAYS AS (
                                    to_tsvector('simple', coalesce(content_tokens, content))
                                ) STORED,
            entities            jsonb NOT NULL DEFAULT '[]'::jsonb,
            valid_from          timestamptz NOT NULL DEFAULT now(),
            valid_to            timestamptz,
            superseded_by       uuid REFERENCES memory_items(id) ON DELETE SET NULL,
            confidence          numeric(3,2) NOT NULL DEFAULT 0.70,
            importance          smallint NOT NULL,
            source_event_ids    uuid[] NOT NULL DEFAULT '{}'::uuid[],
            source_entity_refs  jsonb NOT NULL DEFAULT '[]'::jsonb,
            embedding           vector(1024),
            status              text NOT NULL DEFAULT 'CANDIDATE',
            last_used_at        timestamptz,
            use_count           integer NOT NULL DEFAULT 0,
            created_at          timestamptz NOT NULL DEFAULT now(),
            updated_at          timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT memory_items_scope_check CHECK (scope IN ('USER','WORKSPACE')),
            CONSTRAINT memory_items_kind_check
                CHECK (kind IN ('FACT','PREFERENCE','DECISION','GOAL','ENTITY','RELATION')),
            CONSTRAINT memory_items_status_check
                CHECK (status IN ('CANDIDATE','ACTIVE','ARCHIVED','DELETED')),
            CONSTRAINT memory_items_importance_check CHECK (importance BETWEEN 1 AND 5),
            CONSTRAINT memory_items_confidence_check CHECK (confidence >= 0 AND confidence <= 1)
        )
        """
    )
    op.execute(
        "CREATE INDEX memory_items_hash "
        "ON memory_items (workspace_id, scope, user_id, content_hash)"
    )
    op.execute(
        "CREATE INDEX memory_items_scope "
        "ON memory_items (workspace_id, scope, user_id, status, importance DESC)"
    )
    op.execute("CREATE INDEX memory_items_tsv ON memory_items USING gin (tsv)")
    op.execute(
        "CREATE INDEX memory_items_vec ON memory_items "
        "USING hnsw (embedding vector_cosine_ops) "
        "WITH (m = 16, ef_construction = 64) "
        "WHERE status = 'ACTIVE' AND embedding IS NOT NULL"
    )
    op.execute(
        "COMMENT ON TABLE memory_items IS "
        "'Bi-temporal memory facts with provenance and validity windows.'"
    )
    op.execute("ALTER TABLE memory_items ENABLE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY memory_items_scope_policy
        ON memory_items
        FOR ALL
        USING (
            workspace_id = app.current_workspace_id()
            AND app.is_workspace_member(workspace_id)
            AND (
                scope = 'WORKSPACE'
                OR user_id = app.current_user_id()
            )
        )
        WITH CHECK (
            workspace_id = app.current_workspace_id()
            AND app.is_workspace_member(workspace_id)
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS memory_items")
