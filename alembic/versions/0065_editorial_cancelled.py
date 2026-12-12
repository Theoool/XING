"""editorial_runs：允许用户中断作品。

作品被中断后保留已生成内容，选题仍为 SELECTED，可以重新开一条作品。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0065_editorial_cancelled"
down_revision: str | None = "0064_evidence_spans"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE editorial_runs DROP CONSTRAINT editorial_runs_status_check"
    )
    op.execute(
        "ALTER TABLE editorial_runs ADD CONSTRAINT editorial_runs_status_check "
        "CHECK (status IN ('RUNNING','WAITING_HUMAN','PASSED','FAILED','CANCELLED'))"
    )


def downgrade() -> None:
    op.execute(
        "UPDATE editorial_runs SET status = 'FAILED' WHERE status = 'CANCELLED'"
    )
    op.execute(
        "ALTER TABLE editorial_runs DROP CONSTRAINT editorial_runs_status_check"
    )
    op.execute(
        "ALTER TABLE editorial_runs ADD CONSTRAINT editorial_runs_status_check "
        "CHECK (status IN ('RUNNING','WAITING_HUMAN','PASSED','FAILED'))"
    )
