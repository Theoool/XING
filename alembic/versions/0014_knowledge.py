"""知识库：上传的原始文件、从文件里读出来的条目、以及检索用的切片。

三张表对应三个不同的生命周期，混成一张会同时失去三件事：

    knowledge_assets   一次上传。状态机 PENDING → PARSING → READY/FAILED。
                       重传同一个文件时它不该再多一行（UNIQUE workspace+sha256）。
    knowledge_items    从文件里读出来的「知识」—— 一条经历、一个观点、一份案例。
                       带 kind / confirmed_by_user：AI 读出来的东西在被确认之前
                       不是事实，这一点必须能在库里表示，否则「我的知识库」
                       会慢慢变成一个没人校对过的传言集合。
    knowledge_chunks   检索的物理单位。一条 item 切成若干片，每片带 1024 维向量
                       和 tsvector。W4 才写入，这里先建好 —— 三张表互相引用，
                       分两次迁移只会让第二次要重复一遍授权。

`sha256` 可空是刻意的：presign 阶段服务器还没拿到字节，算不出摘要。PG 的
唯一索引把 NULL 视为互不相等，所以「未完成上传的资产」不会互相冲突，
而一旦提交（服务端流式算出 sha256）重复文件立刻撞上 UNIQUE。
"""
from collections.abc import Sequence

from alembic import op

revision: str = "0014_knowledge"
down_revision: str | None = "0013_ip_profile"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 已有 0002 建过这个扩展（external_events.search_vector 用的是 tsvector）。
    # 这里再声明一次是为了让迁移在空库上也能独立跑通。
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    # ==============================================================
    # 1. 原始资产
    # ==============================================================
    op.execute(
        """
        CREATE TABLE knowledge_assets (
            id           uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id uuid NOT NULL,
            filename     text NOT NULL,
            mime         text NOT NULL,
            size_bytes   bigint NOT NULL,
            sha256       text,
            storage_key  text NOT NULL,
            status       text NOT NULL DEFAULT 'PENDING',
            error        text,
            char_count   integer NOT NULL DEFAULT 0,
            created_at   timestamptz NOT NULL DEFAULT now(),
            updated_at   timestamptz NOT NULL DEFAULT now(),

            CONSTRAINT knowledge_assets_workspace_id_fkey
                FOREIGN KEY (workspace_id) REFERENCES workspaces (id) ON DELETE CASCADE,
            CONSTRAINT knowledge_assets_workspace_id_sha256_key UNIQUE (workspace_id, sha256),
            CONSTRAINT knowledge_assets_status_check
                CHECK (status IN ('PENDING', 'PARSING', 'READY', 'FAILED')),
            CONSTRAINT knowledge_assets_size_check CHECK (size_bytes > 0)
        )
        """
    )
    op.execute(
        "COMMENT ON TABLE knowledge_assets IS "
        "'One row per uploaded file. State machine PENDING -> PARSING -> READY/FAILED; "
        "the bytes live in object storage, not here.'"
    )
    op.execute(
        "COMMENT ON COLUMN knowledge_assets.sha256 IS "
        "'Computed server-side at commit, streaming over the stored object. NULL while "
        "the upload is still in flight; the unique index treats NULLs as distinct.'"
    )
    op.execute(
        "COMMENT ON COLUMN knowledge_assets.storage_key IS "
        "'Object key inside the bucket. Never a URL: presigned URLs expire, keys do not.'"
    )
    op.execute(
        """
        CREATE TRIGGER trg_knowledge_assets_updated_at
        BEFORE UPDATE ON knowledge_assets
        FOR EACH ROW EXECUTE FUNCTION set_updated_at()
        """
    )
    # 列表按上传时间倒序；轮询解析状态按 (workspace, status) 过滤。
    op.execute(
        "CREATE INDEX idx_knowledge_assets_workspace_created "
        "ON knowledge_assets (workspace_id, created_at DESC)"
    )
    op.execute(
        "CREATE INDEX idx_knowledge_assets_workspace_status "
        "ON knowledge_assets (workspace_id, status)"
    )

    # ==============================================================
    # 2. 知识条目
    # ==============================================================
    # confidence 是「这条被读出来的把握」，confirmed_by_user 是「人看过并认了」。
    # 两者不能合并：AI 很有把握地读错一句话是常见的，而只有人能说「这确实是我的经历」。
    op.execute(
        """
        CREATE TABLE knowledge_items (
            id                 uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id       uuid NOT NULL,
            asset_id           uuid NOT NULL,
            kind               text NOT NULL,
            title              text,
            body               text NOT NULL,
            confidence         numeric(4,3) NOT NULL DEFAULT 1.0,
            confirmed_by_user  boolean NOT NULL DEFAULT false,
            visibility         text NOT NULL DEFAULT 'PRIVATE',
            valid_from         date,
            valid_to           date,
            created_at         timestamptz NOT NULL DEFAULT now(),
            updated_at         timestamptz NOT NULL DEFAULT now(),

            CONSTRAINT knowledge_items_workspace_id_fkey
                FOREIGN KEY (workspace_id) REFERENCES workspaces (id) ON DELETE CASCADE,
            CONSTRAINT knowledge_items_asset_id_fkey
                FOREIGN KEY (asset_id) REFERENCES knowledge_assets (id) ON DELETE CASCADE,
            CONSTRAINT knowledge_items_kind_check
                CHECK (kind IN ('EXPERIENCE', 'KNOWLEDGE', 'OPINION', 'CASE', 'PRODUCT', 'BRAND')),
            CONSTRAINT knowledge_items_visibility_check
                CHECK (visibility IN ('PRIVATE', 'WORKSPACE', 'PUBLIC')),
            CONSTRAINT knowledge_items_confidence_check
                CHECK (confidence >= 0 AND confidence <= 1)
        )
        """
    )
    op.execute(
        "COMMENT ON TABLE knowledge_items IS "
        "'What was read out of an asset: one experience, opinion, case... AI output is "
        "unconfirmed until a human says so.'"
    )
    op.execute(
        "COMMENT ON COLUMN knowledge_items.kind IS "
        "'EXPERIENCE / KNOWLEDGE / OPINION / CASE / PRODUCT / BRAND. Filtering by kind "
        "is how the prompt builder picks what is relevant to a piece.'"
    )
    op.execute(
        "COMMENT ON COLUMN knowledge_items.confirmed_by_user IS "
        "'Only a human can promote an item to fact. Nothing in the worker sets this.'"
    )
    op.execute(
        """
        CREATE TRIGGER trg_knowledge_items_updated_at
        BEFORE UPDATE ON knowledge_items
        FOR EACH ROW EXECUTE FUNCTION set_updated_at()
        """
    )
    op.execute(
        "CREATE INDEX idx_knowledge_items_workspace_kind "
        "ON knowledge_items (workspace_id, kind)"
    )
    op.execute("CREATE INDEX idx_knowledge_items_asset ON knowledge_items (asset_id)")

    # ==============================================================
    # 3. 切片（W4 写入）
    # ==============================================================
    # tsv 用 generated column 而不是触发器：PG 12+ 原生支持，少一套「忘了更新」
    # 的故障模式。'simple' 与 external_events.search_vector 一致 —— 中文用
    # simple 比 english 正确（不词干化，也不会把中文当英文处理）。
    op.execute(
        """
        CREATE TABLE knowledge_chunks (
            id           uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id uuid NOT NULL,
            item_id      uuid NOT NULL,
            asset_id     uuid NOT NULL,
            seq          integer NOT NULL,
            content      text NOT NULL,
            token_count  integer NOT NULL,
            embedding    vector(1024) NOT NULL,
            tsv          tsvector GENERATED ALWAYS AS (to_tsvector('simple', content)) STORED,
            created_at   timestamptz NOT NULL DEFAULT now(),

            CONSTRAINT knowledge_chunks_workspace_id_fkey
                FOREIGN KEY (workspace_id) REFERENCES workspaces (id) ON DELETE CASCADE,
            CONSTRAINT knowledge_chunks_item_id_fkey
                FOREIGN KEY (item_id) REFERENCES knowledge_items (id) ON DELETE CASCADE,
            CONSTRAINT knowledge_chunks_asset_id_fkey
                FOREIGN KEY (asset_id) REFERENCES knowledge_assets (id) ON DELETE CASCADE,
            CONSTRAINT knowledge_chunks_item_id_seq_key UNIQUE (item_id, seq)
        )
        """
    )
    op.execute(
        "COMMENT ON TABLE knowledge_chunks IS "
        "'Retrieval unit. One item split into seq-ordered pieces, each with a 1024-dim "
        "embedding and a generated tsvector.'"
    )
    op.execute(
        "COMMENT ON COLUMN knowledge_chunks.tsv IS "
        "'Generated, not trigger-maintained: no path exists where content changes and "
        "tsv does not.'"
    )
    op.execute(
        "CREATE INDEX knowledge_chunks_vec_idx ON knowledge_chunks "
        "USING hnsw (embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64)"
    )
    op.execute("CREATE INDEX knowledge_chunks_tsv_idx ON knowledge_chunks USING gin (tsv)")
    op.execute(
        "CREATE INDEX idx_knowledge_chunks_workspace ON knowledge_chunks (workspace_id)"
    )

    # ==============================================================
    # 4. RLS
    # ==============================================================
    for table in ("knowledge_assets", "knowledge_items", "knowledge_chunks"):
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

    # ==============================================================
    # 5. 授权
    # ==============================================================
    # app_role.sql 的 ALTER DEFAULT PRIVILEGES 会给新表自动加上 S/I/U/D，
    # worker_role.sql 则逐表列 —— 两边都覆盖不到「新表权限要更窄」这件事，
    # 所以这里显式写一遍，并在 app_role.sql 补幂等段（两个脚本谁先跑不确定）。
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_app') THEN
                -- 用户资产：能传、能删、能改可见性。
                GRANT SELECT, INSERT, UPDATE, DELETE ON knowledge_assets TO xing_app;
                GRANT SELECT, INSERT, UPDATE, DELETE ON knowledge_items  TO xing_app;
                -- 切片是 worker 的产物，应用侧只读 + 随资产删除时级联。
                -- 给 INSERT 只会让「谁写的向量」多一个来源。
                GRANT SELECT, DELETE ON knowledge_chunks TO xing_app;
                REVOKE INSERT, UPDATE, TRUNCATE ON knowledge_chunks FROM xing_app;
            END IF;

            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker') THEN
                -- 解析要回填 status / char_count / sha256，但绝不删用户文件。
                GRANT SELECT, INSERT, UPDATE ON knowledge_assets TO xing_worker;
                REVOKE DELETE, TRUNCATE ON knowledge_assets FROM xing_worker;
                -- 重解析要能先清掉自己上次写坏的条目：DELETE 在这里是幂等性的前提，
                -- 不是「让机器删用户的东西」—— 条目是 worker 自己写的。
                GRANT SELECT, INSERT, UPDATE, DELETE ON knowledge_items TO xing_worker;
                GRANT SELECT, INSERT, UPDATE, DELETE ON knowledge_chunks TO xing_worker;
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS knowledge_chunks CASCADE")
    op.execute("DROP TABLE IF EXISTS knowledge_items CASCADE")
    op.execute("DROP TRIGGER IF EXISTS trg_knowledge_assets_updated_at ON knowledge_assets")
    op.execute("DROP TABLE IF EXISTS knowledge_assets CASCADE")
