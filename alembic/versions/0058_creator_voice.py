"""Creator voice assets: feedback events, per-variant profiles, exemplars.

四张表放进同一个迁移，不是图省事：``style_feedback_events.voice_id`` 外键指向
``creator_voices``，拆成两个 revision 就得先建一个可空外键、再 ALTER 补约束，
多出来的中间态在迁移历史里永久留存，而收益只是"提交粒度更好看"。

设计说明见 ``docs/CREATOR_VOICE_ENGINE.md`` §2。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0058_creator_voice"
down_revision: str | None = "0057_query_record_agent_origin"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLES = (
    "style_feedback_events",
    "style_exemplars",
    "creator_voice_versions",
    "creator_voices",
)


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE creator_voices (
            id                     uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id           uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
            kind                   text NOT NULL DEFAULT 'BODY',
            content_type           text NOT NULL DEFAULT 'GENERAL',
            status                 text NOT NULL DEFAULT 'ACTIVE',
            sample_count           integer NOT NULL DEFAULT 0,
            current_version_number integer NOT NULL DEFAULT 0,
            locked_fields          jsonb NOT NULL DEFAULT '[]'::jsonb,
            lock_version           bigint NOT NULL DEFAULT 0,
            created_at             timestamptz NOT NULL DEFAULT now(),
            updated_at             timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT creator_voices_kind_check CHECK (kind IN ('BODY','TITLE')),
            CONSTRAINT creator_voices_status_check CHECK (status IN ('ACTIVE','ARCHIVED')),
            CONSTRAINT creator_voices_scope_key UNIQUE (workspace_id, kind, content_type)
        )
        """
    )
    op.execute(
        "COMMENT ON TABLE creator_voices IS "
        "'One style slot per workspace × kind × content_type. Content lives in versions.'"
    )

    op.execute(
        """
        CREATE TABLE creator_voice_versions (
            id             uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id   uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
            voice_id       uuid NOT NULL REFERENCES creator_voices(id) ON DELETE CASCADE,
            version_number integer NOT NULL,
            fingerprint    jsonb NOT NULL DEFAULT '{}'::jsonb,
            rules          jsonb NOT NULL DEFAULT '{}'::jsonb,
            confidence     numeric(3,2) NOT NULL DEFAULT 0.00,
            sample_count   integer NOT NULL DEFAULT 0,
            derived_from   jsonb NOT NULL DEFAULT '{}'::jsonb,
            created_at     timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT creator_voice_versions_no UNIQUE (voice_id, version_number),
            CONSTRAINT creator_voice_versions_conf_check
                CHECK (confidence >= 0 AND confidence <= 1)
        )
        """
    )
    op.execute(
        "COMMENT ON TABLE creator_voice_versions IS "
        "'Immutable style snapshots. INSERT only — this is what makes the audit hold.'"
    )

    op.execute(
        """
        CREATE TABLE style_exemplars (
            id           uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
            version_id   uuid NOT NULL REFERENCES creator_voice_versions(id) ON DELETE CASCADE,
            content_id   uuid REFERENCES contents(id) ON DELETE SET NULL,
            role         text NOT NULL,
            text         text NOT NULL,
            char_count   integer NOT NULL,
            created_at   timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT style_exemplars_role_check
                CHECK (role IN ('OPENING','TRANSITION','CLOSING','TITLE_SET')),
            CONSTRAINT style_exemplars_len_check CHECK (char_count BETWEEN 40 AND 400)
        )
        """
    )
    op.execute("CREATE INDEX style_exemplars_version ON style_exemplars (version_id, role)")
    op.execute(
        "COMMENT ON TABLE style_exemplars IS "
        "'Short excerpts only (≤400 chars) with a content pointer — never full copies.'"
    )

    op.execute(
        """
        CREATE TABLE style_feedback_events (
            id           uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
            voice_id     uuid REFERENCES creator_voices(id) ON DELETE CASCADE,
            content_id   uuid REFERENCES contents(id) ON DELETE SET NULL,
            origin       text NOT NULL,
            edit_type    text NOT NULL,
            scope        text NOT NULL,
            signal       text NOT NULL,
            before_text  text,
            after_text   text,
            confidence   numeric(3,2) NOT NULL DEFAULT 0.50,
            status       text NOT NULL DEFAULT 'PENDING',
            consumed_at  timestamptz,
            created_at   timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT style_feedback_origin_check
                CHECK (origin IN ('USER_REVISION','EXPLICIT','REJECTED_DRAFT','SELECTION')),
            CONSTRAINT style_feedback_type_check
                CHECK (edit_type IN ('VOICE','TONE','STRUCTURE','FACT','CONTENT','PLATFORM','UNKNOWN')),
            CONSTRAINT style_feedback_status_check
                CHECK (status IN ('PENDING','CONSUMED','REJECTED'))
        )
        """
    )
    op.execute(
        "CREATE INDEX style_feedback_pending "
        "ON style_feedback_events (workspace_id, status, created_at DESC)"
    )
    op.execute(
        "COMMENT ON TABLE style_feedback_events IS "
        "'Append-only learning signals. Never written back into a profile directly.'"
    )

    for table in _TABLES:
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


def downgrade() -> None:
    for table in _TABLES:
        op.execute(f"DROP TABLE IF EXISTS {table}")
