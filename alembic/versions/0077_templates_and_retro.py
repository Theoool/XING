"""P5：结构模板库、复盘回流与周报。

三件事：

``knowledge_templates``
    可被套用的结构骨架。它与 ``contents.asset_type='TEMPLATE'`` 不重复：
    后者是一篇「模板内容」，前者是「这套结构可以被另一篇稿子套用」。

``knowledge_items.origin``
    复盘回流必须能标 ``RETRO``。没有它，候选原子和普通导入素材混在一起，
    人无法判断「这条是系统从旧稿里提出来的，还没被确认」。

``daily_digests.period``
    周报复用同一张摘要表。唯一键必须带 ``period``，否则同一天的日报与周报
    会互相覆盖。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0077_templates_and_retro"
down_revision: str | None = "0076_agent_run_notes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # --- 原子来源 ---------------------------------------------------------
    op.execute(
        "ALTER TABLE knowledge_items "
        "ADD COLUMN origin text NOT NULL DEFAULT 'UPLOAD'"
    )
    op.execute(
        "ALTER TABLE knowledge_items "
        "ADD CONSTRAINT knowledge_items_origin_check "
        "CHECK (origin IN ('UPLOAD','CONTENT','API','MANUAL','RETRO'))"
    )
    op.execute("UPDATE knowledge_items SET origin = 'CONTENT' WHERE source_asset_id IS NOT NULL")
    op.execute(
        "COMMENT ON COLUMN knowledge_items.origin IS "
        "'UPLOAD / CONTENT / API / MANUAL / RETRO.'"
    )

    # --- 结构模板库 -------------------------------------------------------
    op.execute(
        """
        CREATE TABLE knowledge_templates (
            id                 uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id       uuid NOT NULL
                REFERENCES workspaces(id) ON DELETE CASCADE,
            name               text NOT NULL,
            template_kind      text NOT NULL,
            skeleton           text NOT NULL,
            variables          jsonb NOT NULL DEFAULT '[]'::jsonb,
            example_content_id uuid
                REFERENCES contents(id) ON DELETE SET NULL,
            use_count          integer NOT NULL DEFAULT 0,
            status             text NOT NULL DEFAULT 'ACTIVE',
            created_by         uuid,
            created_at         timestamptz NOT NULL DEFAULT now(),
            updated_at         timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT knowledge_templates_workspace_name_key
                UNIQUE (workspace_id, name),
            CONSTRAINT knowledge_templates_kind_check
                CHECK (template_kind IN
                       ('OPENING','ARGUMENT','LIST','STORY','CONTRAST','RETRO')),
            CONSTRAINT knowledge_templates_status_check
                CHECK (status IN ('ACTIVE','ARCHIVED'))
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_knowledge_templates_workspace_kind "
        "ON knowledge_templates (workspace_id, template_kind, status)"
    )
    op.execute(
        "COMMENT ON TABLE knowledge_templates IS "
        "'Reusable structure skeletons. Distinct from contents with "
        "asset_type=''TEMPLATE'': this is a tool, that is a piece of content.'"
    )

    # --- 周报：period 加入唯一键 ------------------------------------------
    op.execute(
        "ALTER TABLE daily_digests "
        "ADD COLUMN period text NOT NULL DEFAULT 'DAY'"
    )
    op.execute(
        "ALTER TABLE daily_digests "
        "ADD CONSTRAINT daily_digests_period_check CHECK (period IN ('DAY','WEEK'))"
    )
    op.execute("ALTER TABLE daily_digests DROP CONSTRAINT daily_digests_day_key")
    op.execute(
        "ALTER TABLE daily_digests ADD CONSTRAINT daily_digests_day_key "
        "UNIQUE (workspace_id, user_id, digest_date, period)"
    )

    # --- 权限与 RLS -------------------------------------------------------
    op.execute(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON knowledge_templates TO xing_app"
    )
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker') THEN
                EXECUTE 'GRANT SELECT, INSERT, UPDATE, DELETE ON knowledge_templates '
                        'TO xing_worker';
            END IF;
        END
        $$;
        """
    )
    op.execute("ALTER TABLE knowledge_templates ENABLE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY knowledge_templates_workspace_policy ON knowledge_templates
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
    # 周报行在旧唯一键下会与日报撞车，先删掉周报再回滚约束。
    op.execute("DELETE FROM daily_digests WHERE period = 'WEEK'")
    op.execute("ALTER TABLE daily_digests DROP CONSTRAINT IF EXISTS daily_digests_day_key")
    op.execute("ALTER TABLE daily_digests DROP CONSTRAINT IF EXISTS daily_digests_period_check")
    op.execute("ALTER TABLE daily_digests DROP COLUMN IF EXISTS period")
    op.execute(
        "ALTER TABLE daily_digests ADD CONSTRAINT daily_digests_day_key "
        "UNIQUE (workspace_id, user_id, digest_date)"
    )

    op.execute("DROP TABLE IF EXISTS knowledge_templates")
    op.execute(
        "ALTER TABLE knowledge_items DROP CONSTRAINT IF EXISTS knowledge_items_origin_check"
    )
    op.execute("ALTER TABLE knowledge_items DROP COLUMN IF EXISTS origin")
