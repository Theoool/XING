"""Allow AGENT as a query_records origin."""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0057_query_record_agent_origin"
down_revision: str | None = "0056_memory_rls_hardening"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE query_records DROP CONSTRAINT query_records_origin_type_check")
    op.execute(
        """
        ALTER TABLE query_records
        ADD CONSTRAINT query_records_origin_type_check
        CHECK (origin_type IN ('ASK','SEARCH','DRAFT','CREATIVE','AGENT'))
        """
    )


def downgrade() -> None:
    op.execute("DELETE FROM query_records WHERE origin_type = 'AGENT'")
    op.execute("ALTER TABLE query_records DROP CONSTRAINT query_records_origin_type_check")
    op.execute(
        """
        ALTER TABLE query_records
        ADD CONSTRAINT query_records_origin_type_check
        CHECK (origin_type IN ('ASK','SEARCH','DRAFT','CREATIVE'))
        """
    )
