# 认证与权限设计

一句话：**认证靠服务端会话，授权靠工作区角色，跨租户在 API 与带 actor 的 worker 任务上靠 RLS 兜底；无 actor 的队列/系统路径仍靠显式 workspace 过滤与复合外键。**

三者是三条独立的线，不能互相替代：

- 认证回答「你是谁」。失效时返回 401。
- 授权回答「你能对这个工作区做什么」。失效时返回 403。
- RLS 回答「这条 SQL 能不能碰到别的租户的数据」。失效时返回空集或 42501。

只做其中一层都会留下具体的洞：只有 RLS 时 VIEWER 能改稿；只有角色时忘加一处
`require()` 就能跨租户读；只有认证时任何登录用户都能进任何工作区。

---

## 1. 已有基础（不要重造）

| 资产 | 位置 | 说明 |
| --- | --- | --- |
| users / workspaces / workspace_members | `models/core.py` | 角色字段 OWNER/ADMIN/EDITOR/VIEWER 已存在 |
| RLS 上下文注入 | `db/session.py` | `app.user_id` / `app.workspace_id` 每事务重设 |
| 成员判定函数 | `app.is_workspace_member()` | SECURITY DEFINER，避免策略自引用 |
| 认证收敛点 | `api/deps.py:get_current_user_id` | 业务路由只依赖这一个函数 |

**认证只需要替换 `get_current_user_id` 的实现**，这是现有设计里最有价值的一条：
业务路由、RLS 上下文注入、service 层全部不用改。

---

## 2. 选型与理由

### 2.1 凭据载体：服务端会话 + HttpOnly Cookie（不用 JWT）

`user_sessions` 表存会话，浏览器只拿一个 256 位随机 token（HttpOnly / Secure /
SameSite=Lax）。

不选 JWT 的原因不是「JWT 不安全」，而是它的优势在这里不成立：

| 需求 | 服务端会话 | 无状态 JWT |
| --- | --- | --- |
| 改密后踢掉所有设备 | `update ... set revoked_at` | 需要黑名单，等于又存了一份会话 |
| 「我登录过哪些设备」 | 直接查表 | 做不到 |
| 封号即时生效 | 下一次请求就失效 | 等 access token 过期 |
| 水平扩展 | 共享 PG，本来就共享 | 无状态 |

单体应用没有「多个服务各自验签」的需求，JWT 唯一的好处被抵消，缺点是撤销要另建
一套基础设施。

同一个 token 同时接受两种携带方式：`Cookie: xing_session=...` 与
`Authorization: Bearer ...`。后者给未来的小程序 / 移动端留口，实现上零成本。

**不设 refresh token。** 会话表本身就是刷新机制：剩余有效期不足一半时滑动延长
（每次请求最多一次 UPDATE，且只在跨过阈值时写）。少一套轮换 + 重放检测的复杂度。

### 2.2 密码哈希：Argon2id（`argon2-cffi`）

- OWASP 首选；bcrypt 有 72 字节截断，passlib 已停止维护。
- 参数：`time_cost=3, memory_cost=65536 (64 MiB), parallelism=4`。
- 存 PHC 字符串（`$argon2id$v=19$m=65536,t=3,p=4$...`），参数随哈希一起存，
  以后调参不需要迁移数据；登录成功时发现参数过旧就**透明重算**（rehash）。
- 用户不存在时也跑一次 dummy verify，避免用响应时间枚举邮箱。

### 2.3 会话存储：Postgres，不放 Redis

Redis 重启丢会话是次要原因，主要原因是**要能查**：设备列表、最后活跃时间、
登录方式（password / github）、IP。这些放 Redis 要么另存一份，要么查不了。

只存 `sha256(token)`，不存明文。库泄露时攻击者拿不到可直接用的凭据——这一点和
密码必须哈希是同一个道理。

Redis 仍然用，但只用于**限流**（登录失败次数、注册频率、邮件发送频率）。

### 2.4 授权：工作区级 RBAC + 集中策略函数

四个角色是产品语义，不需要策略引擎。`core/authz.py` 用一张
`ROLE_PERMISSIONS` 表把「角色 → 权限集合」写死：

| 权限 | OWNER | ADMIN | EDITOR | VIEWER |
| --- | :-: | :-: | :-: | :-: |
| `workspace:read` | ✓ | ✓ | ✓ | ✓ |
| `workspace:update` | ✓ | ✓ | | |
| `workspace:delete` | ✓ | | | |
| `member:invite` | ✓ | ✓ | | |
| `member:update_role` | ✓ | ✓ | | |
| `member:remove` | ✓ | ✓ | | |
| `content:write` | ✓ | ✓ | ✓ | |
| `content:delete` | ✓ | ✓ | ✓ | |
| `content:approve` | ✓ | ✓ | | |
| `content:publish` | ✓ | ✓ | | |
| `strategy:write` | ✓ | ✓ | | |
| `knowledge:write` | ✓ | ✓ | ✓ | |

约束：

- 不能移除、降级或让**最后一个 OWNER** 离开（服务层检查，且带行锁）；最后一个
  OWNER 必须先转让所有权或删除工作区。
- ADMIN 不能改 OWNER 的角色，也不能移除 OWNER。
- 角色取值由 CHECK 约束守护，应用层只做映射，不做自由字符串比较。
- 只有 OWNER 有 `workspace:delete`，可删除工作区（归档后也可删除）；OWNER / ADMIN
  可改名、归档与恢复；任意成员可通过 `POST /workspaces/{id}/leave` 主动离开。
- 归档（`status = 'ARCHIVED'`）后工作区仍出现在详情与 `GET /workspaces?include_archived=true`
  中，`/auth/me` 不列出；所有通过 `get_workspace_context` 的业务入口统一返回
  410 `WORKSPACE_ARCHIVED`。`PATCH` 在服务层校验 `workspace:update`（不挂会 410 的
  上下文依赖），所以 OWNER/ADMIN 能对归档工作区改回 `ACTIVE` 完成恢复；删除走
  独立的 `get_workspace_delete_context`，同样允许归档状态。
- 未验证邮箱的用户（`email_verified_at IS NULL`）可以登录和使用已加入的工作区，
  但被拦截「邀请成员 / 重发邀请」以及「已有工作区成员记录后再建工作区」，
  返回 403 `EMAIL_NOT_VERIFIED`。

`WorkspaceContext` 依赖（替换现在裸的 `WorkspaceId`）在绑定 RLS 的同一次查询里
取回 role 与工作区状态，多一次唯一索引查找，成本可忽略。

#### 资源级 ACL（已实现，迁移 `0044_resource_acl`）

工作区角色是权限上限与默认边界；在同一个工作区内部，资产与集合还能进一步收窄：

- `content_collections` 有 `visibility`（`PRIVATE` / `WORKSPACE` / `SHARED`）与
  `created_by`，`resource_acl` 表保存按用户或按角色授予的 `READ` / `WRITE` /
  `MANAGE` 能力。
- RLS 以 RESTRICTIVE policy 把 ACL 叠在角色守卫之上：`contents` / `knowledge_items` /
  `content_collections` / `content_collection_items` 的读写与删除由
  `app.can_read_content`、`app.can_write_content`、`app.can_manage_content`、
  `app.can_read_collection`、`app.can_manage_collection` 等函数判定；
  默认 `WORKSPACE` 可见不改变既有行为。
- 接口在 `GET/PUT /workspaces/{id}/assets/{asset_id}/permissions` 与
  `GET/PUT /workspaces/{id}/collections/{collection_id}/permissions`；写权限仍需
  工作区写角色（路由依赖 `content:write`），资源级授权不能把 VIEWER 提升为可写。
- 前端 `ResourcePermissionsModal.vue` 在资产库中配置可见性与授权。

### 2.5 双保险：RLS 也要认角色

应用层挡一次，RLS 再挡一次写。`app.can_write(workspace_id)` 在角色属于
OWNER/ADMIN/EDITOR 时返回 true。每张租户业务表在 permissive 的
`*_workspace_policy` 之外，再叠两条 **RESTRICTIVE** policy（`0018` / `0019` /
`0021` / `0027` 及补齐迁移 `0088_rls_write_guards`）：

```
t_write_guard   FOR ALL      USING (true)         WITH CHECK (可写)
t_delete_guard  FOR DELETE   USING (可写)
```

permissive policy 之间是 OR、RESTRICTIVE 是 AND，所以读仍只看成员/ACL（同租户内
VIEWER 能读所有内容是产品语义），写和删被收窄。拆成两条是因为 DELETE 不看
`WITH CHECK`，而 `FOR ALL` 的 `USING` 会作用到 SELECT；`app.current_user_id() IS NULL`
时放行（无租户上下文时 permissive policy 自身就匹配不上，不会开洞）。
带 actor 的 worker handler 会切到 `NOBYPASSRLS` 的 `xing_worker_scoped`，同样走 policy；
`xing_worker` 的 `BYPASSRLS` 仅用于跨租户领取与无 actor 系统任务，这部分不走 policy。

现有例外都在策略里写清原因：

- `model_connections`：`USER` 分支 `workspace_id` 为空，按
  `owner_user_id = app.current_user_id()` 判定；`WORKSPACE` 分支用 `can_write`。
- `daily_digests`：每行属于单个用户，0056 的 WITH CHECK 已强制 `user_id = 当前用户`；
  写守卫允许用户写自己的摘要（VIEWER 也能重建自己的摘要），删除仍要求 `can_write`。
- `query_records`：`GET /knowledge/search` 是只读入口但会记录查询台账；允许
  `actor_id = 当前用户` 的写入，删除仍要求 `can_write`。
- 只读表（`recipes` / `tools` 及版本表、`recipe_runs` / `tool_calls`）只有 SELECT
  policy，写操作本来就被 RLS 拒绝；`topic_stances` 无 `workspace_id` 由应用层负责；
  热榜公共表（`hotlist_sources` / `hotlist_items` / `hotlist_snapshots`）无
  `workspace_id`，有意不开 RLS。
- `recommendation_events`（0087 建表时漏了 RLS，0088 补齐）：开启 RLS、加
  workspace policy 与写/删守卫，并只给 `xing_app` `SELECT, INSERT`（append-only，
  回收 UPDATE/DELETE/TRUNCATE）。埋点写失败在推荐路由里被吞掉并记日志，不影响读。

理由：漏写 `require()` 是**必然会发生的**人为错误（新增路由时最容易忘），而
VIEWER 写穿是数据事故。让数据库成为最后一道不会忘的防线。

### 2.5.1 邮箱验证准入

邮箱验证不拦截登录（注册后先进入应用体验），但会拦截两个容易刷资源的动作：
邀请成员（含重发邀请）与创建第二个及以后的工作区。邀请人在 `create_invite` /
`resend_invite` 中校验 `email_verified_at`；`workspace_service.create_workspace`
在用户未验证且已有工作区成员记录时返回 403 `EMAIL_NOT_VERIFIED`。开发身份
（`core/dev_identity.py`）在创建 / 补齐 dev 用户时自动写入 `email_verified_at`，
避免本地与测试环境被这条规则挡住。GitHub 登录用户的邮箱由第三方验证，注册时
直接写入 `email_verified_at`。

### 2.6 GitHub 登录：账号归并规则

GitHub 返回的邮箱是平台验证过的，因此：

- GitHub 登录时邮箱已存在 → **直接登录该账号并绑定** `user_oauth_accounts`。
  不做「请先用密码登录再绑定」，那会让用 GitHub 注册过的用户永远回不来。
- 已登录状态下绑定 GitHub → 若该 GitHub 已绑到别的账号，返回 409，不静默转移。
- GitHub 未提供已验证邮箱（只有 `@users.noreply.github.com` 或全私有）→ 拒绝登录，
  提示先设置公开邮箱。凭空编一个邮箱会污染账号体系。
- 用 GitHub 注册的账号 `password_hash` 为空：登录页提示「此账号使用 GitHub 登录」，
  并允许在设置里补设密码。

授权流程由 `services/oauth.py` 统一封装，使用 Authlib 的 `AsyncOAuth2Client`。
不引 `starlette_client` 集成层：它把 state / code_verifier 放进 `request.session`，
需要额外 Cookie 与 `SessionMiddleware`；本项目继续用 Redis 存 state，5 分钟有效、
`GETDEL` 一次性消费，多实例天然可用。

GitHub 也开 PKCE（`S256`）。它是机密客户端，PKCE 不是必需，但成本为零，
能多挡一层授权码拦截；`code_verifier` 与 state 存在同一个 Redis 值里。

桌面端不注册自定义协议。GitHub OAuth App 只有一个回调地址，所以桌面流程
复用网页回调：`desktop/start` 把 `http://127.0.0.1:<随机端口>/callback` 记进
state；网页回调不种 Cookie，而是把 `code + verifier` 封成 60 秒一次性 ticket，
302 到该回环地址；桌面端再用 ticket 调 `desktop/exchange` 换服务端会话。
ticket 只能消费一次，session token 从不出现在 URL 里。

### 2.7 邮件：provider 抽象，开发期进控制台

`services/mail.py` 三个实现：`console`（打印链接 + 在 `/dev/mailbox` 可查）、
`smtp`（`aiosmtplib`）。开发期不能因为「没有 SMTP」卡住注册。

`auth_tokens` 表存邮箱验证与找回密码两类 token；工作区邀请单独存在
`workspace_invites`（需要按工作区查询、去重、撤销与重发）：

| 用途 | 存储 | 有效期 | 一次性 / 备注 |
| --- | --- | --- | --- |
| `VERIFY_EMAIL` | `auth_tokens` | 24h | 是 |
| `RESET_PASSWORD` | `auth_tokens` | 1h | 是 |
| 工作区邀请 | `workspace_invites` | 7d | 是；可撤销、重发、归档工作区不消费 |

两类表都只存 token 的 SHA-256，明文只出现在返回的链接 / 邮件里。发送接口一律
返回 202（不暴露邮箱是否存在）。邀请细节：

- 同一工作区同一邮箱只允许一张未处理的 pending 邀请（部分唯一索引含
  `lower(email)`）；过期 pending 在重新邀请时先标记 `revoked_at` 再插入新行。
- `GET /workspaces/{id}/invites` 只返回未过期、未撤销、未接受的邀请。
- `POST /workspaces/{id}/invites/{invite_id}/resend` 轮换 `token_hash` 与
  `expires_at`（旧链接立刻失效），同样要求邀请人邮箱已验证。
- 接受邀请在 `SECURITY DEFINER` 函数 `app.accept_invite` 内校验邮箱匹配、未撤销、
  未使用、未过期，以及工作区不能是 `ARCHIVED`；归档时返回 `WORKSPACE_ARCHIVED`
  且不写 `accepted_at`，恢复 `ACTIVE` 后同一张邀请仍可接受。

### 2.8 限流：自写 Redis 滑动窗口

`core/ratelimit.py`，`INCR` + `EXPIRE`，约 40 行。不引 slowapi（要挂中间件、
全局状态、和现有错误契约不一致）。

| 场景 | 维度 | 阈值 |
| --- | --- | --- |
| 登录失败 | email + IP | 5 次 / 15 分钟，之后指数退避 |
| 注册 | IP | 10 次 / 小时 |
| 发验证/重置邮件 | email | 3 次 / 小时 |
| 接受邀请失败 | IP | 20 次 / 小时 |

### 2.9 CSRF

Cookie 认证必须考虑。三道：`SameSite=Lax`、JSON Content-Type 触发预检、
`Origin` 校验中间件（对非 GET 且带会话 Cookie 的请求，Origin 必须在
`CORS_ORIGINS` 白名单里）。不引入 CSRF token——对本项目是纯增量复杂度。

---

## 3. 表结构

```
users
  + password_hash        text NULL          -- NULL = 仅第三方登录 / 待重置
  + email_verified_at    timestamptz NULL
  + status               text NOT NULL DEFAULT 'ACTIVE'  -- ACTIVE / SUSPENDED / DELETED
  + last_login_at        timestamptz NULL

user_sessions
  id, user_id, token_hash(unique), auth_method, user_agent, ip,
  created_at, last_seen_at, expires_at, revoked_at

auth_tokens
  id, user_id, purpose, token_hash(unique), payload jsonb,
  created_at, expires_at, used_at

user_oauth_accounts
  id, user_id, provider, provider_user_id, email, created_at
  UNIQUE(provider, provider_user_id)

workspace_invites
  id, workspace_id, email, role, token_hash(unique),
  invited_by, created_at, expires_at, accepted_at, accepted_by, revoked_at
  -- 部分唯一索引：workspace_id + lower(email)，WHERE accepted_at IS NULL AND revoked_at IS NULL
```

`user_sessions` / `auth_tokens` / `user_oauth_accounts` **不开 RLS**：它们是用户级
对象，跨工作区，RLS 的 `workspace_id` 维度表达不了。应用层严格按 `user_id` 过滤，
和 `workspaces` 的处理方式一致。

`workspace_invites` 开 RLS（有 `workspace_id`）。

---

## 4. 接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/auth/register` | 邮箱 + 密码 + 显示名，返回会话并自动建首个工作区 |
| POST | `/auth/login` | 邮箱 + 密码 |
| POST | `/auth/logout` | 撤销当前会话 |
| GET | `/auth/me` | 当前用户 + 工作区列表（含 role）+ 权限集合 |
| PATCH | `/auth/me` | 改显示名 / 头像 |
| POST | `/auth/password` | 改密码（需旧密码），撤销其他会话 |
| POST | `/auth/verify-email` | 消费 VERIFY_EMAIL token |
| POST | `/auth/resend-verification` | 重发验证邮件 |
| POST | `/auth/forgot-password` | 发重置邮件（永远 202） |
| POST | `/auth/reset-password` | 消费 RESET_PASSWORD token，撤销全部会话 |
| GET | `/auth/sessions` | 我的登录设备 |
| DELETE | `/auth/sessions/{id}` | 踢掉某个设备 |
| POST | `/auth/sessions/revoke-all` | 退出除当前设备外的全部会话（当前会话保留） |
| GET | `/workspaces` | 我的工作区；`?include_archived=true` 包含已归档工作区 |
| PATCH | `/workspaces/{id}` | 改名 / 归档 / 恢复（服务层校验 `workspace:update`，允许恢复归档） |
| DELETE | `/workspaces/{id}` | 删除工作区（仅 OWNER；归档后也可删除） |
| POST | `/workspaces/{id}/leave` | 主动离开工作区（任意成员；最后一个 OWNER 返回 409） |
| POST | `/workspaces/{id}/invites/{invite_id}/resend` | 重发并轮换邀请 token / 有效期 |
| POST | `/invites/{token}/accept` | 接受邀请（归档工作区返回 410，不消费邀请） |
| GET | `/auth/oauth/{provider}/start` | 302 到第三方（当前 `github`） |
| GET | `/auth/oauth/{provider}/callback` | 网页回调；桌面流程在这里转成回环 ticket |
| POST | `/auth/oauth/{provider}/desktop/start` | 桌面端生成授权 URL，登记回环地址 |
| POST | `/auth/oauth/{provider}/desktop/exchange` | 桌面端用一次性 ticket 换会话 |

错误码（沿用 problem+json）：

- `INVALID_CREDENTIALS` 401 —— 邮箱不存在与密码错误同一句
- `EMAIL_NOT_VERIFIED` 403 —— 仅拦截「邀请成员 / 重发邀请 / 已有工作区后再建工作区」，不拦登录
- `ACCOUNT_SUSPENDED` 403
- `RATE_LIMITED` 429
- `FORBIDDEN` 403 —— 角色权限不足，`details.permission` 说明缺哪个
- `WORKSPACE_ARCHIVED` 410 —— 归档工作区的业务接口与接受邀请
- `LAST_OWNER` 409 —— 最后一个 OWNER 不能离开工作区
- `INVITE_NOT_FOUND` 404 / `INVITE_PENDING` 409 / `INVITE_ACCEPTED` 409 /
  `INVITE_EXPIRED` 410 / `INVITE_EMAIL_MISMATCH` 403

---

## 5. 前端

- `stores/auth.ts`：`me`（user + workspaces + role + permissions），启动拉一次。
- 路由守卫：未登录 → `/login?next=<path>`；已登录访问 `/login` → 回 `next` 或 `/`。
- `api/client.ts`：`credentials: 'include'`；401 且不是 `/auth/*` → 清 store → 跳登录。
- 权限只用于隐藏 UI（`useCan('content:approve')`），**不作为安全边界**。
- 页面：`LoginView`（登录 / 注册 / 忘记密码 / 重置密码 / 邮箱验证，token 由表单
  粘贴或 `?reset=` / `?verify=` / `?forgot=1` 查询参数带入）、`SettingsView`（账号：
  显示名、邮箱验证状态与重发、改密、登录设备与「退出其他设备」；工作区：新建 / 改名 /
  归档 / 恢复已归档工作区 / 删除 / 离开 / 转让所有权；成员与邀请：邀请、改角色、
  移除、转让、重发 / 撤销邀请、粘贴邀请 token 接受）、`LibraryView` 等资产页里的
  `ResourcePermissionsModal.vue`（内容级 / 集合级 ACL）。
- **独立邮件落地页未做**：`router.ts` 没有 `/invite`、`/verify-email`、
  `/reset-password` 路由；后端邮件链接使用 `app_public_base_url` 拼接这些路径，
  桌面端目前通过登录页 / 设置页的 token 输入完成验证、重置与接受邀请。
- `SettingsView` 挂在 `/settings`，**不带 wsId** —— 账号是跨租户的。守卫对
  `meta.account` 放行，同时仍读一次工作区列表，否则侧栏停在等待态。
- GitHub **绑定 / 解绑 UI 未做**：`user_oauth_accounts` 已建表、登录时也会写入，
  但缺「列出我的绑定」「解绑」两个接口。当前只支持用 GitHub 登录，不支持事后绑定。


---

## 6. 落地顺序

| 阶段 | 内容 | 完成判据 |
| --- | --- | --- |
| A | 迁移 + 密码/会话/邮件服务 + `/auth` + 替换 deps | 后端测试全绿，注册→登录→访问业务接口跑通 |
| B | 前端登录页 + auth store + 守卫 + 401 | 未登录被挡、登录后正常、刷新不掉线 |
| C | `authz.py` + `WorkspaceContext` + 各路由接 `require()` + RLS `can_write` | VIEWER 写接口返回 403，库层也拒绝 |
| D | 邀请链接 + 成员管理 | 邀请→接受→成为成员→按角色受限 |
| E | 邮箱验证 / 找回密码全链路 | console 邮件可点通，改密后旧会话失效 |

---

## 7. 明确不做

- **不做 JWT、不做 refresh token**：见 §2.1。
- **不做跨租户平台管理员**：运营后台另起一张 `platform_admins` 表与独立路由，
  不往业务角色里塞 `SUPER_ADMIN`，否则每处 `require()` 都要多一个分支。
- **不做跨工作区的资源分享**：资源级 ACL（「这篇稿只给甲看」）已在同一工作区内
  实现（见 §2.4 / §2.5），但不作为跨租户边界；跨工作区仍一律拒绝。
- **不做 2FA**：留到有真实付费用户之后。
- **不做密码历史 / 定期强制换密**：NIST 已明确不建议，收益为负。
