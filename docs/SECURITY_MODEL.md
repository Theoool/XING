# 安全模型：数据库角色与 RLS 的真实边界

这份文档是当前实现的审计口径，不是理想目标。修改迁移、角色脚本或 worker 执行方式时，必须同步更新这里。

## 角色

| 角色 | 登录 | 绕过 RLS | 用途 |
| --- | --- | --- | --- |
| `xing_app` | 是 | 否（`NOBYPASSRLS`） | API 请求连接；非表 owner，受 RLS policy 约束 |
| `xing_worker` | 是 | 是（`BYPASSRLS`） | 队列领取/回收/调度/维护；只能通过 `privileged_worker_session()` 显式使用 |
| `xing_worker_scoped` | 否 | 否（`NOBYPASSRLS`） | 所有业务 handler / graph / tool 在每个事务中 `SET LOCAL ROLE` 的默认身份（含无 actor 的系统任务） |

`xing_worker_scoped` 的表权限不是扩大 `xing_app` 得到的，而是 `scripts/worker_role.sql` 在重跑时从
`xing_app` 与 `xing_worker` 的逐表授权取并集、清空后重建。它不可登录，只能由 `xing_worker`
在 handler 执行期间临时切换；角色属性不会随成员关系继承，所以它拿到的是表权限，不是
`BYPASSRLS`。

## 生效机制

1. **迁移只做 `ENABLE ROW LEVEL SECURITY`。** 当前迁移没有普遍 `FORCE ROW LEVEL SECURITY`；
   表 owner、超级用户和 `BYPASSRLS` 角色仍能看到/修改越权行。因此「表上启用了 RLS」不等于
   「所有连接都被隔离」。
2. **应用连接必须是受限角色。** `DATABASE_URL` 指向 `xing_app`，entrypoint 启动时检查
   `rolsuper = false` 且 `rolbypassrls = false`。`DATABASE_ADMIN_URL` 只用于迁移。
3. **上下文随事务重设。** API 的 `SessionEvents.after_begin` 注入 `app.user_id` /
   `app.workspace_id`，commit 后下一事务仍然带上下文。
4. **业务 worker 任务统一降权。** `bind_worker_tenant(workspace_id=..., user_id=...)` 在事务中切到
   `xing_worker_scoped` 并注入 GUC；即使没有 actor，也使用 scoped 角色，只是 `app.user_id` 为空。
   数据库 policy 对误写/误读仍有效；`tests/test_rls_context.py` 和 `tests/test_worker.py` 验证租户隔离。
5. **跨租户运维必须显式申请特权。** 只有队列领取、回收、调度、维护等代码可以使用
   `privileged_worker_session()`（`xing_worker` / `BYPASSRLS`）。普通 `WorkerSession` 未绑定租户时会 fail-closed，
   不会因为忘记绑定而静默获得特权。特权路径仍需显式核对 `workspace_id`；不能把 API 的 RLS 测试当成对它们的保证。

## 明确不在 RLS 覆盖内的对象

- `workspaces` / `workspace_members`：避免自引用，由应用层成员查询约束。
- 公共热榜表（`hotlist_sources` / `hotlist_items` / `hotlist_snapshots`）：跨租户共享的公共数据。
- `users` / 会话 / OAuth 账号：按用户而非工作区归属，由应用层 `user_id` 约束。
- 队列领取、回收、调度、维护等显式运维路径：`xing_worker` 的 `BYPASSRLS` 路径（`privileged_worker_session`）。

## 验证与运维

```bash
./dev.sh approle       # 建/修复 xing_app
./dev.sh workerrole    # 建/修复 xing_worker 与 xing_worker_scoped，并镜像表权限
make rlscheck          # 以 xing_app 验证租户隔离
./dev.sh test          # pytest 内含 scoped worker 隔离回归
```

部署新版本时，如果迁移新增了表或权限，必须同时执行最新的 `scripts/worker_role.sql`；否则
`xing_worker_scoped` 看不到新表，或 `xing_worker` 缺少队列权限。生产环境应把角色脚本纳入
部署步骤，不要假设应用代码会隐式创建角色。
