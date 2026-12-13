"""K3 连接层与 K4 人工事件。

0074 让原子有了分区与记账，但「这条素材和哪个选题有关」仍然只能靠语义猜。
这个迁移补上连接与人工信号：

``topic_knowledge``
    一行 = 一条原子以一个明确关系（支持 / 反方 / 背景 / 来源）挂在一个选题上。
    ``state`` 把 AI 提议（PENDING）与人确认（CONFIRMED/REJECTED）分开；
    被否掉的行不删，它是排序最需要的负样本。``workspace_id`` 与复合外键一起
    保证 worker 绕过 RLS 时也写不进跨租户的关系。

``knowledge_usage_events``
    人接受 / 否掉的低频事件。三档日聚合回答「用了几次」，这张表回答
    「哪一次被人明确否掉」——两者口径不同，不能合并。

迁移顺序：``knowledge_items`` 先补 ``(id, workspace_id)`` 唯一键，否则
``topic_knowledge`` 的复合外键没有可引用的目标。改的是约束不是数据，对现有
行零影响。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0075_topic_knowledge"
down_revision: str | None = "0074_knowledge_library"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 复合外键的目标。worker 是 BYPASSRLS，只有 (id, workspace_id) 能挡住
    # 「把 A 租户的知识挂到 B 租户的选题上」。
    op.execute(
        "ALTER TABLE knowledge_items "
        "ADD CONSTRAINT knowledge_items_id_workspace_key UNIQUE (id, workspace_id)"
    )

    op.execute(
        """
        CREATE TABLE topic_knowledge (
            workspace_id uuid NOT NULL
                REFERENCES workspaces(id) ON DELETE CASCADE,
            topic_id     uuid NOT NULL,
            item_id      uuid NOT NULL,
            relation     text NOT NULL DEFAULT 'SUPPORTS',
            weight       numeric(4,3) NOT NULL DEFAULT 1.0,
            state        text NOT NULL DEFAULT 'PENDING',
            note         text,
            created_by   uuid,
            created_at   timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT topic_knowledge_pkey
                PRIMARY KEY (topic_id, item_id, relation),
            CONSTRAINT topic_knowledge_topic_workspace_fkey
                FOREIGN KEY (topic_id, workspace_id)
                REFERENCES topics(id, workspace_id) ON DELETE CASCADE,
            CONSTRAINT topic_knowledge_item_workspace_fkey
                FOREIGN KEY (item_id, workspace_id)
                REFERENCES knowledge_items(id, workspace_id) ON DELETE CASCADE,
            CONSTRAINT topic_knowledge_relation_check
                CHECK (relation IN ('SUPPORTS','CONTRASTS','CONTEXT','SOURCE')),
            CONSTRAINT topic_knowledge_state_check
                CHECK (state IN ('PENDING','CONFIRMED','REJECTED')),
            CONSTRAINT topic_knowledge_weight_check
                CHECK (weight >= 0 AND weight <= 1)
        )
        """
    )
    # 反查「这条原子被哪些选题引用」按 item 走；选题证据包按 topic + state 走。
    op.execute(
        "CREATE INDEX idx_topic_knowledge_item "
        "ON topic_knowledge (workspace_id, item_id)"
    )
    op.execute(
        "CREATE INDEX idx_topic_knowledge_topic_state "
        "ON topic_knowledge (workspace_id, topic_id, state)"
    )

    op.execute(
        """
        CREATE TABLE knowledge_usage_events (
            id           uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id uuid NOT NULL
                REFERENCES workspaces(id) ON DELETE CASCADE,
            item_id      uuid NOT NULL
                REFERENCES knowledge_items(id) ON DELETE CASCADE,
            event_type   text NOT NULL,
            topic_id     uuid,
            content_id   uuid,
            agent_run_id uuid,
            created_at   timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT knowledge_usage_events_type_check
                CHECK (event_type IN ('ACCEPTED','REJECTED'))
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_knowledge_usage_events_item "
        "ON knowledge_usage_events (workspace_id, item_id, created_at DESC)"
    )
    op.execute(
        "CREATE INDEX idx_knowledge_usage_events_topic "
        "ON knowledge_usage_events (workspace_id, topic_id)"
    )

    # --- 注释：与 ORM 模型逐字一致（alembic check 会比对） -------------------
    op.execute(
        "COMMENT ON TABLE topic_knowledge IS "
        "'Why an atom belongs to a topic. AI writes PENDING; only a human moves "
        "a row to CONFIRMED or REJECTED.'"
    )
    op.execute(
        "COMMENT ON TABLE knowledge_usage_events IS "
        "'Human accept/reject events. Low frequency, high value: a rejected "
        "recall is the strongest ranking signal the system has.'"
    )

    # --- 权限与 RLS -------------------------------------------------------
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON topic_knowledge TO xing_app")
    op.execute(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON knowledge_usage_events TO xing_app"
    )
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker') THEN
                EXECUTE 'GRANT SELECT, INSERT, UPDATE, DELETE ON topic_knowledge '
                        'TO xing_worker';
                EXECUTE 'GRANT SELECT, INSERT, UPDATE, DELETE ON '
                        'knowledge_usage_events TO xing_worker';
            END IF;
        END
        $$;
        """
    )

    for table in ("topic_knowledge", "knowledge_usage_events"):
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
    op.execute("DROP TABLE IF EXISTS knowledge_usage_events")
    op.execute("DROP TABLE IF EXISTS topic_knowledge")
    op.execute(
        "ALTER TABLE knowledge_items "
        "DROP CONSTRAINT IF EXISTS knowledge_items_id_workspace_key"
    )
