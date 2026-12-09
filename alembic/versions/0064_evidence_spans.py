"""evidence_spans：引用层。

一条 span = 原文中的一个确定区间。写作时进 prompt 的是 quote ± 300 字，
不是一句话 —— 判断「这句话是否被支持」需要它周围的限定条件。
``origin`` 记录定位在全文还是摘要里：摘要级的引用只能算 PARTIAL。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0064_evidence_spans"
down_revision: str | None = "0063_claims"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE evidence_spans (
            id           uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
            event_id     uuid NOT NULL REFERENCES external_events(id) ON DELETE CASCADE,
            start_offset integer NOT NULL,
            end_offset   integer NOT NULL,
            quote        text NOT NULL,
            window_text  text NOT NULL,
            quote_hash   text NOT NULL,
            origin       text NOT NULL,
            verified     boolean NOT NULL DEFAULT false,
            created_at   timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT evidence_spans_origin_check
                CHECK (origin IN ('FULLTEXT','SNIPPET')),
            CONSTRAINT evidence_spans_range_check CHECK (end_offset > start_offset)
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX evidence_spans_event_quote "
        "ON evidence_spans (event_id, quote_hash)"
    )
    op.execute(
        "CREATE INDEX evidence_spans_workspace ON evidence_spans (workspace_id, created_at DESC)"
    )
    # claim_evidence 在 0063 建，那时 evidence_spans 还不存在；外键只能在这里补。
    op.execute(
        "ALTER TABLE claim_evidence ADD CONSTRAINT claim_evidence_span_fkey "
        "FOREIGN KEY (span_id) REFERENCES evidence_spans(id) ON DELETE SET NULL"
    )


    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker') THEN
                EXECUTE 'GRANT SELECT, INSERT, UPDATE ON evidence_spans TO xing_worker';
            END IF;
        END
        $$;
        """
    )
    op.execute("ALTER TABLE evidence_spans ENABLE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY evidence_spans_workspace_policy ON evidence_spans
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
    op.execute(
        "ALTER TABLE claim_evidence DROP CONSTRAINT IF EXISTS claim_evidence_span_fkey"
    )
    op.execute("DROP TABLE IF EXISTS evidence_spans")
