"""对话：从一句话聊到一篇稿，以及「这段话再改改」。

写作从「一次调用产出一篇」变成「来回几轮」之后，必须有一张表记住**来回**本身。
否则「用户说第三句时模型看到了什么」这个问题永远答不上来，而它恰好是排查
「为什么这篇写得不像我」的唯一入口。

## 两张表，两个生命周期

    conversations          一次对话。可能还没有成稿（DRAFT），也可能是在改一篇
                           已有内容（REVISE，content_id 指向它）。
    conversation_messages  对话里的一条消息。user / assistant / system 三种角色，
                           外加 kind 区分「普通文本」「文章简报」「段落操作」。

## 为什么 conversation_messages 是 append-only

改简报不是「改掉那条消息」，而是**插一条新消息**并移动
``conversations.current_brief_message_id``。理由与 ``content_versions`` 相同：
用户改了什么、为什么改，本身就是最有价值的数据（将来可以据此反推偏好）。
行一改，那段信息就没了。

所以 ``xing_app`` 对这张表只有 SELECT / INSERT，UPDATE 与 DELETE 显式收回。
`scripts/app_role.sql` 里有对应的幂等段 —— ``ALTER DEFAULT PRIVILEGES`` 会给
新表自动补上 S/I/U/D，不收就等于没有约束。

## 为什么 current_brief_message_id 不带外键

``conversations`` → ``conversation_messages`` → ``conversations`` 会形成环。
PG 允许建，但删除路径会变成「删会话 → 级联删消息 → 消息又被会话的指针引用」，
只能靠 ``ON DELETE SET NULL`` 兜住，而那个 SET NULL 又会改一张 append-only 表。
与其让迁移里出现一条会写 append-only 表的外键，不如把这条指针交给应用层：
它只有一个写入点（``conversation_service``），漏更新会在「当前简报」那一栏
立刻表现为旧数据，是可观察的。

## content_id 为什么是 SET NULL 而不是 CASCADE

删掉一篇内容，不该连带删掉人为了写它而进行的思考过程。对话留着，指针断开。
"""
from collections.abc import Sequence

from alembic import op

revision: str = "0016_conversations"
down_revision: str | None = "0015_chunk_tokens"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # ==============================================================
    # 1. 会话
    # ==============================================================
    op.execute(
        """
        CREATE TABLE conversations (
            id                       uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id             uuid NOT NULL,
            content_id               uuid,
            topic_id                 uuid,
            kind                     text NOT NULL DEFAULT 'DRAFT',
            title                    text,
            status                   text NOT NULL DEFAULT 'OPEN',
            current_brief_message_id uuid,
            created_by               uuid NOT NULL,
            created_at               timestamptz NOT NULL DEFAULT now(),
            updated_at               timestamptz NOT NULL DEFAULT now(),

            CONSTRAINT conversations_workspace_id_fkey
                FOREIGN KEY (workspace_id) REFERENCES workspaces (id) ON DELETE CASCADE,
            CONSTRAINT conversations_content_id_fkey
                FOREIGN KEY (content_id) REFERENCES contents (id) ON DELETE SET NULL,
            CONSTRAINT conversations_topic_id_fkey
                FOREIGN KEY (topic_id) REFERENCES topics (id) ON DELETE SET NULL,
            CONSTRAINT conversations_created_by_fkey
                FOREIGN KEY (created_by) REFERENCES users (id) ON DELETE RESTRICT,
            CONSTRAINT conversations_kind_check CHECK (kind IN ('DRAFT', 'REVISE')),
            CONSTRAINT conversations_status_check CHECK (status IN ('OPEN', 'ARCHIVED'))
        )
        """
    )
    op.execute(
        "COMMENT ON TABLE conversations IS "
        "'One writing conversation. kind=DRAFT starts from nothing; kind=REVISE "
        "continues an existing content row.'"
    )
    op.execute(
        "COMMENT ON COLUMN conversations.current_brief_message_id IS "
        "'Pointer to the latest confirmed BRIEF message. Deliberately no FK: "
        "conversations -> messages -> conversations would form a cycle, and the "
        "ON DELETE SET NULL backstop would have to write an append-only table.'"
    )
    op.execute(
        "COMMENT ON COLUMN conversations.content_id IS "
        "'SET NULL, not CASCADE: deleting an article must not delete the thinking "
        "that produced it.'"
    )
    op.execute(
        """
        CREATE TRIGGER trg_conversations_updated_at
        BEFORE UPDATE ON conversations
        FOR EACH ROW EXECUTE FUNCTION set_updated_at()
        """
    )
    op.execute("CREATE INDEX idx_conversations_content ON conversations (content_id)")
    op.execute(
        "CREATE INDEX idx_conversations_workspace_updated "
        "ON conversations (workspace_id, updated_at DESC)"
    )

    # ==============================================================
    # 2. 消息
    # ==============================================================
    op.execute(
        """
        CREATE TABLE conversation_messages (
            id              uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id    uuid NOT NULL,
            conversation_id uuid NOT NULL,
            role            text NOT NULL,
            kind            text NOT NULL DEFAULT 'TEXT',
            content         text NOT NULL DEFAULT '',
            metadata        jsonb NOT NULL DEFAULT '{}'::jsonb,
            task_id         uuid,
            run_id          uuid,
            created_by      uuid,
            created_at      timestamptz NOT NULL DEFAULT now(),

            CONSTRAINT conversation_messages_workspace_id_fkey
                FOREIGN KEY (workspace_id) REFERENCES workspaces (id) ON DELETE CASCADE,
            CONSTRAINT conversation_messages_conversation_id_fkey
                FOREIGN KEY (conversation_id) REFERENCES conversations (id) ON DELETE CASCADE,
            CONSTRAINT conversation_messages_task_id_fkey
                FOREIGN KEY (task_id) REFERENCES tasks (id) ON DELETE SET NULL,
            CONSTRAINT conversation_messages_created_by_fkey
                FOREIGN KEY (created_by) REFERENCES users (id) ON DELETE SET NULL,
            CONSTRAINT conversation_messages_role_check
                CHECK (role IN ('user', 'assistant', 'system')),
            CONSTRAINT conversation_messages_kind_check
                CHECK (kind IN ('TEXT', 'BRIEF', 'SEGMENT', 'NOTICE'))
        )
        """
    )
    op.execute(
        "COMMENT ON TABLE conversation_messages IS "
        "'Append-only. Editing a brief inserts a new row and moves the conversation "
        "pointer; nothing here is ever UPDATEd.'"
    )
    op.execute(
        "COMMENT ON COLUMN conversation_messages.kind IS "
        "'TEXT = plain reply; BRIEF = structured article brief under metadata.brief; "
        "SEGMENT = segment rewrite result; NOTICE = system/error notice.'"
    )
    op.execute(
        "COMMENT ON COLUMN conversation_messages.task_id IS "
        "'Set when this message was produced by a queued task, so the UI can attach "
        "live phase events to the bubble that is still being written.'"
    )
    # 分页按 (created_at DESC, id)：uuidv7 单调，id 本身就是稳定游标。
    op.execute(
        "CREATE INDEX idx_conversation_messages_conversation "
        "ON conversation_messages (conversation_id, created_at DESC, id)"
    )

    # ==============================================================
    # 3. RLS
    # ==============================================================
    # 模板与 0014 一致：显式写 workspace_id 之外还要 is_workspace_member，
    # 前者是租户隔离，后者是「这个人确实在这个工作区里」。
    for table in ("conversations", "conversation_messages"):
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
    # 4. 授权
    # ==============================================================
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_app') THEN
                -- 用户可以改标题、归档、移动简报指针 —— 会话是用户的东西。
                GRANT SELECT, INSERT, UPDATE, DELETE ON conversations TO xing_app;
                -- 消息只增不改：改简报靠插新行。
                GRANT SELECT, INSERT ON conversation_messages TO xing_app;
                REVOKE UPDATE, DELETE, TRUNCATE ON conversation_messages FROM xing_app;
            END IF;

            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker') THEN
                -- worker 要回填 content_id 与简报消息。
                GRANT SELECT, INSERT, UPDATE ON conversations TO xing_worker;
                REVOKE DELETE, TRUNCATE ON conversations FROM xing_worker;
                GRANT SELECT, INSERT ON conversation_messages TO xing_worker;
                REVOKE UPDATE, DELETE, TRUNCATE ON conversation_messages FROM xing_worker;
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    for table in ("conversation_messages", "conversations"):
        op.execute(f"DROP POLICY IF EXISTS {table}_workspace_policy ON {table}")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
    op.execute("DROP TRIGGER IF EXISTS trg_conversations_updated_at ON conversations")
    op.execute("DROP TABLE IF EXISTS conversation_messages CASCADE")
    op.execute("DROP TABLE IF EXISTS conversations CASCADE")
