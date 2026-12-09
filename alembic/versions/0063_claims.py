"""claims：断言层。

一条 claim = 一句可被反驳的话 + 它凭什么成立。没有这一层，「论点↔证据」
只能靠读全文对账；有了它，brief 的每一节可以绑定 claim，正文的每一句
可以回溯到 claim，而 claim 再回溯到带偏移的引用。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0063_claims"
down_revision: str | None = "0062_event_full_text"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE claims (
            id          uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
            topic_id    uuid REFERENCES topics(id) ON DELETE CASCADE,
            editorial_run_id uuid REFERENCES editorial_runs(id) ON DELETE SET NULL,
            text        text NOT NULL,
            text_hash   text NOT NULL,
            kind        text NOT NULL,
            support     text NOT NULL,
            created_at  timestamptz NOT NULL DEFAULT now(),
            superseded_by uuid REFERENCES claims(id) ON DELETE SET NULL,
            CONSTRAINT claims_kind_check CHECK (kind IN ('FACT','INFERENCE','OPINION')),
            CONSTRAINT claims_support_check CHECK (support IN ('FULL','PARTIAL','NONE'))
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX claims_topic_text ON claims (topic_id, text_hash) "
        "WHERE topic_id IS NOT NULL"
    )
    op.execute("CREATE INDEX claims_workspace ON claims (workspace_id, created_at DESC)")

    op.execute(
        """
        CREATE TABLE claim_evidence (
            workspace_id uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
            claim_id     uuid NOT NULL REFERENCES claims(id) ON DELETE CASCADE,
            event_id     uuid NOT NULL REFERENCES external_events(id) ON DELETE CASCADE,
            span_id      uuid,
            relation     text NOT NULL,
            PRIMARY KEY (claim_id, event_id, relation),
            CONSTRAINT claim_evidence_relation_check
                CHECK (relation IN ('SUPPORTS','CONTRADICTS','CONTEXT'))
        )
        """
    )
    op.execute(
        "CREATE INDEX claim_evidence_event ON claim_evidence (workspace_id, event_id)"
    )


    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker') THEN
                EXECUTE 'GRANT SELECT, INSERT, UPDATE ON claims TO xing_worker';
            END IF;
        END
        $$;
        """
    )

    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker') THEN
                EXECUTE 'GRANT SELECT, INSERT, DELETE ON claim_evidence TO xing_worker';
            END IF;
        END
        $$;
        """
    )
    op.execute("ALTER TABLE claims ENABLE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY claims_workspace_policy ON claims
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
    op.execute("ALTER TABLE claim_evidence ENABLE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY claim_evidence_workspace_policy ON claim_evidence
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


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS claim_evidence")
    op.execute("DROP TABLE IF EXISTS claims")
