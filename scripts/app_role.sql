-- 应用连接角色
--
-- 为什么必须单独建角色：
--   PostgreSQL 的 RLS 对超级用户和表 owner 一律不生效。
--   用 docker-compose 里的 POSTGRES_USER（= 超级用户 + 所有表 owner）连接，
--   前面那 16 条 policy 等于没写。应用必须换成这个角色。
--
-- 执行一次即可，可重复运行：
--   docker compose exec -T db psql -U xing -d xing -f - < scripts/app_role.sql
--
-- 生产环境请改掉下面的密码，并同步更新 .env 里的 DATABASE_URL。

\set ON_ERROR_STOP on

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_app') THEN
        CREATE ROLE xing_app
            LOGIN
            PASSWORD 'xing_app_dev_pwd'
            NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS;
        RAISE NOTICE 'role xing_app created';
    ELSE
        RAISE NOTICE 'role xing_app already exists';
    END IF;
END
$$;

DO $$
BEGIN
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO xing_app', current_database());
END
$$;

GRANT USAGE ON SCHEMA public, app TO xing_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO xing_app;

-- 没有这些 EXECUTE，所有带 RLS 的查询都会报
-- permission denied for function is_workspace_member
--
-- 不逐个列函数名：app schema 里以后还会加函数，漏一个就是一次线上故障。
DO $$
DECLARE
    fn record;
BEGIN
    FOR fn IN
        SELECT p.oid::regprocedure AS signature
          FROM pg_proc p
          JOIN pg_namespace n ON n.oid = p.pronamespace
         WHERE n.nspname = 'app'
    LOOP
        EXECUTE format('GRANT EXECUTE ON FUNCTION %s TO xing_app', fn.signature);
    END LOOP;
END
$$;

-- 以后新建的表/函数自动带上权限，省得每次迁移后补授权
ALTER DEFAULT PRIVILEGES IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO xing_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public
    GRANT EXECUTE ON FUNCTIONS TO xing_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA app
    GRANT EXECUTE ON FUNCTIONS TO xing_app;

-- 上面那条 ALL TABLES 是按「所有表都要能改」写的，但对**只增不改**的表
-- 它恰好把约束抹掉了。这个脚本是手动 bootstrap、可重复运行的，而迁移是
-- 另一个时机跑的：只要先跑过迁移再跑本脚本（开发环境里很常见），
-- 0012 里的 REVOKE 就会被这里的 GRANT 无声覆盖 —— append-only 退化成注释。
-- 所以在这里再收一次，让「谁都不能改轨迹」不依赖两个脚本的先后顺序。
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.tables
         WHERE table_schema = 'public' AND table_name = 'retrieval_traces'
    ) THEN
        REVOKE UPDATE, DELETE, TRUNCATE ON retrieval_traces FROM xing_app;
        RAISE NOTICE 'retrieval_traces: append-only 已强制（去掉 UPDATE/DELETE）';
    END IF;
END
$$;

-- IP Profile 也吃同一个亏，而且方向相反的两张表要分开处理：
--   ip_profile_versions 是历史，只该 INSERT；
--   ip_profiles 是当前值，可改但**不可删**（它只随工作区级联消失）。
-- 检查表是否存在而不是假设迁移已跑：这个脚本要在任意时刻可重复执行。
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.tables
         WHERE table_schema = 'public' AND table_name = 'ip_profile_versions'
    ) THEN
        REVOKE UPDATE, DELETE, TRUNCATE ON ip_profile_versions FROM xing_app;
        RAISE NOTICE 'ip_profile_versions: append-only 已强制（去掉 UPDATE/DELETE）';
    END IF;
    IF EXISTS (
        SELECT 1 FROM information_schema.tables
         WHERE table_schema = 'public' AND table_name = 'ip_profiles'
    ) THEN
        REVOKE DELETE, TRUNCATE ON ip_profiles FROM xing_app;
        RAISE NOTICE 'ip_profiles: 不可 DELETE（随工作区级联消失）';
    END IF;
END
$$;

-- 知识切片同理：向量是 worker 算的，应用侧只读（删资产时级联）。
-- 给 INSERT 只是让「谁写了这个向量」多一个可能的答案。
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.tables
         WHERE table_schema = 'public' AND table_name = 'knowledge_chunks'
    ) THEN
        REVOKE INSERT, UPDATE, TRUNCATE ON knowledge_chunks FROM xing_app;
        RAISE NOTICE 'knowledge_chunks: 只读（向量由 worker 写入）';
    END IF;
END
$$;

-- 对话消息必须 append-only：改简报是插新行 + 移动会话指针，不是更新旧行。
-- ALTER DEFAULT PRIVILEGES 会给新表自动补 S/I/U/D，不显式收回就等于没有约束，
-- 而两张表的语义正好相反 —— conversations 要可改（标题、归档、简报指针），
-- conversation_messages 一个字都不许改。
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.tables
         WHERE table_schema = 'public' AND table_name = 'conversation_messages'
    ) THEN
        REVOKE UPDATE, DELETE, TRUNCATE ON conversation_messages FROM xing_app;
        RAISE NOTICE 'conversation_messages: append-only 已强制（去掉 UPDATE/DELETE）';
    END IF;
END
$$;


-- 资产工作台（0019）：chunk 由 worker 写，应用只读；审计事件只追加。
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.tables
         WHERE table_schema = 'public' AND table_name = 'content_chunks'
    ) THEN
        GRANT SELECT, INSERT, DELETE ON content_chunks TO xing_app;
        REVOKE UPDATE, TRUNCATE ON content_chunks FROM xing_app;
        RAISE NOTICE 'content_chunks: P0 同步导入可写；worker 也保留写权限';
    END IF;
    IF EXISTS (
        SELECT 1 FROM information_schema.tables
         WHERE table_schema = 'public' AND table_name = 'asset_events'
    ) THEN
        GRANT SELECT, INSERT ON asset_events TO xing_app;
        REVOKE UPDATE, DELETE, TRUNCATE ON asset_events FROM xing_app;
        RAISE NOTICE 'asset_events: 只追加（不可改/删）';
    END IF;
END
$$;

\echo 'app role ready'

-- P1 内容组织（0021）
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema='public' AND table_name='content_collections') THEN
        GRANT SELECT, INSERT, UPDATE, DELETE ON content_collections TO xing_app;
    END IF;
    IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema='public' AND table_name='content_tags') THEN
        GRANT SELECT, INSERT, UPDATE, DELETE ON content_tags TO xing_app;
    END IF;
    IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema='public' AND table_name='content_asset_tags') THEN
        GRANT SELECT, INSERT, UPDATE, DELETE ON content_asset_tags TO xing_app;
    END IF;
END
$$;

-- RSS / 新闻源监控（0042）
-- 源由用户管理；运行记录是 worker 的观测数据，应用侧只读。
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema='public' AND table_name='rss_sources') THEN
        GRANT SELECT, INSERT, UPDATE, DELETE ON rss_sources TO xing_app;
    END IF;
    IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema='public' AND table_name='rss_fetch_runs') THEN
        GRANT SELECT ON rss_fetch_runs TO xing_app;
        REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON rss_fetch_runs FROM xing_app;
    END IF;
    -- 0097：建源/改地址时只需确保 canonical feed 行存在；缓存条目与删除归 worker。
    IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema='public' AND table_name='rss_feeds') THEN
        GRANT SELECT, INSERT, UPDATE ON rss_feeds TO xing_app;
        REVOKE DELETE, TRUNCATE ON rss_feeds FROM xing_app;
    END IF;
    IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema='public' AND table_name='rss_feed_items') THEN
        REVOKE ALL PRIVILEGES ON rss_feed_items FROM xing_app;
    END IF;
END
$$;

-- Activity ledger (0052)
GRANT SELECT, INSERT ON activity_events TO xing_app;
REVOKE UPDATE, DELETE, TRUNCATE ON activity_events FROM xing_app;
GRANT SELECT, INSERT, UPDATE ON daily_digests TO xing_app;
GRANT SELECT, INSERT, UPDATE ON memory_items TO xing_app;
REVOKE DELETE, TRUNCATE ON memory_items FROM xing_app;
REVOKE DELETE, TRUNCATE ON daily_digests FROM xing_app;

-- Insights / ACL / retry (0043–0047)
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema='public' AND table_name='ip_insight_snapshots') THEN
        GRANT SELECT ON ip_insight_snapshots TO xing_app;
        REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON ip_insight_snapshots FROM xing_app;
    END IF;
    IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema='public' AND table_name='task_retries') THEN
        GRANT SELECT, INSERT ON task_retries TO xing_app;
        REVOKE UPDATE, DELETE, TRUNCATE ON task_retries FROM xing_app;
    END IF;
    IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema='public' AND table_name='resource_acl') THEN
        GRANT SELECT, INSERT, UPDATE, DELETE ON resource_acl TO xing_app;
    END IF;
END
$$;

-- Creator voice (0058). 档案由 worker 学习，应用侧只读指针与快照；
-- 显式反馈允许 INSERT，但事件不允许改删（消费由 worker 负责）。
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema='public' AND table_name='creator_voices') THEN
        GRANT SELECT, INSERT, UPDATE ON creator_voices TO xing_app;
        REVOKE DELETE, TRUNCATE ON creator_voices FROM xing_app;
    END IF;
    IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema='public' AND table_name='creator_voice_versions') THEN
        GRANT SELECT, INSERT ON creator_voice_versions TO xing_app;
        REVOKE UPDATE, DELETE, TRUNCATE ON creator_voice_versions FROM xing_app;
    END IF;
    IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema='public' AND table_name='style_exemplars') THEN
        GRANT SELECT, INSERT ON style_exemplars TO xing_app;
        REVOKE UPDATE, DELETE, TRUNCATE ON style_exemplars FROM xing_app;
    END IF;
    IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema='public' AND table_name='style_feedback_events') THEN
        GRANT SELECT, INSERT, UPDATE ON style_feedback_events TO xing_app;
        REVOKE DELETE, TRUNCATE ON style_feedback_events FROM xing_app;
    END IF;
END
$$;

-- 热榜历史快照（0085）：公共只读数据，由 worker 追加与清理。
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.tables
         WHERE table_schema = 'public' AND table_name = 'hotlist_snapshots'
    ) THEN
        GRANT SELECT ON hotlist_snapshots TO xing_app;
        REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON hotlist_snapshots FROM xing_app;
        RAISE NOTICE 'hotlist_snapshots: 应用只读';
    END IF;
END
$$;

-- 推荐曝光/点击埋点（0087）：append-only，应用只追加，不改不删。
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.tables
         WHERE table_schema = 'public' AND table_name = 'recommendation_events'
    ) THEN
        GRANT SELECT, INSERT ON recommendation_events TO xing_app;
        REVOKE UPDATE, DELETE, TRUNCATE ON recommendation_events FROM xing_app;
        RAISE NOTICE 'recommendation_events: 应用只追加';
    END IF;
END
$$;
