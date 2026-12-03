"""query_records：一次用户意图的查询台账

Revision ID: 0023_query_records
Revises: 0022_status_three
Create Date: 2026-12-03

## 这张表是干什么的

把「问过什么」变成可复用的资产：记录意图、查询范围、实际执行计划、命中的分块、
以及那份结果成立时的数据快照。第一期**只写不读** —— 没有短路、没有复用，
写入本身就是为了先拿到数据，再谈 L1/L2 是否值得做（见 ``docs/QUERY_LAYER_DESIGN.md``
§9 的 V1/V2）。

## 与设计文档的一处有意偏差：快照多两个键

设计 §7.1 的快照是 ``{max_updated_at, chunk_count, archived_count, scope_hash}``，
只覆盖 ``contents`` / ``content_chunks``。但 WORKSPACE 范围的 ASK 同时检索
``knowledge_chunks``，如果知识库改了而快照不变，将来开启复用就会**假命中** ——
返回一段数据状态已经变了的结果，而且不会报错。

所以实现里额外写 ``knowledge_max_updated_at`` / ``knowledge_chunk_count``。
JSONB 加键不需要改表结构，也不影响现有判定函数（它只比对约定的键）；
在启用复用之前，这只是两列多存的数字，启用之后它是正确性的前提。

## 为什么 hits 不建子表

只需要「按次整取」，不需要「某分块被引用过多少次」。后者是离线统计表的活，
放在热路径上维护明细只会让写入变重。见 §4.2 取舍二。

## 索引

三条 B-tree 对应三种读法：按时间翻台账、按 hash 找同一意图、按意图类型统计。
第四条 GIN trigram 是给 L2 的近似匹配用的 —— 中文按字符三元组切分，
``similarity(intent_norm, $1) > 0.55``。第一期不建向量索引：加一列 1024 维
等于每次写入多一次 embedding 调用，成本比它要省的那次还高。
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0023_query_records"
down_revision: str | None = "0022_status_three"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # pg_trgm 在 v01_schema 里就装了（第 22 行），这里只是把依赖写明确：
    # 单独对空库跑这条迁移时，缺扩展会在建 GIN 索引时才报错，那时错误
    # 指向的是索引而不是扩展，不好查。
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")

    op.execute(
        """
        CREATE TABLE query_records (
            id              uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id    uuid NOT NULL
                            REFERENCES workspaces(id) ON DELETE CASCADE,

            -- 谁发起的：ASK 会话 / 搜索接口 / 写作 / 创意
            origin_type     text NOT NULL,
            origin_id       uuid,
            actor_id        uuid REFERENCES users(id) ON DELETE SET NULL,

            -- 意图：原话 + 归一化 + 哈希
            intent_kind     text NOT NULL,
            intent_text     text NOT NULL,
            intent_norm     text NOT NULL,
            intent_hash     text NOT NULL,

            -- 查询范围与执行计划
            scope           jsonb NOT NULL DEFAULT '{}'::jsonb,
            plan            jsonb NOT NULL DEFAULT '{}'::jsonb,

            -- 结果
            hits            jsonb NOT NULL DEFAULT '[]'::jsonb,
            hit_count       smallint NOT NULL DEFAULT 0,

            -- 失效依据：这份结果在什么数据状态下成立
            snapshot        jsonb NOT NULL DEFAULT '{}'::jsonb,

            -- 结局与复用
            outcome         text NOT NULL,
            reuse_of        uuid REFERENCES query_records(id) ON DELETE SET NULL,

            -- 成本
            latency_ms      integer NOT NULL DEFAULT 0,
            embed_ms        integer,
            cost_usd        numeric(8,6),

            created_at      timestamptz NOT NULL DEFAULT now(),

            CONSTRAINT query_records_intent_kind_check
                CHECK (intent_kind IN ('LOOKUP','SYNTHESIZE','COMPARE','VERIFY','DRAFT_INPUT')),
            CONSTRAINT query_records_outcome_check
                CHECK (outcome IN ('HIT','EMPTY','REUSED','SAVED_AS_ASSET','ABANDONED')),
            CONSTRAINT query_records_origin_type_check
                CHECK (origin_type IN ('ASK','SEARCH','DRAFT','CREATIVE')),
            -- 「复用自某条」与「结局是复用」必须同时成立，否则统计会把
            -- 一条新查询算成复用，复用率这个数字从此不可信。
            CONSTRAINT query_records_reuse_check
                CHECK (reuse_of IS NULL OR outcome = 'REUSED'),
            -- 应用层把 hits 当列表处理；不是 array 的话在 Python 侧会直接抛
            -- TypeError，而那是最难定位的一类故障 —— 在写入口拦住。
            CONSTRAINT query_records_hits_array_check
                CHECK (jsonb_typeof(hits) = 'array')
        )
        """
    )

    op.execute(
        "CREATE INDEX idx_query_records_ws_created "
        "ON query_records (workspace_id, created_at DESC)"
    )
    op.execute(
        "CREATE INDEX idx_query_records_ws_hash "
        "ON query_records (workspace_id, intent_hash, created_at DESC)"
    )
    op.execute(
        "CREATE INDEX idx_query_records_ws_kind "
        "ON query_records (workspace_id, intent_kind, created_at DESC)"
    )
    # L2 的近似匹配走 trigram。表达式索引不是普通列索引，SQLAlchemy 的
    # Index() 表达不了 gin_trgm_ops，只能手写。
    op.execute(
        "CREATE INDEX idx_query_records_ws_trgm "
        "ON query_records USING gin (intent_norm gin_trgm_ops)"
    )

    # ---------------------------------------------------------------
    # RLS：与存量表同一套函数，策略形状也照抄（见 v01_schema 第 25 节）
    # ---------------------------------------------------------------
    op.execute("ALTER TABLE query_records ENABLE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY query_records_workspace_policy
        ON query_records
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
        "COMMENT ON TABLE query_records IS "
        "'One row per user intent: who asked what, in which scope, with which plan, "
        "which chunks came back, and the data snapshot that made that result valid. "
        "Written on every query, read only when reuse is enabled.'"
    )

    # ---------------------------------------------------------------
    # 授权：台账只增不改，唯一例外是 outcome
    # ---------------------------------------------------------------
    # 把「不许改」写进权限，而不是只写在注释里。列级 UPDATE 就是这条约束的
    # 物理形态：将来有人想「顺手修一条台账」，数据库会先拒绝他。
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_app') THEN
                GRANT SELECT, INSERT ON query_records TO xing_app;
                GRANT UPDATE (outcome) ON query_records TO xing_app;
                REVOKE DELETE, TRUNCATE ON query_records FROM xing_app;
            END IF;

            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker') THEN
                -- 后台只读：统计重复率、归档空结果。写台账的永远是请求路径。
                GRANT SELECT ON query_records TO xing_worker;
                REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON query_records FROM xing_worker;
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    """整表删除。

    没有数据迁移：这张表是「从今天开始攒」的台账，降级意味着放弃这段积累，
    而不是把数据搬去别处。真要保留，先 ``\\copy`` 出来。
    """
    op.execute("DROP TABLE IF EXISTS query_records")
    # 扩展不删：v01_schema 在用，而且可能有别的索引依赖它。
