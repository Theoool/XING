"""lead_verdicts：增加 kind / status。

kind 区分 scene / phrase；status 记录线索生命周期。
不再新建 event_clues，避免同一事件有两套结论。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0069_lead_verdict_kind_status"
down_revision: str | None = "0068_lead_briefs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE lead_verdicts ADD COLUMN kind text")
    op.execute(
        "ALTER TABLE lead_verdicts ADD COLUMN status text NOT NULL DEFAULT 'NEW'"
    )
    op.execute(
        "ALTER TABLE lead_verdicts ADD CONSTRAINT lead_verdicts_status_check "
        "CHECK (status IN ('NEW','SAVED','RESEARCHING','TOPIC','IGNORED'))"
    )
    op.execute(
        "ALTER TABLE lead_verdicts ADD CONSTRAINT lead_verdicts_kind_check "
        "CHECK (kind IS NULL OR kind IN ('scene','phrase'))"
    )
    op.execute(
        "CREATE INDEX lead_verdicts_status ON lead_verdicts "
        "(workspace_id, brief_version, status)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS lead_verdicts_status")
    op.execute("ALTER TABLE lead_verdicts DROP CONSTRAINT IF EXISTS lead_verdicts_kind_check")
    op.execute("ALTER TABLE lead_verdicts DROP CONSTRAINT IF EXISTS lead_verdicts_status_check")
    op.execute("ALTER TABLE lead_verdicts DROP COLUMN IF EXISTS status")
    op.execute("ALTER TABLE lead_verdicts DROP COLUMN IF EXISTS kind")
