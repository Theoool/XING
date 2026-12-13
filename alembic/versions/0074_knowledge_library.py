"""知识库分区与调用记账（K3 / K4 的地基）。

四件事，都是「加列或加表」，不动已有语义：

``knowledge_items.library``
    INBOX / OPINION / MATERIAL / FACT。六库里的「素材库」「观点库」不是两张
    表，是同一条原子换一个分区 —— 原子的形状一样（一句话 + 来源），只是用途
    不同。分表会让「这条素材能不能当观点用」变成搬家。

``knowledge_items.pillar_id``
    属于哪个栏目。栏目是 ``ip_content_pillars``，选题与稿件都指向它；素材不
    指过去，「这个栏目下有什么存货」就永远要靠语义猜。

``knowledge_items.granularity``
    ATOM / PASSAGE / DOCUMENT。导入的一整份 PDF 现在只落一条 item，正文就是
    全文；不标 granularity，后面按「原子」统计调用率时它会被当成一条原子，
    把分母和分子一起撑坏。

``source_grade`` + ``source_rank``
    ``source_grade`` 是「哪类来源」，``source_rank`` 是它的数值投影。
    必须投影：字典序 ``AUTHORITY < EXPERIENCE < MEDIA < PRIMARY < RUMOR``，
    直接写 ``source_grade <= 'MEDIA'`` 会把一手资料排除掉 —— 最可信的来源
    永远搜不到，而且不报错。生成列保证两者不会漂移。

``knowledge_item_tags``
    主题标签。复用六维受控词表（``content_tags``），不新建自由标签。

``knowledge_usage_daily``
    RETRIEVED / INJECTED / CITED 三档日聚合。「不看存了多少、看调用率」这句
    话，在任何计数落库之前只是一个口号。低频高价值的 ACCEPTED / REJECTED
    单独留表（P2），因为它需要人动作，混进日聚合会把「有人看过」和「有人
    点过」压成同一个数字。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0074_knowledge_library"
down_revision: str | None = "0073_slot_search_brief"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # --- K3-1 分区：加列，不建表 -------------------------------------------
    op.execute(
        "ALTER TABLE knowledge_items "
        "ADD COLUMN library text NOT NULL DEFAULT 'MATERIAL', "
        "ADD COLUMN pillar_id uuid, "
        "ADD COLUMN granularity text NOT NULL DEFAULT 'ATOM', "
        "ADD COLUMN source_grade text, "
        "ADD COLUMN rights text NOT NULL DEFAULT 'OWNED'"
    )
    # 生成列而不是触发器 / 应用侧写入：写错一次就永久错，而排序过滤全靠它。
    op.execute(
        "ALTER TABLE knowledge_items "
        "ADD COLUMN source_rank smallint GENERATED ALWAYS AS ("
        "  CASE source_grade"
        "    WHEN 'PRIMARY' THEN 1 WHEN 'AUTHORITY' THEN 2 WHEN 'MEDIA' THEN 3"
        "    WHEN 'EXPERIENCE' THEN 4 WHEN 'RUMOR' THEN 5"
        "  END"
        ") STORED"
    )
    op.execute(
        "ALTER TABLE knowledge_items "
        "ADD CONSTRAINT knowledge_items_pillar_id_fkey "
        "FOREIGN KEY (pillar_id) REFERENCES ip_content_pillars(id) ON DELETE SET NULL, "
        "ADD CONSTRAINT knowledge_items_library_check "
        "CHECK (library IN ('INBOX','OPINION','MATERIAL','FACT')), "
        "ADD CONSTRAINT knowledge_items_granularity_check "
        "CHECK (granularity IN ('ATOM','PASSAGE','DOCUMENT')), "
        "ADD CONSTRAINT knowledge_items_source_grade_check "
        "CHECK (source_grade IS NULL OR source_grade IN "
        "('PRIMARY','AUTHORITY','MEDIA','EXPERIENCE','RUMOR')), "
        "ADD CONSTRAINT knowledge_items_rights_check "
        "CHECK (rights IN ('OWNED','LICENSED','PUBLIC_DOMAIN','UNKNOWN'))"
    )

    # 回填口径（与 layers-v3 §17 一致）：自己写的稿子里抽出的原子是素材；
    # 观点原子进观点库；其余（导入的资料）进 INBOX 等人归类。
    # 不猜 FACT —— 那是人的判断，不是迁移能替人做的。
    op.execute("UPDATE knowledge_items SET library = 'OPINION' WHERE kind = 'OPINION'")
    op.execute(
        "UPDATE knowledge_items SET library = 'MATERIAL' "
        "WHERE source_asset_id IS NOT NULL AND library <> 'OPINION'"
    )
    op.execute(
        "UPDATE knowledge_items SET library = 'INBOX' "
        "WHERE source_asset_id IS NULL AND kind <> 'OPINION'"
    )

    op.execute(
        "CREATE INDEX idx_knowledge_items_library "
        "ON knowledge_items (workspace_id, library)"
    )
    op.execute(
        "CREATE INDEX idx_knowledge_items_pillar "
        "ON knowledge_items (pillar_id) WHERE pillar_id IS NOT NULL"
    )
    # 来源等级过滤是检索的一个可选条件；不带条件的查询不该被这个索引拖慢。
    op.execute(
        "CREATE INDEX idx_knowledge_items_source_rank "
        "ON knowledge_items (workspace_id, source_rank) WHERE source_rank IS NOT NULL"
    )

    # --- K3-2 标签 ---------------------------------------------------------
    # ``workspace_id`` 是冗余列，但必须有：RLS 按它收口，按标签倒查素材也要
    # 先按租户过滤。靠 JOIN 回 knowledge_items 取租户，policy 会在每行上跑一次
    # 子查询。
    op.execute(
        """
        CREATE TABLE knowledge_item_tags (
            workspace_id uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
            item_id      uuid NOT NULL REFERENCES knowledge_items(id) ON DELETE CASCADE,
            tag_id       uuid NOT NULL REFERENCES content_tags(id) ON DELETE CASCADE,
            source       text NOT NULL DEFAULT 'HUMAN',
            confidence   numeric(4,3),
            created_at   timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT knowledge_item_tags_pkey PRIMARY KEY (item_id, tag_id),
            CONSTRAINT knowledge_item_tags_source_check
                CHECK (source IN ('AI','HUMAN')),
            CONSTRAINT knowledge_item_tags_confidence_check
                CHECK (confidence IS NULL OR (confidence >= 0 AND confidence <= 1))
        )
        """
    )
    op.execute(
        "CREATE INDEX knowledge_item_tags_workspace_tag "
        "ON knowledge_item_tags (workspace_id, tag_id)"
    )

    # --- K4 记账（日聚合；权威表） ------------------------------------------
    op.execute(
        """
        CREATE TABLE knowledge_usage_daily (
            workspace_id uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
            item_id      uuid NOT NULL REFERENCES knowledge_items(id) ON DELETE CASCADE,
            day          date NOT NULL,
            stage        text NOT NULL,
            hits         integer NOT NULL DEFAULT 0 CHECK (hits >= 0),
            CONSTRAINT knowledge_usage_daily_pkey
                PRIMARY KEY (workspace_id, item_id, day, stage),
            CONSTRAINT knowledge_usage_daily_stage_check
                CHECK (stage IN ('RETRIEVED','INJECTED','CITED'))
        )
        """
    )
    # 报表按「某天某档」扫，不按 item 扫；主键的前缀是 workspace_id + item_id，
    # 正好是反的。
    op.execute(
        "CREATE INDEX knowledge_usage_daily_day_stage "
        "ON knowledge_usage_daily (workspace_id, day, stage)"
    )

    # --- 注释：与 ORM 模型逐字一致（``alembic check`` 会比对） ---------------
    op.execute(
        "COMMENT ON COLUMN knowledge_items.library IS "
        "'INBOX / OPINION / MATERIAL / FACT. The six libraries are views over one "
        "atom table, not six tables: an atom is one sentence with a source and the "
        "library only says what it may be used for.'"
    )
    op.execute(
        "COMMENT ON COLUMN knowledge_items.pillar_id IS "
        "'Content pillar this atom belongs to. NULL = not filed yet.'"
    )
    op.execute(
        "COMMENT ON COLUMN knowledge_items.granularity IS "
        "'ATOM / PASSAGE / DOCUMENT. A whole imported PDF is one item whose body is "
        "the full text; calling it an atom inflates every usage ratio.'"
    )
    op.execute(
        "COMMENT ON COLUMN knowledge_items.source_grade IS "
        "'PRIMARY / AUTHORITY / MEDIA / EXPERIENCE / RUMOR. NULL = unknown.'"
    )
    op.execute(
        "COMMENT ON COLUMN knowledge_items.source_rank IS "
        "'Numeric projection of source_grade. Generated, never drifts.'"
    )
    op.execute(
        "COMMENT ON COLUMN knowledge_items.rights IS "
        "'OWNED / LICENSED / PUBLIC_DOMAIN / UNKNOWN.'"
    )
    op.execute(
        "COMMENT ON TABLE knowledge_item_tags IS "
        "'Atom → controlled tag. Same vocabulary as contents.'"
    )
    op.execute(
        "COMMENT ON TABLE knowledge_usage_daily IS "
        "'Per-day counters. The denominator of the ''usage rate'' metric is items "
        "older than 30 days that have an owner — never all items.'"
    )

    # --- 权限与 RLS -------------------------------------------------------
    op.execute(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON knowledge_item_tags TO xing_app"
    )
    op.execute(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON knowledge_usage_daily TO xing_app"
    )
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker') THEN
                EXECUTE 'GRANT SELECT, INSERT, UPDATE, DELETE ON knowledge_item_tags '
                        'TO xing_worker';
                EXECUTE 'GRANT SELECT, INSERT, UPDATE, DELETE ON knowledge_usage_daily '
                        'TO xing_worker';
            END IF;
        END
        $$;
        """
    )

    for table in ("knowledge_item_tags", "knowledge_usage_daily"):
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
    op.execute("DROP TABLE IF EXISTS knowledge_usage_daily")
    op.execute("DROP TABLE IF EXISTS knowledge_item_tags")
    op.execute("DROP INDEX IF EXISTS idx_knowledge_items_source_rank")
    op.execute("DROP INDEX IF EXISTS idx_knowledge_items_pillar")
    op.execute("DROP INDEX IF EXISTS idx_knowledge_items_library")
    op.execute(
        "ALTER TABLE knowledge_items "
        "DROP CONSTRAINT IF EXISTS knowledge_items_rights_check, "
        "DROP CONSTRAINT IF EXISTS knowledge_items_source_grade_check, "
        "DROP CONSTRAINT IF EXISTS knowledge_items_granularity_check, "
        "DROP CONSTRAINT IF EXISTS knowledge_items_library_check, "
        "DROP CONSTRAINT IF EXISTS knowledge_items_pillar_id_fkey"
    )
    op.execute(
        "ALTER TABLE knowledge_items "
        "DROP COLUMN IF EXISTS source_rank, "
        "DROP COLUMN IF EXISTS rights, "
        "DROP COLUMN IF EXISTS source_grade, "
        "DROP COLUMN IF EXISTS granularity, "
        "DROP COLUMN IF EXISTS pillar_id, "
        "DROP COLUMN IF EXISTS library"
    )
