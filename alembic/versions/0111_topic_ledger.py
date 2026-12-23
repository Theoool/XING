"""选题决策账本：``audience_questions`` / ``topic_cards`` 两张表。

v1 的「选题池」只持久化决策，不持久化簇（设计见 docs/TOPIC_DECISION_SYSTEM.md）：

* ``audience_questions``：需求侧的一等公民。同一问句再被问一次只累加
  ``frequency``（``workspace_id + question_key`` 唯一）。
* ``topic_cards``：唯一持久化的决策对象 —— 一句可被反驳的判断 + 为什么是我
  + 为什么现在 + 什么时候过期。三路来源（DEMAND / ASSET / TRIGGER）共用一张表，
  ``workspace_id + dedupe_key`` 唯一保证幂等。

RLS 四条通道（照既有约定）：
- ``*_workspace_policy``：workspace 成员（``xing_app`` 用户会话）；
- ``*_worker_scoped_access``：``xing_worker_scoped`` 的租户事务；
- ``*_write_guard``：RESTRICTIVE，VIEWER 写不进来；
- ``*_delete_guard``：RESTRICTIVE FOR DELETE。

迁移是纯加法（只 CREATE），滚动升级安全。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0111_topic_ledger"
down_revision: str | None = "0110_topic_events_scoped"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLES: tuple[str, ...] = ("audience_questions", "topic_cards")


def _enable_workspace_rls(table: str) -> None:
    """workspace 成员 + xing_worker_scoped + 读写守卫四条策略。"""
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
    # ------------------------------------------------------------------ questions
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS audience_questions (
            id              uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id    uuid NOT NULL
                CONSTRAINT audience_questions_workspace_id_fkey
                    REFERENCES workspaces (id) ON DELETE CASCADE,
            question        text NOT NULL,
            question_key    text NOT NULL,
            audience        text,
            source          text NOT NULL DEFAULT 'MANUAL',
            source_ref      jsonb NOT NULL DEFAULT '{}'::jsonb,
            frequency       integer NOT NULL DEFAULT 1,
            status          text NOT NULL DEFAULT 'OPEN',
            first_asked_at  timestamptz NOT NULL DEFAULT now(),
            last_asked_at   timestamptz NOT NULL DEFAULT now(),
            created_at      timestamptz NOT NULL DEFAULT now(),
            updated_at      timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT audience_questions_source_check
                CHECK (source IN ('MANUAL','COMMENT','DM','SEARCH','SIGNAL','DISCUSSION','OTHER')),
            CONSTRAINT audience_questions_status_check
                CHECK (status IN ('OPEN','ANSWERED','ARCHIVED')),
            CONSTRAINT audience_questions_frequency_check CHECK (frequency >= 1)
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS audience_questions_key "
        "ON audience_questions (workspace_id, question_key)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_audience_questions_status "
        "ON audience_questions (workspace_id, status, last_asked_at DESC)"
    )
    op.execute(
        "COMMENT ON TABLE audience_questions IS "
        "'Audience questions (demand side) of the topic ledger.'"
    )

    # ------------------------------------------------------------------ topic_cards
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS topic_cards (
            id              uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id    uuid NOT NULL
                CONSTRAINT topic_cards_workspace_id_fkey
                    REFERENCES workspaces (id) ON DELETE CASCADE,
            origin          text NOT NULL,
            dedupe_key      text NOT NULL,
            origin_ref      jsonb NOT NULL DEFAULT '{}'::jsonb,
            question_id     uuid
                CONSTRAINT topic_cards_question_id_fkey
                    REFERENCES audience_questions (id) ON DELETE SET NULL,
            pillar_id       text,
            title           text NOT NULL,
            judgment        text NOT NULL,
            counter         text,
            boundary        text,
            stakes          text,
            audience        text,
            why_me          text,
            why_now         text,
            evidence_need   jsonb NOT NULL DEFAULT '[]'::jsonb,
            status          text NOT NULL DEFAULT 'SUGGESTED',
            spike_reason    text,
            expires_at      timestamptz,
            score           numeric(6,4),
            score_reason    jsonb NOT NULL DEFAULT '{}'::jsonb,
            expand_task_id  uuid
                CONSTRAINT topic_cards_expand_task_id_fkey
                    REFERENCES tasks (id) ON DELETE SET NULL,
            decided_at      timestamptz,
            created_by      uuid
                CONSTRAINT topic_cards_created_by_fkey
                    REFERENCES users (id) ON DELETE SET NULL,
            created_at      timestamptz NOT NULL DEFAULT now(),
            updated_at      timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT topic_cards_origin_check
                CHECK (origin IN ('DEMAND','ASSET','TRIGGER')),
            CONSTRAINT topic_cards_status_check
                CHECK (status IN ('SUGGESTED','SHORTLISTED','SELECTED',
                                  'SPIKED','EXPIRED','ARCHIVED')),
            CONSTRAINT topic_cards_dedupe_key UNIQUE (workspace_id, dedupe_key)
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_topic_cards_status "
        "ON topic_cards (workspace_id, status)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_topic_cards_origin "
        "ON topic_cards (workspace_id, origin)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_topic_cards_expires_at "
        "ON topic_cards (workspace_id, expires_at) WHERE expires_at IS NOT NULL"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_topic_cards_question "
        "ON topic_cards (workspace_id, question_id) WHERE question_id IS NOT NULL"
    )
    op.execute(
        "COMMENT ON TABLE topic_cards IS "
        "'Topic cards: the persisted decision object of the topic ledger.'"
    )

    for table in _TABLES:
        _enable_workspace_rls(table)
        _grant(table)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS topic_cards")
    op.execute("DROP TABLE IF EXISTS audience_questions")
