"""contents.status 收敛为 DRAFT / READY / ARCHIVED

Revision ID: 0022_status_three
Revises: 0021_taxonomy_collections
Create Date: 2026-12-03

## 为什么收敛

原来的 7 个值里，真正被业务写入的只有 3 条路径：

    DRAFT --(审批通过)--> APPROVED --(改稿)--> REVIEW --(再通过)--> APPROVED
    DRAFT --(手动署名)--> READY --(改稿)--> DRAFT

`APPROVED` 和 `READY` 表达的是同一件事「这一版定稿了」，区别只是谁按的确认：
审批流按的，还是作者自己按的。两套并存导致同一个概念有两个字段语义，
前端要同时认 APPROVED 和 READY（`StatusChip.vue` 就为此把两个值都塞进 ok 色）。
`PRODUCING` / `PUBLISHED` 全仓没有写入方（`publications` 表另有一套 status，
不共用这个枚举，别混）。

收敛后：

| 旧值 | 新值 | 处理 |
| --- | --- | --- |
| `DRAFT` | `DRAFT` | 不变 |
| `REVIEW` | `DRAFT` | 审核意图改由 `approvals` 表的 PENDING 记录表达 |
| `APPROVED` | `READY` | 审批通过由触发器写入，同时回填 `ready_at` |
| `PRODUCING` | `READY` | 无写入方，脏数据，按定稿处理 |
| `PUBLISHED` | `READY` | 无写入方（`contents` 上），按定稿处理 |
| `READY` | `READY` | 不变 |
| `ARCHIVED` | `ARCHIVED` | 不变 |

## 为什么守卫要改判据，而不是直接拦 READY

旧守卫是「没有 APPROVED 审批记录，不许把 status 写成 APPROVED」。
新模型下 READY 有两条合法到达路径：

1. **审批驱动**：`approvals` 置为 APPROVED → 触发器写 `status` + `ready_at`
2. **手动署名**：`asset_service.mark_ready()` 直接写 `status` + `ready_at` + `ready_by`

如果守卫照旧拦「READY 必须有审批记录」，路径 2 会立刻 500
（`tests/test_api_assets.py:84` 正是这条）。所以判据换成
**「READY 必须有 ready_at」**：两条路径都会写这个时间戳，
而绕过两者的裸 `UPDATE contents SET status='READY'` 仍会被拒。

## 顺序

必须先回填数据再换约束，否则存量 `REVIEW` / `APPROVED` 行会让新
CHECK 在重建时直接失败（PostgreSQL 重建约束会校验全表）。
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0022_status_three"
down_revision: str | None = "0021_taxonomy_collections"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # ---------------------------------------------------------------
    # 1. 回填存量（必须在换约束之前）
    # ---------------------------------------------------------------
    # APPROVED / PRODUCING / PUBLISHED 都表示「已经定稿过」。
    # ready_at 用原值，没有就借用 updated_at —— 0019 才加的列，
    # 更早的内容这个字段是空的，而守卫要求 READY 必须有它。
    op.execute(
        """
        UPDATE contents
           SET status   = 'READY',
               ready_at = COALESCE(ready_at, updated_at, now())
         WHERE status IN ('APPROVED', 'PRODUCING', 'PUBLISHED')
        """
    )
    # REVIEW 退回 DRAFT：审核这件事本身记在 approvals 里，不该占用主状态。
    op.execute("UPDATE contents SET status = 'DRAFT' WHERE status = 'REVIEW'")

    # ---------------------------------------------------------------
    # 2. 换 CHECK 约束
    # ---------------------------------------------------------------
    # 约束名是 PostgreSQL 对内联 CHECK 的自动命名，实测存在（见迁移前的
    # pg_constraint 核对）。IF EXISTS 是为了让重复执行不炸。
    op.execute("ALTER TABLE contents DROP CONSTRAINT IF EXISTS contents_status_check")
    op.execute(
        """
        ALTER TABLE contents
          ADD CONSTRAINT contents_status_check
          CHECK (status IN ('DRAFT', 'READY', 'ARCHIVED'))
        """
    )

    # ---------------------------------------------------------------
    # 3. 重写审批 → 内容状态的同步触发器
    # ---------------------------------------------------------------
    # 相对 0003 的三处变化：
    #   APPROVED  -> READY（不是 APPROVED）
    #   REJECTED / CANCELLED -> DRAFT（不是 REVIEW）
    #   进入 READY 时同时写 ready_at / ready_by，让守卫有据可依
    #
    # WHERE 里的 status IN ('DRAFT','READY') 是原有的保护：只在这两个
    # 「活」状态之间迁移，不把已归档的内容拉回来。
    # `status <> v_target` 让「已经 READY 再通过一次」不重置署名时间。
    op.execute(
        """
        CREATE OR REPLACE FUNCTION app.sync_content_status_from_approval()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        DECLARE
            v_target text;
        BEGIN
            -- 只有内容审核这一阶段会驱动 contents.status；
            -- PRODUCTION / PUBLICATION 两个阶段各自驱动 productions / publications。
            IF NEW.stage <> 'CONTENT' THEN
                RETURN NEW;
            END IF;

            v_target := CASE NEW.status
                            WHEN 'APPROVED'  THEN 'READY'
                            WHEN 'REJECTED'  THEN 'DRAFT'
                            WHEN 'CANCELLED' THEN 'DRAFT'
                        END;

            IF v_target IS NULL THEN
                RETURN NEW;  -- PENDING 不改变内容状态
            END IF;

            UPDATE contents
               SET status   = v_target,
                   ready_at = CASE WHEN v_target = 'READY' THEN now() ELSE NULL END,
                   ready_by = CASE WHEN v_target = 'READY' THEN NEW.reviewer_id ELSE NULL END
             WHERE id = NEW.content_id
               AND status IN ('DRAFT', 'READY')
               AND status <> v_target;

            RETURN NEW;
        END;
        $$;
        """
    )

    # ---------------------------------------------------------------
    # 4. 重写守卫
    # ---------------------------------------------------------------
    # 判据从「必须有审批记录」改为「必须有 ready_at」。
    # 原因见文件头：READY 现在有审批驱动和手动署名两条合法路径。
    op.execute(
        """
        CREATE OR REPLACE FUNCTION app.guard_content_approval_status()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            IF NEW.status <> 'READY' THEN
                RETURN NEW;
            END IF;

            -- 已经是 READY 的行再更新别的字段（改标题、加标签），不重复校验
            IF TG_OP = 'UPDATE' AND OLD.status = 'READY' THEN
                RETURN NEW;
            END IF;

            -- 两条合法路径都会写这个时间戳：
            --   审批通过 → 上面的 sync 触发器写
            --   手动署名 → asset_service.mark_ready() 写
            IF NEW.ready_at IS NOT NULL THEN
                RETURN NEW;
            END IF;

            RAISE EXCEPTION
                'contents.status=READY 必须有 ready_at（定稿时间） (content_id=%)',
                NEW.id
                USING ERRCODE = 'check_violation',
                      HINT = '走 POST /contents/{id}/approve 或 POST /assets/{id}/ready，'
                             '不要直接 UPDATE status';
        END;
        $$;
        """
    )


def downgrade() -> None:
    """恢复 7 值结构。

    数据不可逆：`REVIEW` 与 `APPROVED` 在 upgrade 里已经被合并成 `DRAFT` / `READY`，
    降级只能恢复结构与旧触发器，无法还原「哪条曾经是待审」。
    这也是这条迁移只在一个方向上有业务意义的原因 —— 真要回滚，从备份恢复。
    """
    # 先恢复旧函数，避免新 CHECK 与旧触发器语义打架
    op.execute(
        """
        CREATE OR REPLACE FUNCTION app.sync_content_status_from_approval()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        DECLARE
            v_target text;
        BEGIN
            IF NEW.stage <> 'CONTENT' THEN
                RETURN NEW;
            END IF;

            v_target := CASE NEW.status
                            WHEN 'APPROVED'  THEN 'APPROVED'
                            WHEN 'REJECTED'  THEN 'REVIEW'
                            WHEN 'CANCELLED' THEN 'REVIEW'
                        END;

            IF v_target IS NULL THEN
                RETURN NEW;
            END IF;

            UPDATE contents
               SET status = v_target
             WHERE id = NEW.content_id
               AND status IN ('DRAFT', 'REVIEW', 'APPROVED')
               AND status <> v_target;

            RETURN NEW;
        END;
        $$;
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION app.guard_content_approval_status()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            IF NEW.status <> 'APPROVED' THEN
                RETURN NEW;
            END IF;

            IF TG_OP = 'UPDATE' AND OLD.status = 'APPROVED' THEN
                RETURN NEW;
            END IF;

            IF NOT EXISTS (
                SELECT 1
                  FROM approvals a
                 WHERE a.content_id = NEW.id
                   AND a.stage = 'CONTENT'
                   AND a.status = 'APPROVED'
            ) THEN
                RAISE EXCEPTION
                    'contents.status=APPROVED 前必须有 stage=CONTENT、status=APPROVED 的审批记录 (content_id=%)',
                    NEW.id
                    USING ERRCODE = 'check_violation',
                          HINT = '调用 POST /contents/{id}/approve，不要直接改 contents.status';
            END IF;

            RETURN NEW;
        END;
        $$;
        """
    )

    op.execute("ALTER TABLE contents DROP CONSTRAINT IF EXISTS contents_status_check")
    op.execute(
        """
        ALTER TABLE contents
          ADD CONSTRAINT contents_status_check
          CHECK (status IN ('DRAFT', 'REVIEW', 'APPROVED', 'PRODUCING', 'READY', 'PUBLISHED', 'ARCHIVED'))
        """
    )
