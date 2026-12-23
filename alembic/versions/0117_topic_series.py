"""系列 + 排期：``topic_series`` 表、``topic_cards.series_id / scheduled_for``。

- ``topic_series``：长期系列/栏目（一句话定位 + 内容支柱 + 每周节奏 + 状态）；
- ``topic_cards.series_id``：卡挂进系列（ON DELETE SET NULL，删系列不删卡）；
- ``topic_cards.scheduled_for``：排期日历上的那一天（date，NULL = 未排期）。

反馈回流**不建表**：读时从 ``performance_snapshots`` 经
publication → production → content → topic → topic_card 聚合（``xing.topics.feedback``）。

RLS 四条通道照 0111 的约定（workspace_policy / worker_scoped_access /
write_guard / delete_guard）。纯加法迁移，滚动升级安全。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0117_topic_series"
down_revision: str | None = "0116_ip_narrative"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "topic_series"


def _enable_workspace_rls(table: str) -> None:
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(
        f"""
        CREATE POLICY {table}_workspace_policy
            ON {table}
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
    op.execute(
        f"""
        CREATE POLICY {table}_worker_scoped_access
            ON {table}
            FOR ALL
            USING (
                current_user = 'xing_worker_scoped'
                AND workspace_id = app.current_workspace_id()
            )
            WITH CHECK (
                current_user = 'xing_worker_scoped'
                AND workspace_id = app.current_workspace_id()
            )
        """
    )
    op.execute(
        f"""
        CREATE POLICY {table}_write_guard
            ON {table}
            AS RESTRICTIVE
            FOR ALL
            USING (true)
            WITH CHECK (
                app.current_user_id() IS NULL
                OR app.can_write(workspace_id)
            )
        """
    )
    op.execute(
        f"""
        CREATE POLICY {table}_delete_guard
            ON {table}
            AS RESTRICTIVE
            FOR DELETE
            USING (
                app.current_user_id() IS NULL
                OR app.can_write(workspace_id)
            )
        """
    )


def _grant(table: str) -> None:
    op.execute(
        f"""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_app') THEN
                GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO xing_app;
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker') THEN
                GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO xing_worker;
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker_scoped') THEN
                GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO xing_worker_scoped;
            END IF;
        END
        $$
        """
    )


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS topic_series (
            id               uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id     uuid NOT NULL
                CONSTRAINT topic_series_workspace_id_fkey
                    REFERENCES workspaces (id) ON DELETE CASCADE,
            name             text NOT NULL,
            description      text,
            pillar_id        text,
            status           text NOT NULL DEFAULT 'ACTIVE',
            cadence_per_week integer NOT NULL DEFAULT 0,
            created_by       uuid
                CONSTRAINT topic_series_created_by_fkey
                    REFERENCES users (id) ON DELETE SET NULL,
            created_at       timestamptz NOT NULL DEFAULT now(),
            updated_at       timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT topic_series_status_check
                CHECK (status IN ('ACTIVE','PAUSED','ARCHIVED')),
            CONSTRAINT topic_series_cadence_check
                CHECK (cadence_per_week >= 0 AND cadence_per_week <= 21),
            CONSTRAINT topic_series_name_key UNIQUE (workspace_id, name)
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_topic_series_status ON topic_series (workspace_id, status)"
    )
    op.execute(
        "COMMENT ON TABLE topic_series IS "
        "'Topic series: a long-running column with cadence and pillar alignment.'"
    )

    op.execute(
        "ALTER TABLE topic_cards ADD COLUMN IF NOT EXISTS series_id uuid "
        "CONSTRAINT topic_cards_series_id_fkey "
        "REFERENCES topic_series (id) ON DELETE SET NULL"
    )
    op.execute("ALTER TABLE topic_cards ADD COLUMN IF NOT EXISTS scheduled_for date")
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_topic_cards_series "
        "ON topic_cards (workspace_id, series_id) WHERE series_id IS NOT NULL"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_topic_cards_scheduled "
        "ON topic_cards (workspace_id, scheduled_for) WHERE scheduled_for IS NOT NULL"
    )

    _enable_workspace_rls(_TABLE)
    _grant(_TABLE)


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_topic_cards_scheduled")
    op.execute("DROP INDEX IF EXISTS idx_topic_cards_series")
    op.execute("ALTER TABLE topic_cards DROP COLUMN IF EXISTS scheduled_for")
    op.execute("ALTER TABLE topic_cards DROP COLUMN IF EXISTS series_id")
    op.execute("DROP TABLE IF EXISTS topic_series")
