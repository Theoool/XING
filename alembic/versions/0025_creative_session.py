"""创作会话与信号：洞察引擎的前两张表。

## 与 PRD 的三处有意偏差

1. **状态多一个 ``SIGNALS_READY``**。PRD 的状态机是
   ``DRAFT → MINING → GENERATING → IDEAS_READY``，默认挖掘与出题是同一次异步任务。
   实际是两次：挖掘 p95 <60s、出题 p95 <90s，预算与失败原因都不同。少了这个
   停留点，挖完之后只能继续显示「正在挖」，用户看不出「信号已经有了，可以看」。

2. **信号用 ``evidences`` 数组，不用 PRD 的单个 ``asset_id`` + ``evidence_quote``**。
   F2-05 / F2-07 / F2-08 都要求「≥2 篇资产」：一个主题要出现在两篇里才算主题，
   一个矛盾要两边都有出处。单列装不下第二个出处，合并时还会丢掉一个。

3. **会话存 ``resolved_asset_ids``**。F2-02 要求「解析出的资产集合与预览一致」。
   只在请求时算一遍、挖掘时再算一遍，中间新建一篇内容就会不一致，而这种不一致
   没有任何报错。

``active_idea_id`` 暂不建：创意的表在 W4（``0026_creative_ideas``），现在建一个
指向不存在表的外键只会在迁移里留一个洞。

## 为什么用原生 SQL 建表

``op.create_table`` 会把 ``Base.metadata`` 的命名约定再套一遍，``<table>_status_check``
变成 ``ck_<table>_<table>_status_check``；而 ``0023`` / ``0024`` 都是原生 DDL，
库里已经是单前缀。混着写会让约束名出现两套风格，排查时得先猜是哪个迁移建的。

## 授权

``creative_signals`` 不给 ``UPDATE``：信号是某次挖掘的产物，重新挖掘是整体替换
（删了重插），不存在「改一条信号」。把它写进权限，和 ``query_records`` 同一口径。
"""

from alembic import op

revision = "0025_creative_session"
down_revision = "0024_atoms_source_asset"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE creative_sessions (
            id                  uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id        uuid NOT NULL
                                REFERENCES workspaces(id) ON DELETE CASCADE,
            created_by          uuid NOT NULL REFERENCES users(id) ON DELETE RESTRICT,

            -- 这次想解决什么、写给谁看、做成什么形态
            goal                text NOT NULL,
            audience            text NOT NULL,
            format              text NOT NULL,
            constraints         jsonb NOT NULL DEFAULT '{}'::jsonb,

            -- {mode: ALL|COLLECTION|TAG|ASSET, ids: []}
            source_scope        jsonb NOT NULL,
            -- 创建时解析一次就冻结：挖掘只认这份清单，不重新解析
            resolved_asset_ids  jsonb NOT NULL DEFAULT '[]'::jsonb,

            status              text NOT NULL DEFAULT 'DRAFT',
            created_at          timestamptz NOT NULL DEFAULT now(),
            updated_at          timestamptz NOT NULL DEFAULT now(),

            CONSTRAINT creative_sessions_status_check
                CHECK (status IN ('DRAFT','MINING','SIGNALS_READY','GENERATING',
                                  'IDEAS_READY','SELECTED','DRAFTED','ARCHIVED')),
            -- 空白目标等于没目标，挖出来的信号会散成什么都沾一点
            CONSTRAINT creative_sessions_goal_check
                CHECK (length(btrim(goal)) > 0),
            CONSTRAINT creative_sessions_scope_mode_check
                CHECK (source_scope ? 'mode'
                       AND source_scope->>'mode' IN ('ALL','COLLECTION','TAG','ASSET'))
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_creative_sessions_workspace_updated "
        "ON creative_sessions (workspace_id, updated_at DESC)"
    )
    op.execute(
        "CREATE INDEX idx_creative_sessions_workspace_status "
        "ON creative_sessions (workspace_id, status, updated_at DESC)"
    )

    op.execute(
        """
        CREATE TABLE creative_signals (
            id              uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id    uuid NOT NULL
                            REFERENCES workspaces(id) ON DELETE CASCADE,
            session_id      uuid NOT NULL
                            REFERENCES creative_sessions(id) ON DELETE CASCADE,

            signal_type     text NOT NULL,
            -- 一句话说清这条线索是什么。不是标题，不是摘要。
            text            text NOT NULL,
            -- [{asset_id, asset_version, quote}]，至少一条，每条 quote 都是原子引文
            evidences       jsonb NOT NULL,
            -- 由出处数量确定性算出，不是模型自评
            confidence      numeric(4,3) NOT NULL DEFAULT 0.6,
            created_at      timestamptz NOT NULL DEFAULT now(),

            CONSTRAINT creative_signals_type_check
                CHECK (signal_type IN ('THEME','POSITION','TENSION','GAP',
                                       'EVOLUTION','AUDIENCE_PAIN','QUESTION')),
            CONSTRAINT creative_signals_confidence_check
                CHECK (confidence >= 0 AND confidence <= 1),
            -- 没有出处的信号就是一句空话，进库只会污染出题
            CONSTRAINT creative_signals_evidences_check
                CHECK (jsonb_typeof(evidences) = 'array'
                       AND jsonb_array_length(evidences) >= 1)
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_creative_signals_session_type "
        "ON creative_signals (session_id, signal_type)"
    )
    # 「这条资产被哪些信号引用过」是跨会话查询，B-tree 查不了数组
    op.execute(
        "CREATE INDEX idx_creative_signals_evidences "
        "ON creative_signals USING gin (evidences jsonb_path_ops)"
    )

    op.execute(
        "COMMENT ON TABLE creative_sessions IS "
        "'One round of \"what should I write next\": goal, audience, and the frozen "
        "list of assets it may read.'"
    )
    op.execute(
        "COMMENT ON TABLE creative_signals IS "
        "'A creative lead mined from atoms: a recurring theme, a stance, a "
        "contradiction, a gap. Every row carries the atom quotes behind it.'"
    )
    op.execute(
        "COMMENT ON COLUMN creative_sessions.resolved_asset_ids IS "
        "'Frozen at creation so the preview the user saw is what mining reads.'"
    )
    op.execute(
        "COMMENT ON COLUMN creative_signals.evidences IS "
        "'[{asset_id, asset_version, quote}]. An array because a theme needs two "
        "assets to be a theme, and a contradiction needs both sides.'"
    )

    # ---------------------------------------------------------------
    # RLS：与存量表同一套函数
    # ---------------------------------------------------------------
    for table, policy in (
        ("creative_sessions", "creative_sessions_workspace_policy"),
        ("creative_signals", "creative_signals_workspace_policy"),
    ):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"""
            CREATE POLICY {policy}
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
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_app') THEN
                GRANT SELECT, INSERT, UPDATE ON creative_sessions TO xing_app;
                GRANT SELECT, INSERT, DELETE ON creative_signals TO xing_app;
                REVOKE UPDATE ON creative_signals FROM xing_app;
            END IF;

            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker') THEN
                -- worker 挖掘时要写信号，也要把会话从 MINING 推到 SIGNALS_READY。
                GRANT SELECT, INSERT, UPDATE, DELETE ON creative_sessions TO xing_worker;
                GRANT SELECT, INSERT, DELETE ON creative_signals TO xing_worker;
                REVOKE UPDATE ON creative_signals FROM xing_worker;
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    """整表删除。信号是派生数据，可从原子重算，不做搬迁。"""
    op.execute("DROP TABLE IF EXISTS creative_signals")
    op.execute("DROP TABLE IF EXISTS creative_sessions")
