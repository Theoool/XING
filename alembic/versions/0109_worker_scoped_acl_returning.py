"""Let workspace-scoped system tasks INSERT ... RETURNING through ACL policies.

Business worker sessions now always run as ``xing_worker_scoped`` even when the
task has no human actor (``app.user_id`` is empty -> ``current_user_id()`` is
NULL).  The ACL helper functions already treat NULL as a system executor, but
self-referential SELECT policies looked the row up again during INSERT
RETURNING, so a brand-new row was invisible and the policy failed.

These policies only widen the NULL-user branch that the helper functions
already define; human users keep the exact previous checks.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0109_worker_scoped_acl_returning"
down_revision: str | None = "0108_agent_checkpointer"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "ALTER POLICY contents_acl_select ON contents USING ("
        "app.can_read_content(id) OR created_by = app.current_user_id() "
        "OR app.current_user_id() IS NULL)"
    )
    op.execute(
        "ALTER POLICY content_collections_acl_select ON content_collections USING ("
        "app.can_read_collection(id) OR created_by = app.current_user_id() "
        "OR app.current_user_id() IS NULL)"
    )
    op.execute(
        "ALTER POLICY knowledge_items_acl_select ON knowledge_items USING ("
        "app.can_read_knowledge_item(id) "
        "OR (source_asset_id IS NOT NULL AND app.can_write_content(source_asset_id)) "
        "OR (source_asset_id IS NULL AND app.can_write(workspace_id)) "
        "OR app.current_user_id() IS NULL)"
    )


def downgrade() -> None:
    op.execute(
        "ALTER POLICY knowledge_items_acl_select ON knowledge_items USING ("
        "app.can_read_knowledge_item(id) "
        "OR (source_asset_id IS NOT NULL AND app.can_write_content(source_asset_id)) "
        "OR (source_asset_id IS NULL AND app.can_write(workspace_id)))"
    )
    op.execute(
        "ALTER POLICY content_collections_acl_select ON content_collections USING ("
        "app.can_read_collection(id) OR created_by = app.current_user_id())"
    )
    op.execute(
        "ALTER POLICY contents_acl_select ON contents USING ("
        "app.can_read_content(id) OR created_by = app.current_user_id())"
    )
