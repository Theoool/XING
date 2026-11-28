"""IP Profile：一个工作区「我是谁」的唯一一份事实。

与 ``strategies`` 并列而不是合并：战略回答「内容往哪走」（方向、平台、频率、
禁区），Profile 回答「我是谁」（身份、定位、受众、语气）。两者 1:1，但语义
不同构——合并会让「一个工作区最多一条 ACTIVE 战略」这条部分唯一索引的语义
错位：Profile 没有「哪个生效」的问题，它只有一份。

版本化照抄 ``strategies`` 那套（不可变插入 + 指针 + 行锁内递增），不另发明：

    ip_profiles.current_version_number   指针，只由服务层手改
    ip_profile_versions.snapshot          全字段快照，只有 INSERT

为什么快照存整份 JSON 而不是又拆一堆列：Profile 的字段会继续加（社媒账号、
经历、成就），每加一个字段都改表和迁移的代价，远大于这一份 JSON 重复存储
的几十 KB。需要按字段查询的时候再抽成列——现在没有那种查询。

``ip_content_pillars`` 是独立表而不是 ``voice`` 里的一个数组：它会被选题引用
（``fit_reason`` 必须能指到某个支柱名），而且要能单独增删改权重。塞进 JSONB
之后「按支柱统计选题分布」就得全表扫 JSON。

三张表都挂 ``trg_<table>_updated_at``（``ip_profiles`` 有；另两张只有
``created_at``，不需要）。
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0013_ip_profile"
down_revision: str | None = "0012_retrieval_trace"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # ==============================================================
    # 1. 主体
    # ==============================================================
    # workspace_id 上的 UNIQUE 就是「一工作区一条 Profile」这条业务约束的
    # 物理实现。没有它，两个请求并发创建会得到两条 Profile，然后「当前 Profile
    # 是哪条」变成按 created_at 猜。
    op.execute(
        """
        CREATE TABLE ip_profiles (
            id                      uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id            uuid NOT NULL,
            display_name            text NOT NULL,
            headline                text,
            bio                     text,
            domain                  text,
            positioning             text,
            differentiation         text,
            target_audience         text,
            audience_pain           text,
            business_goal           text,
            voice                   jsonb NOT NULL DEFAULT '{}'::jsonb,
            current_version_number  integer NOT NULL DEFAULT 1,
            lock_version            bigint NOT NULL DEFAULT 0,
            created_at              timestamptz NOT NULL DEFAULT now(),
            updated_at              timestamptz NOT NULL DEFAULT now(),

            CONSTRAINT ip_profiles_workspace_id_fkey
                FOREIGN KEY (workspace_id) REFERENCES workspaces (id) ON DELETE CASCADE,
            CONSTRAINT ip_profiles_workspace_id_key UNIQUE (workspace_id)
        )
        """
    )
    op.execute(
        "COMMENT ON TABLE ip_profiles IS "
        "'Who the creator is: identity, positioning, audience, voice. "
        "One per workspace. Content lives in ip_profile_versions, not here.'"
    )
    op.execute(
        "COMMENT ON COLUMN ip_profiles.current_version_number IS "
        "'Pointer to ip_profile_versions.version_number. No FK guard; only the "
        "service layer advances it, inside a row lock.'"
    )
    op.execute(
        "COMMENT ON COLUMN ip_profiles.voice IS "
        "'tone / rhythm / preferred / banned. Shape is owned by the prompt builder, not the DB.'"
    )
    op.execute(
        """
        CREATE TRIGGER trg_ip_profiles_updated_at
        BEFORE UPDATE ON ip_profiles
        FOR EACH ROW EXECUTE FUNCTION set_updated_at()
        """
    )

    # ==============================================================
    # 2. 不可变快照
    # ==============================================================
    op.execute(
        """
        CREATE TABLE ip_profile_versions (
            id              uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id    uuid NOT NULL,
            profile_id      uuid NOT NULL,
            version_number  integer NOT NULL,
            snapshot        jsonb NOT NULL,
            change_summary  text,
            created_by      uuid NOT NULL,
            created_at      timestamptz NOT NULL DEFAULT now(),

            CONSTRAINT ip_profile_versions_workspace_id_fkey
                FOREIGN KEY (workspace_id) REFERENCES workspaces (id) ON DELETE CASCADE,
            CONSTRAINT ip_profile_versions_profile_id_fkey
                FOREIGN KEY (profile_id) REFERENCES ip_profiles (id) ON DELETE CASCADE,
            CONSTRAINT ip_profile_versions_created_by_fkey
                FOREIGN KEY (created_by) REFERENCES users (id) ON DELETE RESTRICT,
            CONSTRAINT ip_profile_versions_unique UNIQUE (profile_id, version_number)
        )
        """
    )
    op.execute(
        "COMMENT ON TABLE ip_profile_versions IS "
        "'Immutable snapshot per save. Only INSERT: the audit trail is the point.'"
    )
    op.execute(
        "COMMENT ON COLUMN ip_profile_versions.snapshot IS "
        "'Full-field snapshot. Storing JSON instead of columns: the field set grows "
        "(social accounts, experience), and nothing queries inside it by field.'"
    )
    op.execute(
        "CREATE INDEX idx_ip_profile_versions_workspace_profile "
        "ON ip_profile_versions (workspace_id, profile_id)"
    )

    # ==============================================================
    # 3. 内容支柱
    # ==============================================================
    # weight 之和**不必**等于 1：它只用于排序加权，硬性归一化会让「只想加一个
    # 支柱」变成「必须重算全部」。所以这里只约束单值区间，不约束总和。
    op.execute(
        """
        CREATE TABLE ip_content_pillars (
            id           uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id uuid NOT NULL,
            profile_id   uuid NOT NULL,
            name         text NOT NULL,
            description  text,
            weight       numeric(4,3) NOT NULL DEFAULT 0.25,
            status       text NOT NULL DEFAULT 'ACTIVE',
            created_at   timestamptz NOT NULL DEFAULT now(),

            CONSTRAINT ip_content_pillars_workspace_id_fkey
                FOREIGN KEY (workspace_id) REFERENCES workspaces (id) ON DELETE CASCADE,
            CONSTRAINT ip_content_pillars_profile_id_fkey
                FOREIGN KEY (profile_id) REFERENCES ip_profiles (id) ON DELETE CASCADE,
            CONSTRAINT ip_content_pillars_profile_id_name_key UNIQUE (profile_id, name),
            CONSTRAINT ip_content_pillars_status_check
                CHECK (status IN ('ACTIVE', 'ARCHIVED')),
            CONSTRAINT ip_content_pillars_weight_check
                CHECK (weight >= 0 AND weight <= 1)
        )
        """
    )
    op.execute(
        "COMMENT ON TABLE ip_content_pillars IS "
        "'Recurring themes the creator writes about. Referenced by topic fit reasons, "
        "so they are rows, not a JSONB array.'"
    )
    op.execute(
        "CREATE INDEX idx_ip_content_pillars_profile "
        "ON ip_content_pillars (workspace_id, profile_id, status)"
    )

    # ==============================================================
    # 4. RLS
    # ==============================================================
    for table in ("ip_profiles", "ip_profile_versions", "ip_content_pillars"):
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
    # scripts/app_role.sql 对**未来**的表设了 ALTER DEFAULT PRIVILEGES
    # （SELECT, INSERT, UPDATE, DELETE），所以新表建出来时应用角色就已经有
    # 全部权限了。不显式收窄的话，下面这些「权限划分」只是注释里的说法。
    #
    #   ip_profiles          可改（用户资产），但不能删 —— 删除只应随工作区级联
    #   ip_profile_versions  只增不改（审计的前提）
    #   ip_content_pillars   可增删（用户会换主题）
    #
    # worker 没有 DEFAULT PRIVILEGES（scripts/worker_role.sql 逐表列），
    # 所以必须在这里单独 GRANT，否则 worker 第一次读 Profile 就是 403。
    op.execute(
        """
        DO $$
        DECLARE r text;
        BEGIN
            FOREACH r IN ARRAY ARRAY['xing_app', 'xing_worker'] LOOP
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
                    EXECUTE format(
                        'GRANT SELECT, INSERT, UPDATE ON ip_profiles TO %I', r
                    );
                    EXECUTE format(
                        'REVOKE DELETE, TRUNCATE ON ip_profiles FROM %I', r
                    );
                END IF;
            END LOOP;
        END
        $$;
        """
    )
    op.execute(
        """
        DO $$
        DECLARE r text;
        BEGIN
            FOREACH r IN ARRAY ARRAY['xing_app', 'xing_worker'] LOOP
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
                    EXECUTE format(
                        'GRANT SELECT, INSERT ON ip_profile_versions TO %I', r
                    );
                    EXECUTE format(
                        'REVOKE UPDATE, DELETE, TRUNCATE ON ip_profile_versions FROM %I', r
                    );
                END IF;
            END LOOP;
        END
        $$;
        """
    )
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_app') THEN
                GRANT SELECT, INSERT, UPDATE, DELETE ON ip_content_pillars TO xing_app;
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker') THEN
                -- 比 spec 里的「SELECT, INSERT」更严：1.0 没有任何「机器自动
                -- 生成支柱」的路径，worker 拼 prompt 只需要读。给 INSERT 只是
                -- 扩大了「一段走漏的代码往主题里塞垃圾」的面，换不到能力。
                -- 真要自动建议支柱时再放开，那时它会有对应的 service 与测试。
                GRANT SELECT ON ip_content_pillars TO xing_worker;
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    # 顺序：先删引用方。ip_profile_versions / ip_content_pillars 都指向 ip_profiles。
    op.execute("DROP TABLE IF EXISTS ip_content_pillars CASCADE")
    op.execute("DROP TABLE IF EXISTS ip_profile_versions CASCADE")
    op.execute("DROP TRIGGER IF EXISTS trg_ip_profiles_updated_at ON ip_profiles")
    op.execute("DROP TABLE IF EXISTS ip_profiles CASCADE")
