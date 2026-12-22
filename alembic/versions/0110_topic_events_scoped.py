"""Grant workspace-scoped worker sessions access to topic_events.

Most business tables already have a permissive *_worker_scoped_access policy.
topic_events is linked to a workspace through topics, so it was missed.  With
WorkerSession now fail-closed and always running as xing_worker_scoped, system
tasks need this policy to read evidence without falling back to BYPASSRLS.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0110_topic_events_scoped"
down_revision: str | None = "0109_worker_scoped_acl_returning"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_POLICY = """
CREATE POLICY topic_events_worker_scoped_access
ON topic_events
AS PERMISSIVE
FOR ALL
USING (
    CURRENT_USER = 'xing_worker_scoped'::name
    AND EXISTS (
        SELECT 1
        FROM topics t
        WHERE t.id = topic_events.topic_id
          AND t.workspace_id = app.current_workspace_id()
    )
)
WITH CHECK (
    CURRENT_USER = 'xing_worker_scoped'::name
    AND EXISTS (
        SELECT 1
        FROM topics t
        WHERE t.id = topic_events.topic_id
          AND t.workspace_id = app.current_workspace_id()
    )
)
"""


def upgrade() -> None:
    op.execute(_POLICY)


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS topic_events_worker_scoped_access ON topic_events")
