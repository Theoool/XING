"""IP 叙事卡（v4）：``ip_narrative_versions`` —— 「我怎么看」的版本化快照。

- ``card``：母题 / 立场 / 评价姿态 / 常打的冲突 / 证据偏好 / 开场·结构偏好 / 禁用边界（JSONB）
- ``version_number``：同一工作区递增；最新一版 = 当前卡（不可变快照，只 INSERT）

RLS 四条通道照 0111 的约定（workspace_policy / worker_scoped_access /
write_guard / delete_guard）。纯加法迁移，滚动升级安全。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0116_ip_narrative"
down_revision: str | None = "0115_author_transcripts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "ip_narrative_versions"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS ip_narrative_versions (
            id             uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id   uuid NOT NULL
                CONSTRAINT ip_narrative_versions_workspace_id_fkey
                    REFERENCES workspaces (id) ON DELETE CASCADE,
            version_number integer NOT NULL,
            card           jsonb NOT NULL DEFAULT '{}'::jsonb,
            evidence       jsonb NOT NULL DEFAULT '{}'::jsonb,
            change_summary text,
            created_by     uuid
                CONSTRAINT ip_narrative_versions_created_by_fkey
                    REFERENCES users (id) ON DELETE SET NULL,
            created_at     timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ip_narrative_versions_ws_version_key UNIQUE (workspace_id, version_number),
            CONSTRAINT ip_narrative_versions_version_check CHECK (version_number >= 1)
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_ip_narrative_versions_workspace "
        "ON ip_narrative_versions (workspace_id, version_number)"
    )
    op.execute(
        "COMMENT ON TABLE ip_narrative_versions IS "
        "'Versioned IP narrative card (motifs/positions/evaluation posture).'"
    )

    op.execute(f"ALTER TABLE {_TABLE} ENABLE ROW LEVEL SECURITY")
    op.execute(
        f"""
        CREATE POLICY {_TABLE}_workspace_policy
            ON {_TABLE}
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
        CREATE POLICY {_TABLE}_worker_scoped_access
            ON {_TABLE}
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
        CREATE POLICY {_TABLE}_write_guard
            ON {_TABLE}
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
        CREATE POLICY {_TABLE}_delete_guard
            ON {_TABLE}
            AS RESTRICTIVE
            FOR DELETE
            USING (
                app.current_user_id() IS NULL
                OR app.can_write(workspace_id)
            )
        """
    )
    op.execute(
        f"""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_app') THEN
                GRANT SELECT, INSERT, UPDATE, DELETE ON {_TABLE} TO xing_app;
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker') THEN
                GRANT SELECT, INSERT, UPDATE, DELETE ON {_TABLE} TO xing_worker;
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker_scoped') THEN
                GRANT SELECT, INSERT, UPDATE, DELETE ON {_TABLE} TO xing_worker_scoped;
            END IF;
        END
        $$
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS ip_narrative_versions")
