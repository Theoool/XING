-- 后台执行角色
--
-- 为什么 worker 不能复用 xing_app：
--   worker 的领取查询必须**跨租户**（SELECT ... FROM tasks WHERE status='READY'
--   ... FOR UPDATE SKIP LOCKED）。执行那一刻还不知道会领到哪个 workspace，
--   而 xing_app 的每条 policy 都要求 app.workspace_id 等于行上的 workspace_id。
--   用 xing_app 连接，worker 只能看到「当前上下文租户」的任务，队列直接失效。
--
-- 所以这是本项目唯一一处有意绕过 RLS 的角色。三条硬规则配套：
--   1. 不给 users / feedback 的权限；approvals 只允许流程产出所需的 SELECT/INSERT
--   2. worker 拿到任务后，task.workspace_id 是后续所有查询的唯一租户上下文，
--      必须显式传参（现有 service 签名都要求 workspace_id）
--   3. worker 不提供 HTTP 接口，只接受队列驱动，绕过 RLS 的能力不外露给请求侧
--
-- 详见 docs/AGENT_DESIGN.md §8.0。
--
-- 执行一次即可，可重复运行：
--   ./dev.sh workerrole
--
-- 生产环境请改掉密码，并把它写进 worker 进程的 DATABASE_URL。

\set ON_ERROR_STOP on

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker') THEN
        CREATE ROLE xing_worker
            LOGIN
            PASSWORD 'xing_worker_dev_pwd'
            NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT BYPASSRLS;
        RAISE NOTICE 'role xing_worker created';
    ELSE
        -- 已存在则确保属性正确（幂等）
        ALTER ROLE xing_worker BYPASSRLS NOSUPERUSER NOCREATEDB NOCREATEROLE;
        RAISE NOTICE 'role xing_worker already exists (attributes enforced)';
    END IF;
END
$$;

DO $$
BEGIN
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO xing_worker', current_database());
END
$$;

GRANT USAGE ON SCHEMA public, app TO xing_worker;

-- 业务 handler 执行时需要：worker 的完整表权限 + 不绕过 RLS。
-- 不能借用 xing_app：应用角色刻意收回了 rss_fetch_runs 等后台写权限。
-- 专用 scoped 角色不登录、继承 worker 的表权限，但不继承 BYPASSRLS
-- （角色属性不会随成员关系继承），handler 在每个租户事务里 SET LOCAL ROLE。
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker_scoped') THEN
        CREATE ROLE xing_worker_scoped
            NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE INHERIT NOBYPASSRLS;
    ELSE
        ALTER ROLE xing_worker_scoped
            NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE INHERIT NOBYPASSRLS;
    END IF;
END
$$;

GRANT USAGE ON SCHEMA public, app TO xing_worker_scoped;
GRANT xing_worker_scoped TO xing_worker;
-- 旧实现曾允许 worker 切到应用角色；改用 scoped 角色后收回这条无关权限。
DO $$
BEGIN
    IF EXISTS (
        SELECT 1
          FROM pg_auth_members am
          JOIN pg_roles granted ON granted.oid = am.roleid
          JOIN pg_roles member ON member.oid = am.member
         WHERE granted.rolname = 'xing_app'
           AND member.rolname = 'xing_worker'
    ) THEN
        EXECUTE 'REVOKE xing_app FROM xing_worker';
    END IF;
END
$$;

-- 只给运行期真正需要的表。逐表列出而不是 GRANT ALL：
-- 「把权限列出来」这件事本身就是文档，漏一张会被下一行注释暴露。
GRANT SELECT, INSERT, UPDATE, DELETE   ON tasks              TO xing_worker;
GRANT SELECT, INSERT, UPDATE           ON agent_runs         TO xing_worker;
GRANT SELECT, INSERT, UPDATE           ON llm_calls          TO xing_worker;
GRANT SELECT, INSERT, UPDATE           ON agent_approvals     TO xing_worker;
-- LangGraph chat checkpointer（0108）：对话图的状态与待写（thread_id = conversation_id）
GRANT SELECT, INSERT, UPDATE, DELETE   ON checkpoints          TO xing_worker;
GRANT SELECT, INSERT, UPDATE, DELETE   ON checkpoint_blobs     TO xing_worker;
GRANT SELECT, INSERT, UPDATE, DELETE   ON checkpoint_writes    TO xing_worker;
GRANT SELECT, INSERT, UPDATE, DELETE   ON checkpoint_migrations TO xing_worker;
GRANT SELECT, INSERT, UPDATE           ON productions        TO xing_worker;
GRANT SELECT, INSERT, UPDATE           ON contents           TO xing_worker;
GRANT SELECT, INSERT, UPDATE           ON content_versions   TO xing_worker;
GRANT SELECT, INSERT, UPDATE           ON decisions          TO xing_worker;
GRANT SELECT, INSERT                   ON decision_traces    TO xing_worker;
GRANT SELECT, INSERT, UPDATE           ON external_events    TO xing_worker;
GRANT SELECT                           ON workspaces         TO xing_worker;
GRANT SELECT                           ON workspace_members  TO xing_worker;
GRANT SELECT                           ON strategies         TO xing_worker;
GRANT SELECT                           ON strategy_versions  TO xing_worker;
-- IP 身份：与 strategies 并列的另一份「我是谁」，写作与评分都要读。
-- 给 UPDATE 是因为解析完知识后可能回填领域标签；不给 DELETE —— Profile
-- 只随工作区级联消失，单独删一份身份没有业务含义。
GRANT SELECT, INSERT, UPDATE           ON ip_profiles         TO xing_worker;
-- 版本快照只增不改：审计的前提。没有 UPDATE/DELETE，改写历史在数据库层
-- 就是不可能的，而不是"代码里没这么写"。
GRANT SELECT, INSERT                   ON ip_profile_versions TO xing_worker;
-- 支柱只读。1.0 没有「机器自动生成主题」的路径，给 INSERT 只会扩大
-- 「一段走漏的代码往用户主题里塞垃圾」的面，换不到任何能力。
GRANT SELECT                           ON ip_content_pillars  TO xing_worker;
-- 选题需要写，不只是读：
--   expander 产出候选（INSERT CANDIDATE），scorer 回填四个分数并把前三个
--   标成 RECOMMENDED（UPDATE）。但没有 DELETE —— 选题只被 REJECTED/EXPIRED，
--   不删除，删了「这个题当年被否掉过」这条信息就没了。
GRANT SELECT, INSERT, UPDATE           ON topics             TO xing_worker;
-- 证据关系：深入阶段要把「哪条材料支撑哪个论点、原文是哪一句」写进来。
-- 仍然没有 DELETE —— 证据只增不删：一次深入用过的材料是审计的一部分，
-- 删掉之后「当时凭什么这么写」就答不出来了。重跑靠 (topic_id, event_id)
-- 主键做 upsert，不会因为不给 DELETE 而堆积重复行。
GRANT SELECT, INSERT, UPDATE           ON topic_events       TO xing_worker;
-- 舆论立场：展开阶段写。同样没有 DELETE —— 一次展开采集到哪些声音，
-- 是「这个切面凭什么成立」的原始依据，删掉就再也回答不了。
GRANT SELECT, INSERT, UPDATE           ON opinion_stances    TO xing_worker;
-- 候选 → 立场：有引用才有候选。只有 INSERT 与 SELECT，没有 UPDATE：
-- 引用关系是对「这个题建立在什么之上」的断言，改它等于改写历史，
-- 需要改就重新展开一批。
GRANT SELECT, INSERT                   ON topic_stances      TO xing_worker;
-- 审批：只能「举手」，不能「决定」。
--
-- Reviewer 执行完要留下一条 PENDING，否则「这篇内容在等谁」在库里没有表示，
-- 人也不知道该看什么。所以给 INSERT。但 select/insert 之外**一条都不给**：
-- 没有 UPDATE 就无法把 PENDING 改成 APPROVED，没有 DELETE 就无法抹掉待办。
-- 这比「靠代码不写 UPDATE」强，因为它是数据库层面的事实。
GRANT SELECT, INSERT                   ON approvals          TO xing_worker;

-- 知识库：解析要回填 status / char_count / sha256，所以资产可写，但**不可删** ——
-- 用户传的东西只有用户能删。条目与切片是 worker 自己的产物，重解析要能先清掉
-- 上次写坏的结果，所以给 DELETE。这条 DELETE 的边界是「删自己写的派生数据」，
-- 不是「删用户资产」，两者在授权上是分开的两张表。
GRANT SELECT, INSERT, UPDATE           ON knowledge_assets TO xing_worker;
GRANT SELECT, INSERT, UPDATE, DELETE   ON knowledge_items  TO xing_worker;
GRANT SELECT, INSERT, UPDATE, DELETE   ON knowledge_chunks TO xing_worker;

-- 批量导入：worker 逐条推进导入项并汇总批次计数。
GRANT SELECT, INSERT, UPDATE, DELETE   ON import_jobs       TO xing_worker;
GRANT SELECT, INSERT, UPDATE, DELETE   ON import_job_items TO xing_worker;

-- 刻意不授权：users（用户资料）、feedback、publications。
-- 需要时单独加，并在这里写清理由。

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
        EXECUTE format('GRANT EXECUTE ON FUNCTION %s TO xing_worker', fn.signature);
    END LOOP;
END
$$;


-- 资产工作台（0019）：worker 可写 chunk；审计事件只追加。
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.tables
         WHERE table_schema = 'public' AND table_name = 'content_chunks'
    ) THEN
        GRANT SELECT, INSERT, UPDATE, DELETE ON content_chunks TO xing_worker;
        RAISE NOTICE 'content_chunks: worker 可写';
    END IF;
    IF EXISTS (
        SELECT 1 FROM information_schema.tables
         WHERE table_schema = 'public' AND table_name = 'asset_events'
    ) THEN
        GRANT SELECT, INSERT ON asset_events TO xing_worker;
        REVOKE UPDATE, DELETE, TRUNCATE ON asset_events FROM xing_worker;
        RAISE NOTICE 'asset_events: worker 只追加';
    END IF;
END
$$;

\echo 'worker role ready (BYPASSRLS; 仅运行期表权限)'

-- P1 内容组织（0021）
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema='public' AND table_name='content_collections') THEN
        GRANT SELECT ON content_collections TO xing_worker;
    END IF;
    IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema='public' AND table_name='content_tags') THEN
        GRANT SELECT ON content_tags TO xing_worker;
    END IF;
    IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema='public' AND table_name='content_asset_tags') THEN
        GRANT SELECT, INSERT, DELETE ON content_asset_tags TO xing_worker;
    END IF;
END
$$;

-- RSS / 新闻源监控（0042）
-- 调度器要改 next_run_at / last_*，handler 要写 runs 与 external_events；
-- 但不给 DELETE：源只有用户能删，失败历史也不该被 worker 抹掉。
GRANT SELECT, INSERT, UPDATE           ON rss_sources          TO xing_worker;
GRANT SELECT, INSERT, UPDATE           ON rss_fetch_runs       TO xing_worker;

-- Canonical RSS feed 缓存（0097）：全局公共内容缓存，worker 抓取写入；
-- 只有维护协程可以清理过期条目，scoped handler 只有 S/I/U（见下方 REVOKE）。
GRANT SELECT, INSERT, UPDATE, DELETE   ON rss_feeds            TO xing_worker;
GRANT SELECT, INSERT, UPDATE, DELETE   ON rss_feed_items       TO xing_worker;

-- Activity ledger (0052)
GRANT SELECT, INSERT                 ON activity_events     TO xing_worker;
GRANT SELECT, INSERT, UPDATE         ON daily_digests       TO xing_worker;
GRANT SELECT, INSERT, UPDATE         ON memory_items        TO xing_worker;

-- Insights / ACL / retry (0043–0047)
GRANT SELECT, INSERT                 ON ip_insight_snapshots TO xing_worker;
GRANT SELECT                          ON task_retries         TO xing_worker;
GRANT SELECT                          ON resource_acl         TO xing_worker;

-- Creator voice (0058)
-- 主行要推进 version 指针；版本与范文是不可变快照，只给 INSERT；
-- 反馈事件要消费（PENDING → CONSUMED），所以有 UPDATE，但不给 DELETE ——
-- 学习信号一旦记录就是审计的一部分。
GRANT SELECT, INSERT, UPDATE         ON creator_voices         TO xing_worker;
GRANT SELECT, INSERT                 ON creator_voice_versions TO xing_worker;
GRANT SELECT, INSERT, UPDATE         ON style_exemplars        TO xing_worker;
GRANT SELECT, INSERT, UPDATE         ON style_feedback_events  TO xing_worker;

-- Editorial control plane + evidence layers (0061-0064)
-- editorial_runs: 控制面读写；evidence/claims: worker 产出，API 只读。
GRANT SELECT, INSERT, UPDATE         ON editorial_runs      TO xing_worker;
GRANT SELECT, INSERT, UPDATE         ON evidence_spans      TO xing_worker;
GRANT SELECT, INSERT, UPDATE         ON claims              TO xing_worker;
GRANT SELECT, INSERT, DELETE         ON claim_evidence      TO xing_worker;

-- 热榜（0078 / 0085）：调度协程读写源与当前榜；历史快照只增不删（保留期清理除外）。
GRANT SELECT, INSERT, UPDATE, DELETE ON hotlist_sources   TO xing_worker;
GRANT SELECT, INSERT, UPDATE, DELETE ON hotlist_items     TO xing_worker;
GRANT SELECT, INSERT, DELETE         ON hotlist_snapshots TO xing_worker;
REVOKE UPDATE, TRUNCATE ON hotlist_snapshots FROM xing_worker;

-- 一键追爆款（0103）：报告状态由 analyze_viral / viral_angles / generate_viral_draft 推进。
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.tables
         WHERE table_schema = 'public' AND table_name = 'viral_reports'
    ) THEN
        GRANT SELECT, INSERT, UPDATE, DELETE ON viral_reports TO xing_worker;
    END IF;
END
$$;

-- 作者追踪（0106）：调度协程扫 tracked_authors / platform_accounts 并排 author_sync_jobs；
-- 租户内的 ingest_author_work handler 读写作品与快照。
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.tables
         WHERE table_schema = 'public' AND table_name = 'tracked_authors'
    ) THEN
        GRANT SELECT, INSERT, UPDATE, DELETE ON tracked_authors         TO xing_worker;
        GRANT SELECT, INSERT, UPDATE, DELETE ON author_works            TO xing_worker;
        GRANT SELECT, INSERT, UPDATE, DELETE ON author_work_snapshots   TO xing_worker;
        GRANT SELECT, INSERT, UPDATE, DELETE ON author_sync_jobs        TO xing_worker;
        GRANT SELECT                         ON platform_accounts       TO xing_worker;
    END IF;
END
$$;

-- 只在 xing_worker 已获准的运行期表集合内，补 xing_app 的 SELECT/INSERT/UPDATE：
-- 例如 creative_briefs UPDATE，但不把 users / feedback 等非运行期表带进来，
-- 也不继承 app 的 DELETE（删除边界仍以 worker 显式授权为准）。每次重跑先清空
-- 再复制，避免以后收回权限后残留。
REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public FROM xing_worker_scoped;
REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public FROM xing_worker_scoped;

DO $$
DECLARE
    item record;
BEGIN
    FOR item IN
        SELECT table_name,
               string_agg(DISTINCT privilege_type, ', ' ORDER BY privilege_type) AS privileges
          FROM information_schema.role_table_grants
         WHERE table_schema = 'public'
           AND (
               grantee = 'xing_worker'
               OR (
                   grantee = 'xing_app'
                   AND privilege_type IN ('SELECT', 'INSERT', 'UPDATE')
               )
           )
           AND table_name IN (
               SELECT DISTINCT table_name
                 FROM information_schema.role_table_grants
                WHERE table_schema = 'public'
                  AND grantee = 'xing_worker'
           )
         GROUP BY table_name
    LOOP
        EXECUTE format(
            'GRANT %s ON TABLE public.%I TO xing_worker_scoped',
            item.privileges,
            item.table_name
        );
    END LOOP;
END
$$;

-- 只有维护协程（xing_worker）按期清理终态历史任务；租户内 handler 不能 DELETE tasks。
REVOKE DELETE ON TABLE public.tasks FROM xing_worker_scoped;
-- 缓存清理只由维护协程执行，租户内 handler 不允许删除全局 feed 缓存。
REVOKE DELETE ON TABLE public.rss_feeds FROM xing_worker_scoped;
REVOKE DELETE ON TABLE public.rss_feed_items FROM xing_worker_scoped;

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
        EXECUTE format('GRANT EXECUTE ON FUNCTION %s TO xing_worker_scoped', fn.signature);
    END LOOP;
END
$$;

\echo 'worker role ready (claim=BYPASSRLS; handler=xing_worker_scoped NOBYPASSRLS)'
