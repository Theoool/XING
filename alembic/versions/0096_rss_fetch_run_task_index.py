"""rss_fetch_runs.task_id 索引：避免删除历史任务时 SET NULL 全表扫描。"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0096_rss_fetch_run_task_index"
down_revision: str | None = "0095_rss_task_retention_index"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE INDEX idx_rss_fetch_runs_task
            ON rss_fetch_runs (task_id)
         WHERE task_id IS NOT NULL
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_rss_fetch_runs_task")
