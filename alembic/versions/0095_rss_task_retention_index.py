"""RSS 终态任务清理索引。

高频 RSS 调度会持续产生 collect_rss 任务；任务行只保留短期排障窗口，
长期审计由 rss_fetch_runs 承担。增加部分索引让小时级清理不退化成全表扫描。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0095_rss_task_retention_index"
down_revision: str | None = "0094_worker_scoped_grants"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker') THEN
                GRANT DELETE ON TABLE tasks TO xing_worker;
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker_scoped') THEN
                REVOKE DELETE ON TABLE tasks FROM xing_worker_scoped;
            END IF;
        END
        $$
        """
    )
    op.execute(
        """
        CREATE INDEX idx_tasks_rss_terminal_completed
            ON tasks (status, completed_at)
         WHERE task_type = 'collect_rss'
           AND status IN ('SUCCEEDED', 'FAILED', 'CANCELLED')
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_tasks_rss_terminal_completed")
