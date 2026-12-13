"""lead_verdicts：支持一个事件多条线索。"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0070_lead_verdict_clue_index"
down_revision: str | None = "0069_lead_verdict_kind_status"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE lead_verdicts ADD COLUMN clue_index smallint NOT NULL DEFAULT 0"
    )
    op.execute(
        "ALTER TABLE lead_verdicts DROP CONSTRAINT lead_verdicts_workspace_event_brief_key"
    )
    op.execute(
        "ALTER TABLE lead_verdicts ADD CONSTRAINT lead_verdicts_clue_index_check "
        "CHECK (clue_index >= 0 AND clue_index <= 2)"
    )
    op.execute(
        "ALTER TABLE lead_verdicts ADD CONSTRAINT lead_verdicts_workspace_event_brief_clue_key "
        "UNIQUE (workspace_id, event_id, brief_version, clue_index)"
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE lead_verdicts DROP CONSTRAINT lead_verdicts_workspace_event_brief_clue_key"
    )
    op.execute(
        "ALTER TABLE lead_verdicts DROP CONSTRAINT lead_verdicts_clue_index_check"
    )
    op.execute("ALTER TABLE lead_verdicts DROP COLUMN IF EXISTS clue_index")
    op.execute(
        "ALTER TABLE lead_verdicts ADD CONSTRAINT lead_verdicts_workspace_event_brief_key "
        "UNIQUE (workspace_id, event_id, brief_version)"
    )
