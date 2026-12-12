# 认证与权限设计

一句话：**认证靠服务端会话，授权靠工作区角色，跨租户靠 RLS 兜底。**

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

- 不能移除或降级**最后一个 OWNER**（服务层检查，且带行锁）。
- ADMIN 不能改 OWNER 的角色，也不能移除 OWNER。
- 角色取值由 CHECK 约束守护，应用层只做映射，不做自由字符串比较。

`WorkspaceContext` 依赖（替换现在裸的 `WorkspaceId`）在绑定 RLS 的同一次查询里
取回 role，多一次唯一索引查找，成本可忽略。

### 2.5 双保险：RLS 也要认角色

应用层挡一次，RLS 再挡一次写。新增 `app.can_write(workspace_id)`：角色属于
OWNER/ADMIN/EDITOR 才返回 true，加到各表 policy 的 `WITH CHECK` 上。

理由：漏写 `require()` 是**必然会发生的**人为错误（新增路由时最容易忘），而
VIEWER 写穿是数据事故。让数据库成为最后一道不会忘的防线，代价是 16 张表的
policy 改一次。

读不加角色限制——同租户内 VIEWER 能读所有内容是产品语义。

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

两类 token 共用 `auth_tokens` 表：

| purpose | 有效期 | 一次性 |
| --- | --- | --- |
| `VERIFY_EMAIL` | 24h | 是 |
| `RESET_PASSWORD` | 1h | 是 |
| `INVITE` | 7d | 是 |

同样只存 SHA-256。发送接口一律返回 200（不暴露邮箱是否存在）。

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
  invited_by, created_at, expires_at, accepted_at, accepted_by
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
| POST | `/auth/forgot-password` | 发重置邮件（永远 200） |
| POST | `/auth/reset-password` | 消费 RESET_PASSWORD token，撤销全部会话 |
| GET | `/auth/sessions` | 我的登录设备 |
| DELETE | `/auth/sessions/{id}` | 踢掉某个设备 |
| GET | `/auth/oauth/{provider}/start` | 302 到第三方（当前 `github`） |
| GET | `/auth/oauth/{provider}/callback` | 网页回调；桌面流程在这里转成回环 ticket |
| POST | `/auth/oauth/{provider}/desktop/start` | 桌面端生成授权 URL，登记回环地址 |
| POST | `/auth/oauth/{provider}/desktop/exchange` | 桌面端用一次性 ticket 换会话 |

错误码（沿用 problem+json）：

- `INVALID_CREDENTIALS` 401 —— 邮箱不存在与密码错误同一句
- `EMAIL_NOT_VERIFIED` 403 —— 仅拦截「邀请成员 / 超量建工作区」，不拦登录
- `ACCOUNT_SUSPENDED` 403
- `RATE_LIMITED` 429
- `FORBIDDEN` 403 —— 角色权限不足，`details.permission` 说明缺哪个

---

## 5. 前端

- `stores/auth.ts`：`me`（user + workspaces + role + permissions），启动拉一次。
- 路由守卫：未登录 → `/login?next=<path>`；已登录访问 `/login` → 回 `next` 或 `/`。
- `api/client.ts`：`credentials: 'include'`；401 且不是 `/auth/*` → 清 store → 跳登录。
- 权限只用于隐藏 UI（`useCan('content:approve')`），**不作为安全边界**。
- 页面：`LoginView`（登录 / 注册 / 忘记密码三态）、`SettingsView`（账号：显示名、
  邮箱验证状态与重发、改密、登录设备）、`MembersView`（成员 + 邀请链接 + 改角色）、
  `InviteView` / `VerifyEmailView` / `ResetPasswordView`（三个邮件落地页）。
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
- **不做细粒度资源级 ACL**（「这篇稿只给甲看」）：当前产品是工作区即边界。
- **不做 2FA**：留到有真实付费用户之后。
- **不做密码历史 / 定期强制换密**：NIST 已明确不建议，收益为负。
