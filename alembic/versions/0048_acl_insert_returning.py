"""Allow INSERT ... RETURNING on a brand-new content/collection row.

The ACL read helper looks the row up in the table; during the same INSERT it
cannot see the row yet. The creator check is a direct column predicate, so it
also works for RETURNING without widening visibility.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0048_acl_insert_returning"
down_revision: str | None = "0047_analytics_indexes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "ALTER POLICY contents_acl_select ON contents USING ("
        "app.can_read_content(id) OR created_by = app.current_user_id())"
    )
    op.execute(
        "ALTER POLICY content_collections_acl_select ON content_collections USING ("
        "app.can_read_collection(id) OR created_by = app.current_user_id())"
    )


def downgrade() -> None:
    op.execute(
        "ALTER POLICY content_collections_acl_select ON content_collections USING ("
        "app.can_read_collection(id))"
    )
    op.execute(
        "ALTER POLICY contents_acl_select ON contents USING (app.can_read_content(id))"
    )
