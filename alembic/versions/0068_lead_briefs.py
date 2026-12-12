"""判据与判定：``workspace_briefs`` / ``lead_verdicts``。

这两张表接替的是「把 ``strategy_config`` 每个字符串当关键词」那套做法。

## 为什么判据要单独存一份，而不是每次现算

判据是**模型产出物**（把 ``pillar.rule`` 翻译成可核对的条件），不是纯函数。
现算等于每次请求都花一次钱、还可能给出不同答案，而界面上同一屏里两条线索
需要同一把尺子。存下来之后，``version`` 是输入指纹，配置改了指纹变、旧判据
自动失效，缓存不需要任何手工清理。

## 为什么 ``lead_verdicts`` 的 evidence 是单值 text

一条判定只留一个证据，且必须是 ``title`` 或 ``summary`` 的原文子串。
落成单值是为了让「证据可核验」成为约束而不是承诺 —— 前端标红即失败。
``evidence_field`` 记住出处，否则标题和摘要拼起来做子串校验时，
跨字段的拼接会被误判为命中。

## 为什么不给 ``tier`` 建 enum

tier 是产品分档（topic / material / none），会随判据演进增删。
``text + CHECK`` 改起来是一次 ALTER，enum 要新建类型再迁移列，
而这个库已有的做法（fetch_status、status 等）一律是 text + CHECK。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0068_lead_briefs"
down_revision: str | None = "0067_insight_asset_limit"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE workspace_briefs (
            id              uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id    uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
            version         text NOT NULL,
            identity        text NOT NULL,
            pillars         jsonb NOT NULL,
            guards          jsonb NOT NULL DEFAULT '[]'::jsonb,
            title_rules     jsonb NOT NULL DEFAULT '{}'::jsonb,
            source_snapshot jsonb NOT NULL DEFAULT '{}'::jsonb,
            is_active       boolean NOT NULL DEFAULT true,
            compiled_by     text NOT NULL DEFAULT 'llm',
            model           text,
            created_at      timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT workspace_briefs_version_key UNIQUE (workspace_id, version),
            CONSTRAINT workspace_briefs_compiled_by_check
                CHECK (compiled_by IN ('llm', 'rule'))
        )
        """
    )
    # 一个工作区同时只有一版生效。部分唯一索引把「忘记关旧版」变成写不进去，
    # 而不是要靠调用方自觉。
    op.execute(
        "CREATE UNIQUE INDEX workspace_briefs_one_active "
        "ON workspace_briefs (workspace_id) WHERE is_active"
    )

    op.execute(
        """
        CREATE TABLE lead_verdicts (
            id             uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id   uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
            event_id       uuid NOT NULL REFERENCES external_events(id) ON DELETE CASCADE,
            brief_version  text NOT NULL,
            tier           text NOT NULL,
            pillar_id      text,
            pillar_name    text,
            headline       text,
            angle          text,
            evidence       text,
            evidence_field text,
            confidence     numeric(4,3) NOT NULL DEFAULT 0,
            reason         text,
            model          text,
            judged_at      timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT lead_verdicts_tier_check
                CHECK (tier IN ('topic', 'material', 'none')),
            CONSTRAINT lead_verdicts_confidence_check
                CHECK (confidence >= 0 AND confidence <= 1),
            CONSTRAINT lead_verdicts_evidence_field_check
                CHECK (evidence_field IS NULL OR evidence_field IN ('title', 'summary')),
            CONSTRAINT lead_verdicts_workspace_event_brief_key
                UNIQUE (workspace_id, event_id, brief_version)
        )
        """
    )
    # 匹配线只读 tier='topic'，热点线按时间读；两条都从这张索引出。
    op.execute(
        "CREATE INDEX lead_verdicts_tier ON lead_verdicts (workspace_id, brief_version, tier)"
    )

    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker') THEN
                EXECUTE 'GRANT SELECT, INSERT, UPDATE ON workspace_briefs TO xing_worker';
                EXECUTE 'GRANT SELECT, INSERT, UPDATE ON lead_verdicts TO xing_worker';
            END IF;
        END
        $$;
        """
    )

    for table in ("workspace_briefs", "lead_verdicts"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"""
            CREATE POLICY {table}_workspace_policy ON {table}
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
    op.execute("DROP TABLE IF EXISTS lead_verdicts")
    op.execute("DROP TABLE IF EXISTS workspace_briefs")
