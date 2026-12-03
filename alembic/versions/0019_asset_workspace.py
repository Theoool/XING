"""资产工作台地基：contents 扩展、content_chunks、asset_events。

这一版只做 P0 资产纵切需要的部分：
- contents 增加 asset_type / asset_kind / summary / source_* / visibility / language / ready_*
- 新增 content_chunks，让检索能覆盖生成内容
- 新增 asset_events，记录创建/改版/READY/归档等审计事件

刻意不做：
- 不改 contents.status 的 7 值 CHECK（READY 本来就在里面，P0 可直接用）
- 不删 approvals 触发器（P0 不依赖审批，但也不破坏旧链路）
- 不建 collection/tag/prompt 表（P1）
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0019_asset_workspace"
down_revision: str | None = "0018_role_guard"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    # ==============================================================
    # 1. contents 扩展为资产主表
    # ==============================================================
    op.execute("ALTER TABLE contents ADD COLUMN asset_type text NOT NULL DEFAULT 'ARTICLE'")
    op.execute(
        "ALTER TABLE contents ADD COLUMN asset_kind text NOT NULL DEFAULT 'COMPOSED'"
    )
    op.execute("ALTER TABLE contents ADD COLUMN summary text")
    op.execute(
        "ALTER TABLE contents ADD COLUMN source_type text NOT NULL DEFAULT 'GENERATED'"
    )
    op.execute("ALTER TABLE contents ADD COLUMN source_ref text")
    op.execute("ALTER TABLE contents ADD COLUMN parent_asset_id uuid")
    op.execute(
        "COMMENT ON COLUMN contents.parent_asset_id IS "
        "'Variant/derived-from pointer. Self-FK, set null on delete.'"
    )
    op.execute(
        "ALTER TABLE contents ADD COLUMN visibility text NOT NULL DEFAULT 'WORKSPACE'"
    )
    op.execute("ALTER TABLE contents ADD COLUMN language text NOT NULL DEFAULT 'zh'")
    op.execute("ALTER TABLE contents ADD COLUMN ready_at timestamptz")
    op.execute("ALTER TABLE contents ADD COLUMN ready_by uuid")

    # 旧 content_type 迁到 asset_type：VIDEO_SCRIPT -> SCRIPT，其余同名。
    op.execute(
        """
        UPDATE contents
           SET asset_type = CASE content_type
               WHEN 'VIDEO_SCRIPT' THEN 'SCRIPT'
               WHEN 'ARTICLE' THEN 'ARTICLE'
               WHEN 'POST' THEN 'POST'
               WHEN 'AUDIO' THEN 'AUDIO'
               ELSE 'ARTICLE'
           END
        """
    )

    op.execute(
        """
        ALTER TABLE contents
            ADD CONSTRAINT contents_asset_type_check
            CHECK (asset_type IN (
                'ARTICLE','POST','SCRIPT','AUDIO','NOTE','SUMMARY',
                'BRIEF','TEMPLATE','FAQ','VARIANT'
            ))
        """
    )
    op.execute(
        """
        ALTER TABLE contents
            ADD CONSTRAINT contents_asset_kind_check
            CHECK (asset_kind IN ('SOURCE','DERIVED','COMPOSED'))
        """
    )
    op.execute(
        """
        ALTER TABLE contents
            ADD CONSTRAINT contents_source_type_check
            CHECK (source_type IN ('UPLOAD','URL','PASTE','GENERATED','CHAT','IMPORT'))
        """
    )
    op.execute(
        """
        ALTER TABLE contents
            ADD CONSTRAINT contents_visibility_check
            CHECK (visibility IN ('PRIVATE','WORKSPACE','SHARED'))
        """
    )
    op.execute(
        """
        ALTER TABLE contents
            ADD CONSTRAINT contents_parent_asset_id_fkey
            FOREIGN KEY (parent_asset_id) REFERENCES contents (id) ON DELETE SET NULL
        """
    )
    op.execute(
        """
        ALTER TABLE contents
            ADD CONSTRAINT contents_ready_by_fkey
            FOREIGN KEY (ready_by) REFERENCES users (id) ON DELETE SET NULL
        """
    )

    op.execute(
        "CREATE INDEX idx_contents_workspace_asset_type "
        "ON contents (workspace_id, asset_type)"
    )
    op.execute(
        "CREATE INDEX idx_contents_workspace_asset_kind "
        "ON contents (workspace_id, asset_kind)"
    )
    op.execute("CREATE INDEX idx_contents_parent_asset ON contents (parent_asset_id)")

    # ==============================================================
    # 2. content_chunks
    # ==============================================================
    op.execute(
        """
        CREATE TABLE content_chunks (
            id            uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id  uuid NOT NULL,
            content_id    uuid NOT NULL,
            version_number integer NOT NULL,
            seq           integer NOT NULL,
            content       text NOT NULL,
            content_tokens text,
            token_count   integer NOT NULL,
            embedding     vector(1024) NOT NULL,
            tsv           tsvector GENERATED ALWAYS AS (
                              to_tsvector('simple', coalesce(content_tokens, content))
                          ) STORED,
            metadata      jsonb NOT NULL DEFAULT '{}'::jsonb,
            created_at    timestamptz NOT NULL DEFAULT now(),

            CONSTRAINT content_chunks_workspace_id_fkey
                FOREIGN KEY (workspace_id) REFERENCES workspaces (id) ON DELETE CASCADE,
            CONSTRAINT content_chunks_content_id_fkey
                FOREIGN KEY (content_id) REFERENCES contents (id) ON DELETE CASCADE,
            CONSTRAINT content_chunks_content_id_version_seq_key
                UNIQUE (content_id, version_number, seq)
        )
        """
    )
    op.execute(
        "COMMENT ON TABLE content_chunks IS "
        "'Retrieval unit for generated content assets; one version split into seq-ordered pieces.'"
    )
    op.execute(
        "COMMENT ON COLUMN content_chunks.content_tokens IS "
        "'Whitespace-joined tokens from the app-side segmenter. NULL falls back to raw content in tsv.'"
    )
    op.execute(
        "COMMENT ON COLUMN content_chunks.tsv IS "
        "'Generated from content_tokens so simple config sees one Chinese word per token.'"
    )
    op.execute(
        "CREATE INDEX idx_content_chunks_workspace ON content_chunks (workspace_id)"
    )
    op.execute(
        "CREATE INDEX content_chunks_vec_idx ON content_chunks "
        "USING hnsw (embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64)"
    )
    op.execute("CREATE INDEX content_chunks_tsv_idx ON content_chunks USING gin (tsv)")

    # ==============================================================
    # 3. asset_events
    # ==============================================================
    op.execute(
        """
        CREATE TABLE asset_events (
            id          uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id uuid NOT NULL,
            content_id  uuid NOT NULL,
            event_type  text NOT NULL,
            actor_id    uuid,
            payload     jsonb NOT NULL DEFAULT '{}'::jsonb,
            created_at  timestamptz NOT NULL DEFAULT now(),

            CONSTRAINT asset_events_workspace_id_fkey
                FOREIGN KEY (workspace_id) REFERENCES workspaces (id) ON DELETE CASCADE,
            CONSTRAINT asset_events_content_id_fkey
                FOREIGN KEY (content_id) REFERENCES contents (id) ON DELETE CASCADE,
            CONSTRAINT asset_events_actor_id_fkey
                FOREIGN KEY (actor_id) REFERENCES users (id) ON DELETE SET NULL
        )
        """
    )
    op.execute(
        "COMMENT ON TABLE asset_events IS "
        "'Append-only audit events for content assets (created, versioned, ready, archived).'"
    )
    op.execute(
        "CREATE INDEX idx_asset_events_content ON asset_events (content_id, created_at DESC)"
    )
    op.execute(
        "CREATE INDEX idx_asset_events_workspace ON asset_events (workspace_id, created_at DESC)"
    )

    # ==============================================================
    # 4. RLS
    # ==============================================================
    for table in ("content_chunks", "asset_events"):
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

    # ==============================================================
    # 5. 授权
    # ==============================================================
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_app') THEN
                -- P0 的同步导入由应用进程写 chunk；worker 也保留写权限。
                -- 后续把索引改成异步任务时，再收回 INSERT。
                GRANT SELECT, INSERT, DELETE ON content_chunks TO xing_app;
                REVOKE UPDATE, TRUNCATE ON content_chunks FROM xing_app;
                -- 审计事件只追加，不修改不删除。
                GRANT SELECT, INSERT ON asset_events TO xing_app;
                REVOKE UPDATE, DELETE, TRUNCATE ON asset_events FROM xing_app;
            END IF;

            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker') THEN
                GRANT SELECT, INSERT, UPDATE, DELETE ON content_chunks TO xing_worker;
                GRANT SELECT, INSERT ON asset_events TO xing_worker;
                REVOKE UPDATE, DELETE, TRUNCATE ON asset_events FROM xing_worker;
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    for table in ("asset_events", "content_chunks"):
        op.execute(f"DROP POLICY IF EXISTS {table}_delete_guard ON {table}")
        op.execute(f"DROP POLICY IF EXISTS {table}_write_guard ON {table}")
        op.execute(f"DROP POLICY IF EXISTS {table}_workspace_policy ON {table}")

    op.execute("DROP TABLE IF EXISTS asset_events")
    op.execute("DROP TABLE IF EXISTS content_chunks")

    op.execute("DROP INDEX IF EXISTS idx_contents_parent_asset")
    op.execute("DROP INDEX IF EXISTS idx_contents_workspace_asset_kind")
    op.execute("DROP INDEX IF EXISTS idx_contents_workspace_asset_type")

    op.execute("ALTER TABLE contents DROP CONSTRAINT IF EXISTS contents_ready_by_fkey")
    op.execute(
        "ALTER TABLE contents DROP CONSTRAINT IF EXISTS contents_parent_asset_id_fkey"
    )
    op.execute("ALTER TABLE contents DROP CONSTRAINT IF EXISTS contents_visibility_check")
    op.execute("ALTER TABLE contents DROP CONSTRAINT IF EXISTS contents_source_type_check")
    op.execute("ALTER TABLE contents DROP CONSTRAINT IF EXISTS contents_asset_kind_check")
    op.execute("ALTER TABLE contents DROP CONSTRAINT IF EXISTS contents_asset_type_check")

    for column in (
        "ready_by",
        "ready_at",
        "language",
        "visibility",
        "parent_asset_id",
        "source_ref",
        "source_type",
        "summary",
        "asset_kind",
        "asset_type",
    ):
        op.execute(f"ALTER TABLE contents DROP COLUMN IF EXISTS {column}")
