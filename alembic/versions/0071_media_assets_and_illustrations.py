"""配图素材库与配图槽位。

三张表：

``media_assets``
    本地素材库。所有来源（上传 / Pexels / Tavily / AI）最终都落这里；
    图片字节在 MinIO，DB 只存 key 与元数据。

``illustration_slots``
    成稿的配图位置。内文槽位锚定到 ``content_version_id + segment_index +
    segment_hash``；正文改版后 hash 不匹配就标 STALE，不静默错位。

``illustration_candidates``
    槽位候选图，引用素材库。候选不存字节，避免同一张图在多个槽位重复存。

为什么素材库与配图分表：素材库是「图本身」，可以被多篇文章复用；配图是
「这篇文章把这个图放在哪」，生命周期跟版本走。混成一张表会让「换一张图」
变成改素材库，复用关系立刻乱掉。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0071_media_illustrations"
down_revision: str | None = "0070_lead_verdict_clue_index"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE media_assets (
            id                  uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id        uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
            kind                text NOT NULL DEFAULT 'IMAGE',
            provider            text NOT NULL DEFAULT 'upload',
            external_id         text,
            storage_key         text NOT NULL,
            thumb_key           text,
            mime                text NOT NULL,
            width               integer NOT NULL,
            height              integer NOT NULL,
            bytes               bigint NOT NULL,
            sha256              text NOT NULL,
            phash               text,
            source_type         text NOT NULL,
            source_url          text,
            source_page_url     text,
            source_domain       text,
            source_title        text,
            author              text,
            license_type        text NOT NULL DEFAULT 'UNKNOWN',
            license_url         text,
            attribution_text    text,
            caption             text,
            caption_tokens      text,
            alt_text            text,
            tags                text[] NOT NULL DEFAULT '{}'::text[],
            caption_embedding   vector(1024),
            caption_tsv         tsvector GENERATED ALWAYS AS (
                to_tsvector('simple', coalesce(caption_tokens, caption, ''))
            ) STORED,
            ai_generated        boolean NOT NULL DEFAULT false,
            safety_status       text NOT NULL DEFAULT 'UNKNOWN',
            text_in_image       boolean NOT NULL DEFAULT false,
            watermark           boolean NOT NULL DEFAULT false,
            created_by          uuid REFERENCES users(id) ON DELETE SET NULL,
            created_at          timestamptz NOT NULL DEFAULT now(),
            deleted_at          timestamptz,
            CONSTRAINT media_assets_kind_check CHECK (kind IN ('IMAGE')),
            CONSTRAINT media_assets_source_check
                CHECK (source_type IN ('UPLOAD','WEB','AI','IMPORT')),
            CONSTRAINT media_assets_license_check
                CHECK (license_type IN (
                    'OWNED','PUBLIC_DOMAIN','CC0','CC_BY','CC_BY_SA',
                    'LICENSE_FREE','EDITORIAL_USE','UNKNOWN','ALL_RIGHTS_RESERVED'
                )),
            CONSTRAINT media_assets_safety_check
                CHECK (safety_status IN ('UNKNOWN','PASS','REVIEW','BLOCK'))
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX media_assets_sha ON media_assets (workspace_id, sha256) "
        "WHERE deleted_at IS NULL"
    )
    op.execute("CREATE INDEX media_assets_tags ON media_assets USING gin (tags)")
    op.execute(
        "CREATE INDEX media_assets_caption_tsv ON media_assets USING gin (caption_tsv)"
    )
    op.execute(
        "CREATE INDEX media_assets_embedding ON media_assets USING hnsw "
        "(caption_embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64)"
    )
    op.execute(
        "CREATE INDEX media_assets_provider_external "
        "ON media_assets (provider, external_id)"
    )
    op.execute(
        "CREATE INDEX media_assets_workspace_created "
        "ON media_assets (workspace_id, created_at DESC)"
    )

    op.execute(
        """
        CREATE TABLE illustration_slots (
            id                    uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id          uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
            content_id            uuid NOT NULL REFERENCES contents(id) ON DELETE CASCADE,
            content_version_id    uuid NOT NULL REFERENCES content_versions(id) ON DELETE CASCADE,
            plan_id               uuid NOT NULL,
            slot_key              text NOT NULL,
            role                  text NOT NULL,
            anchor_segment_index  integer,
            anchor_segment_hash   text,
            sort_order            integer NOT NULL DEFAULT 0,
            purpose               text NOT NULL,
            visual_brief          text NOT NULL,
            search_queries        jsonb NOT NULL DEFAULT '[]'::jsonb,
            source_preference     text NOT NULL DEFAULT 'AUTO',
            style_key             text NOT NULL DEFAULT 'editorial_film',
            aspect_ratio          text NOT NULL DEFAULT '16:9',
            status                text NOT NULL DEFAULT 'PLANNED',
            selected_candidate_id uuid,
            created_by            uuid REFERENCES users(id) ON DELETE SET NULL,
            created_at            timestamptz NOT NULL DEFAULT now(),
            updated_at            timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT illustration_slots_role_check
                CHECK (role IN ('COVER','INLINE')),
            CONSTRAINT illustration_slots_status_check
                CHECK (status IN (
                    'PLANNED','RUNNING','CANDIDATES_READY','SELECTED',
                    'STALE','SKIPPED','FAILED'
                )),
            CONSTRAINT illustration_slots_anchor_check
                CHECK (
                    (role = 'COVER' AND anchor_segment_index IS NULL
                     AND anchor_segment_hash IS NULL)
                    OR
                    (role = 'INLINE' AND anchor_segment_index IS NOT NULL
                     AND anchor_segment_hash IS NOT NULL)
                ),
            CONSTRAINT illustration_slots_plan_key
                UNIQUE (content_id, content_version_id, plan_id, slot_key)
        )
        """
    )
    op.execute(
        "CREATE INDEX illustration_slots_content_status "
        "ON illustration_slots (content_id, status)"
    )
    op.execute(
        "CREATE INDEX illustration_slots_version_order "
        "ON illustration_slots (content_version_id, sort_order)"
    )

    op.execute(
        """
        CREATE TABLE illustration_candidates (
            id              uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id    uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
            slot_id         uuid NOT NULL REFERENCES illustration_slots(id) ON DELETE CASCADE,
            media_asset_id  uuid NOT NULL REFERENCES media_assets(id) ON DELETE CASCADE,
            source_type     text NOT NULL,
            score           numeric(5,4) NOT NULL DEFAULT 0,
            reason          text NOT NULL,
            rank            integer NOT NULL DEFAULT 0,
            status          text NOT NULL DEFAULT 'CANDIDATE',
            agent_step      integer,
            created_at      timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT illustration_candidates_source_check
                CHECK (source_type IN ('LIBRARY','WEB','AI')),
            CONSTRAINT illustration_candidates_status_check
                CHECK (status IN ('CANDIDATE','SELECTED','REJECTED','FAILED')),
            CONSTRAINT illustration_candidates_slot_asset_key
                UNIQUE (slot_id, media_asset_id)
        )
        """
    )
    op.execute(
        "CREATE INDEX illustration_candidates_slot_rank "
        "ON illustration_candidates (slot_id, status, rank)"
    )

    # 应用角色与 worker 都需要读写；RLS 再按 workspace 收口。
    op.execute(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON media_assets TO xing_app"
    )
    op.execute(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON illustration_slots TO xing_app"
    )
    op.execute(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON illustration_candidates TO xing_app"
    )
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker') THEN
                EXECUTE 'GRANT SELECT, INSERT, UPDATE, DELETE ON media_assets TO xing_worker';
                EXECUTE 'GRANT SELECT, INSERT, UPDATE, DELETE ON illustration_slots TO xing_worker';
                EXECUTE 'GRANT SELECT, INSERT, UPDATE, DELETE ON illustration_candidates '
                        'TO xing_worker';
            END IF;
        END
        $$;
        """
    )

    for table in ("media_assets", "illustration_slots", "illustration_candidates"):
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
    op.execute("DROP TABLE IF EXISTS illustration_candidates")
    op.execute("DROP TABLE IF EXISTS illustration_slots")
    op.execute("DROP TABLE IF EXISTS media_assets")

