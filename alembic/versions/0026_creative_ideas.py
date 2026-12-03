"""创意下注：从信号里长出「下一篇写什么」的那张表。

## 为什么 ``basis`` 和 ``rank`` 不在 PRD 的字段表里

PRD §10.2 给了 ``creative_ideas`` 的 13 个内容字段，但没给这两个。它们是
2.6a 那条验收标准（``TENSION > GAP > THEME``）能落地的前提：

1. **``basis``**：这条创意站在哪几条信号上。没有它，「这个创意来自矛盾还是
   来自主题」只能靠界面上的措辞猜，而 2.6a 要求抽检「复述标题的比例 = 0」，
   抽检时必须能一眼看出每条创意的主张从哪来。
   **由引文反推，不由模型自报** —— 让模型声明来源，等于让它给自己的权重打分。

2. **``rank``**：按出题权重排出的位次，落库而不是每次现算。排序规则如果只活在
   查询里，换一个接口就会换一个顺序，「TENSION 优先」在界面上就不成立了。

## 为什么自己不建 ``creative_briefs`` / ``creative_feedback``

它们是 W5（采纳 → 简报 → 初稿）的产物。W4 只有「出题」，此时建表等于建两张
没有写入方的空表，还会把 S3 的迁移编号往后挤一次。0027 留给它们，0028 之后
再排 ``variant_group``。

## 分数

``fit_score`` / ``novelty_score`` 由系统确定性算出（来源数加权、与旧作的向量
距离），``risk_score`` / ``effort_score`` 是模型估计的排序参考。两者混在一张表里
但口径不同，各自的来历写在 ``creative/ideas.py`` 的模块注释里。

## 为什么用原生 SQL 建表

``op.create_table`` 会把 ``Base.metadata`` 的命名约定再套一遍（``<table>_x_check``
变成 ``ck_<table>_<table>_x_check``）；这库里 0023 之后全是原生 DDL，混着写会
让约束名出现两套风格，排查时得先猜是哪个迁移建的。
"""

from alembic import op

revision = "0026_creative_ideas"
down_revision = "0025_creative_session"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE creative_ideas (
            id                  uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id        uuid NOT NULL
                                REFERENCES workspaces(id) ON DELETE CASCADE,
            session_id          uuid NOT NULL
                                REFERENCES creative_sessions(id) ON DELETE CASCADE,

            idea_type           text NOT NULL,
            -- 按出题权重排出的位次，1 是最该写的那条
            rank                smallint NOT NULL,

            title               text NOT NULL,
            one_liner           text NOT NULL,
            thesis              text NOT NULL,
            angle               text NOT NULL,
            why_now             text NOT NULL,
            -- 必须引用「你在哪篇里说过什么」，泛泛而谈会在入库前被丢弃
            why_you             text NOT NULL,
            audience            text NOT NULL,
            format              text NOT NULL,
            -- [{signal_id, asset_id, asset_version, quote}]，至少一条
            evidence_refs       jsonb NOT NULL,
            -- 由 evidence_refs 反推的资产清单（N-N 关系的那一侧）
            source_asset_ids    jsonb NOT NULL DEFAULT '[]'::jsonb,
            -- {"missing": "..."}；材料够写时为空
            asset_gap           jsonb,
            differentiation     text NOT NULL,
            risk                text NOT NULL,
            first_step          text NOT NULL,

            -- 系统算的：来源数加权 / 与旧作的向量距离
            fit_score           smallint NOT NULL,
            novelty_score       smallint NOT NULL,
            -- 模型估的：排序参考，不参与任何机械门槛
            risk_score          smallint NOT NULL,
            effort_score        smallint NOT NULL,

            -- {"signal_ids": [...], "types": [...]}，由引文反推
            basis               jsonb NOT NULL DEFAULT '{}'::jsonb,
            -- 用于会话内 / 跨会话去重；比的是 title + thesis
            embedding           vector(1024) NOT NULL,

            status              text NOT NULL DEFAULT 'PROPOSED',
            created_at          timestamptz NOT NULL DEFAULT now(),
            updated_at          timestamptz NOT NULL DEFAULT now(),

            CONSTRAINT creative_ideas_type_check
                CHECK (idea_type IN ('TOPIC','ANGLE','COMBINE','CONTRAST',
                                     'FORMAT','REVIVE','AUDIENCE')),
            CONSTRAINT creative_ideas_status_check
                CHECK (status IN ('PROPOSED','SELECTED','REJECTED','ARCHIVED')),
            -- 四个分数都在 0-100。超出范围的分数会让排序变成「谁溢出谁靠前」
            CONSTRAINT creative_ideas_score_check
                CHECK (fit_score BETWEEN 0 AND 100
                       AND novelty_score BETWEEN 0 AND 100
                       AND risk_score BETWEEN 0 AND 100
                       AND effort_score BETWEEN 0 AND 100),
            -- 没有引文的创意就是一句空话，进库只会污染创意板
            CONSTRAINT creative_ideas_evidence_check
                CHECK (jsonb_typeof(evidence_refs) = 'array'
                       AND jsonb_array_length(evidence_refs) >= 1),
            CONSTRAINT creative_ideas_sources_check
                CHECK (jsonb_typeof(source_asset_ids) = 'array'
                       AND jsonb_array_length(source_asset_ids) >= 1),
            -- 「字段缺一不入库」落在库里，不只落在代码里
            CONSTRAINT creative_ideas_text_check
                CHECK (length(btrim(title)) > 0
                       AND length(btrim(one_liner)) > 0
                       AND length(btrim(thesis)) > 0
                       AND length(btrim(angle)) > 0
                       AND length(btrim(why_now)) > 0
                       AND length(btrim(why_you)) > 0
                       AND length(btrim(audience)) > 0
                       AND length(btrim(format)) > 0
                       AND length(btrim(differentiation)) > 0
                       AND length(btrim(risk)) > 0
                       AND length(btrim(first_step)) > 0)
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_creative_ideas_session_status "
        "ON creative_ideas (session_id, status, rank)"
    )
    op.execute(
        "CREATE INDEX idx_creative_ideas_workspace_created "
        "ON creative_ideas (workspace_id, created_at DESC)"
    )
    # 跨会话去重：90 天内「和这条像不像」是按向量查的，B-tree 帮不上忙
    op.execute(
        "CREATE INDEX idx_creative_ideas_embedding "
        "ON creative_ideas USING hnsw (embedding vector_cosine_ops) "
        "WITH (m = 16, ef_construction = 64)"
    )

    op.execute(
        "COMMENT ON TABLE creative_ideas IS "
        "'A creative bet: a judgement the author can write next, with the signal "
        "quotes behind it and a deterministic rank.'"
    )
    op.execute(
        "COMMENT ON COLUMN creative_ideas.basis IS "
        "'{signal_ids, types}, derived from evidence_refs rather than declared by the "
        "model: self-reported sourcing is self-graded weighting.'"
    )
    op.execute(
        "COMMENT ON COLUMN creative_ideas.embedding IS "
        "'Title + thesis. Used for same-idea detection within a session and across "
        "the last 90 days.'"
    )
    op.execute(
        "COMMENT ON COLUMN creative_ideas.rank IS "
        "'Position by signal weight (TENSION > GAP > ... > THEME), stored so the "
        "board cannot reorder itself per endpoint.'"
    )
    op.execute(
        "COMMENT ON COLUMN creative_ideas.evidence_refs IS "
        "'[{signal_id, asset_id, asset_version, quote}]. Every quote must equal an "
        "evidence quote of the cited signal.'"
    )
    op.execute(
        "COMMENT ON COLUMN creative_ideas.source_asset_ids IS "
        "'Derived from evidence_refs: assets named without a quote do not count.'"
    )

    # ---------------------------------------------------------------
    # RLS：与存量表同一套函数
    # ---------------------------------------------------------------
    op.execute("ALTER TABLE creative_ideas ENABLE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY creative_ideas_workspace_policy
        ON creative_ideas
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
                -- 应用侧要能改 status（W5 的采纳/拒绝），也要能重新生成时删旧行
                GRANT SELECT, INSERT, UPDATE, DELETE ON creative_ideas TO xing_app;
            END IF;

            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker') THEN
                GRANT SELECT, INSERT, UPDATE, DELETE ON creative_ideas TO xing_worker;
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    """整表删除。创意是派生数据：信号还在，重跑就能再出一批。"""
    op.execute("DROP TABLE IF EXISTS creative_ideas")
