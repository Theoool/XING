"""W4 的另外两张表：创作简报与创意反馈。

出题只写 ``creative_ideas``；简报与反馈是 W5（采纳→brief→初稿）的落点。
这三张表同在 W4 建，是为了让 W5 不再改 schema，只加 service/端点。
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0027_creative_briefs_feedback"
down_revision: str | None = "0026_creative_ideas"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE creative_briefs (
            id           uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id uuid NOT NULL,
            idea_id      uuid NOT NULL,
            content_id   uuid,
            brief        jsonb NOT NULL,
            status       text NOT NULL DEFAULT 'DRAFT',
            created_at   timestamptz NOT NULL DEFAULT now(),

            CONSTRAINT creative_briefs_workspace_id_fkey
                FOREIGN KEY (workspace_id) REFERENCES workspaces (id) ON DELETE CASCADE,
            CONSTRAINT creative_briefs_idea_id_fkey
                FOREIGN KEY (idea_id) REFERENCES creative_ideas (id) ON DELETE CASCADE,
            CONSTRAINT creative_briefs_content_id_fkey
                FOREIGN KEY (content_id) REFERENCES contents (id) ON DELETE SET NULL,
            CONSTRAINT creative_briefs_idea_id_key UNIQUE (idea_id),
            CONSTRAINT creative_briefs_status_check
                CHECK (status IN ('DRAFT','READY','ARCHIVED'))
        )
        """
    )
    op.execute(
        "COMMENT ON TABLE creative_briefs IS "
        "'The executable brief produced from a selected creative idea; one current "
        "brief per idea.'"
    )
    op.execute(
        "COMMENT ON COLUMN creative_briefs.brief IS "
        "'reader / thesis / argument_route[] / must_use_evidence[] / counter_views[] / "
        "expected_conclusion / length.'"
    )
    op.execute(
        "CREATE INDEX idx_creative_briefs_workspace "
        "ON creative_briefs (workspace_id, created_at DESC)"
    )
    op.execute("CREATE INDEX idx_creative_briefs_content ON creative_briefs (content_id)")

    op.execute(
        """
        CREATE TABLE creative_feedback (
            id            uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id  uuid NOT NULL,
            idea_id       uuid NOT NULL,
            action        text NOT NULL,
            reason_code   text,
            reason_text   text,
            edited_fields jsonb NOT NULL DEFAULT '{}'::jsonb,
            created_by    uuid,
            created_at    timestamptz NOT NULL DEFAULT now(),

            CONSTRAINT creative_feedback_workspace_id_fkey
                FOREIGN KEY (workspace_id) REFERENCES workspaces (id) ON DELETE CASCADE,
            CONSTRAINT creative_feedback_idea_id_fkey
                FOREIGN KEY (idea_id) REFERENCES creative_ideas (id) ON DELETE CASCADE,
            CONSTRAINT creative_feedback_created_by_fkey
                FOREIGN KEY (created_by) REFERENCES users (id) ON DELETE SET NULL,
            CONSTRAINT creative_feedback_action_check
                CHECK (action IN ('ACCEPT','REJECT','EDIT'))
        )
        """
    )
    op.execute(
        "COMMENT ON TABLE creative_feedback IS "
        "'Append-only accept/reject/edit feedback; the current idea status is stored "
        "on creative_ideas.'"
    )
    op.execute(
        "COMMENT ON COLUMN creative_feedback.edited_fields IS "
        "'Fields the user edited before accepting; empty when untouched.'"
    )
    op.execute(
        "CREATE INDEX idx_creative_feedback_idea "
        "ON creative_feedback (idea_id, created_at DESC)"
    )
    op.execute(
        "CREATE INDEX idx_creative_feedback_workspace "
        "ON creative_feedback (workspace_id, created_at DESC)"
    )

    for table in ("creative_briefs", "creative_feedback"):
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

    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_app') THEN
                GRANT SELECT, INSERT, UPDATE, DELETE ON creative_briefs TO xing_app;
                GRANT SELECT, INSERT ON creative_feedback TO xing_app;
                REVOKE UPDATE, DELETE, TRUNCATE ON creative_feedback FROM xing_app;
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker') THEN
                GRANT SELECT ON creative_briefs TO xing_worker;
                GRANT SELECT, INSERT ON creative_feedback TO xing_worker;
                REVOKE UPDATE, DELETE, TRUNCATE ON creative_feedback FROM xing_worker;
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    for table in ("creative_feedback", "creative_briefs"):
        op.execute(f"DROP POLICY IF EXISTS {table}_delete_guard ON {table}")
        op.execute(f"DROP POLICY IF EXISTS {table}_write_guard ON {table}")
        op.execute(f"DROP POLICY IF EXISTS {table}_workspace_policy ON {table}")
    op.execute("DROP TABLE IF EXISTS creative_feedback")
    op.execute("DROP TABLE IF EXISTS creative_briefs")
