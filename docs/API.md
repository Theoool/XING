# XING API 参考

> **版本** `0.1.0` · **生成时间** 2026-12-13 23:34 中国标准时间
> **覆盖范围** 238 条路径 · 297 个操作 · 266 个 Schema · 17 个业务域
> **机器可读** `GET /openapi.json`（仅 `APP_DEBUG=true`） · **交互式调试** `GET /docs`

本文档由 `scripts/generate_api_doc.py` 直接读取当前 FastAPI 应用生成：端点、参数、请求体、响应结构和鉴权依赖均以代码为准。手写部分只描述跨端点的约定与流程。改完接口后重新运行生成脚本即可，不要手工同步表格。

---

## 目录

- [1. 基础约定](#sec-basics)
- [2. 业务域与端点](#sec-domains)
  - [2.1 系统与元信息（3）](#domain-system)
  - [2.2 认证与账号（17）](#domain-auth)
  - [2.3 工作区与成员（12）](#domain-workspace)
  - [2.4 战略（8）](#domain-strategy)
  - [2.5 IP 档案（14）](#domain-profile)
  - [2.6 外部事件与热点（6）](#domain-intel)
  - [2.7 选题与决策（18）](#domain-topic)
  - [2.8 内容与编辑（28）](#domain-content)
  - [2.9 配图与发布（12）](#domain-publish)
  - [2.10 素材与媒体（51）](#domain-asset)
  - [2.11 创作工作台（38）](#domain-creative)
  - [2.12 知识库与记忆（22）](#domain-knowledge)
  - [2.13 情报采集（22）](#domain-signal)
  - [2.14 智能体与能力（14）](#domain-agent)
  - [2.15 任务与看板（12）](#domain-ops)
  - [2.16 开发辅助（2）](#domain-dev)
  - [2.17 其他（18）](#domain-other)
- [3. 状态与枚举](#sec-enums)
- [4. 端到端示例](#sec-flows)
- [附录 A：数据模型](#sec-schemas)
- [附录 B：错误码目录](#sec-errors)
- [附录 C：重新生成](#sec-regenerate)

---

<a id="sec-basics"></a>
## 1. 基础约定

### 1.1 Base URL

| 环境 | Base URL |
|---|---|
| 本地开发 | `http://localhost:8000` |
| 容器内互访 | `http://api:8000` |
| 桌面端本地代理 | 由 Electron 主进程提供，目标指向上述地址 |

业务接口统一前缀 `/api/v1`。健康检查 `/healthz`、`/readyz` 不带该前缀。认证接口在 `/api/v1/auth`，登录前不需要租户；其余业务接口统一为 `/api/v1/workspaces/{workspace_id}/...`。

### 1.2 请求与响应

- 请求体与响应体都是 JSON，字段名 `snake_case`；`Content-Type: application/json`。文件上传例外，见 1.8。
- 主键为 UUIDv7（时间有序）。时间字段为 ISO-8601 带时区，例如 `2026-12-13T10:30:12.481903+00:00`。
- 金额、分数为 JSON number；空值统一 `null`，不用空字符串占位。
- 列表接口默认直接返回数组，例如 `GET /topics` → `TopicOut[]`。只有键集分页接口返回 `{items, next_cursor}`，见 1.6。
- `204` 表示成功且无响应体；`202` 表示异步受理，响应通常是 `TaskRef`，见 1.7。
- 字段级约束（长度、范围、枚举、格式）在每个接口的“请求体”表和附录 A 中列出。

### 1.3 认证

会话是服务端对象（`user_sessions` 表），客户端持有同一个 token 的两种携带方式：

| 场景 | 携带方式 |
|---|---|
| 浏览器 / Electron | HttpOnly Cookie `xing_session`，`SameSite=Lax`，JS 读不到 |
| 移动端 / 小程序 / 脚本 | `Authorization: Bearer <token>` |

- `POST /auth/login` 的 `remember=true` 签发 30 天会话，否则 12 小时；会话在剩余寿命不足一半时滑动续期。
- `POST /auth/logout` 撤销当前会话，幂等；即使没有有效会话也返回 `204`。
- 邮箱验证链接 24 小时有效，密码重置链接 1 小时有效（以服务端配置为准）。
- GitHub OAuth 支持网页回调与桌面端回环：桌面端先用 `desktop/start` 拿授权 URL，系统浏览器完成后由后端把 code 换成一次性 ticket，再由 `desktop/exchange` 换取会话。
- 开发环境固定账号：`dev@xing.dev` / `xing-dev-2026`，首次启动自动创建，所属工作区 `XING Dev`，角色 OWNER。生产环境不会创建。

**无需登录即可调用的接口**：

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/healthz` | 存活探针 |
| GET | `/readyz` | 就绪探针 |
| POST | `/api/v1/auth/register` | 注册（自动建首个工作区并登录） |
| POST | `/api/v1/auth/login` | 登录 |
| POST | `/api/v1/auth/logout` | 退出登录 |
| POST | `/api/v1/auth/verify-email` | 验证邮箱 |
| POST | `/api/v1/auth/forgot-password` | 发送重置邮件（永远成功） |
| POST | `/api/v1/auth/reset-password` | 用邮件令牌设置新密码 |
| GET | `/api/v1/auth/providers` | 可用的登录方式 |
| GET | `/api/v1/auth/oauth/{provider}/start` | 跳转第三方授权 |
| POST | `/api/v1/auth/oauth/{provider}/desktop/start` | 桌面端发起第三方授权 |
| GET | `/api/v1/auth/oauth/{provider}/callback` | 第三方登录回调 |
| POST | `/api/v1/auth/oauth/{provider}/desktop/exchange` | 桌面端用一次性票据换取会话 |
| GET | `/api/v1/me/model-connections/providers` | 模型厂商预设 |
| GET | `/api/v1/workspaces/{workspace_id}/rss/hot-sources` | 知乎 / 微博热榜源健康检查 |
| POST | `/api/v1/dev/users` | 创建测试用户（仅开发） |
| GET | `/api/v1/dev/mailbox` | 查看开发期发出的邮件 |
| GET | `/api/v1/ping` | Ping |

其余接口都必须携带有效会话；带 `workspace_id` 的接口还要求当前用户是该工作区成员。

### 1.4 权限模型

角色只有四种：`OWNER`、`ADMIN`、`EDITOR`、`VIEWER`。权限矩阵如下（由 `xing.core.authz.ROLE_PERMISSIONS` 生成）：

| 权限 | OWNER | ADMIN | EDITOR | VIEWER |
|---|---|---|---|---|
| `activity:read` | ✓ | ✓ | ✓ | ✓ |
| `agent:use` | ✓ | ✓ | ✓ | — |
| `analytics:cost` | ✓ | ✓ | — | — |
| `analytics:read` | ✓ | ✓ | ✓ | ✓ |
| `content:approve` | ✓ | ✓ | — | — |
| `content:delete` | ✓ | ✓ | ✓ | — |
| `content:publish` | ✓ | ✓ | — | — |
| `content:read` | ✓ | ✓ | ✓ | ✓ |
| `content:write` | ✓ | ✓ | ✓ | — |
| `digest:read` | ✓ | ✓ | ✓ | ✓ |
| `event:write` | ✓ | ✓ | ✓ | — |
| `knowledge:read` | ✓ | ✓ | ✓ | ✓ |
| `knowledge:write` | ✓ | ✓ | ✓ | — |
| `member:invite` | ✓ | ✓ | — | — |
| `member:remove` | ✓ | ✓ | — | — |
| `member:update_role` | ✓ | ✓ | — | — |
| `memory:read` | ✓ | ✓ | ✓ | ✓ |
| `memory:write` | ✓ | ✓ | ✓ | — |
| `profile:read` | ✓ | ✓ | ✓ | ✓ |
| `profile:write` | ✓ | ✓ | ✓ | — |
| `strategy:read` | ✓ | ✓ | ✓ | ✓ |
| `strategy:write` | ✓ | ✓ | — | — |
| `topic:read` | ✓ | ✓ | ✓ | ✓ |
| `topic:write` | ✓ | ✓ | ✓ | — |
| `workspace:delete` | ✓ | — | — | — |
| `workspace:read` | ✓ | ✓ | ✓ | ✓ |
| `workspace:update` | ✓ | ✓ | — | — |

- 租户 ID 只从路径取，不从 header 取；“header 说 A、路径是 B”的越权在结构上不存在。
- 非成员访问工作区：单条资源返回 `404 WORKSPACE_NOT_FOUND`，写入可能由 RLS 映射为 `403 WORKSPACE_FORBIDDEN`，列表可能返回空数组。
- 成员但缺权限：`403 FORBIDDEN`，`details` 带 `permission` 与 `role`。每个接口所需的权限写在详情页的“权限”一行。

### 1.5 错误契约

所有错误返回 `Content-Type: application/problem+json`（RFC 9457）：

```json
{
  "type": "https://xing.local/errors/topic_not_found",
  "title": "TOPIC_NOT_FOUND",
  "status": 404,
  "detail": "选题不存在",
  "code": "TOPIC_NOT_FOUND"
}
```

参数校验失败统一为 `422 VALIDATION_ERROR`，额外带 `details.fields`：

```json
{"code":"VALIDATION_ERROR","status":422,"detail":"请求参数校验失败","details":{"fields":[{"field":"limit","message":"Input should be less than or equal to 100"}]}}
```

数据库错误在全局映射，不泄露 SQL：

| SQLSTATE | HTTP | code | 含义 |
|---|---|---|---|
| 23505 | 409 | `CONFLICT` | 唯一约束冲突，`details.constraint` 给出索引名 |
| 23503 | 422 | `FOREIGN_KEY_VIOLATION` | 引用了不存在的对象 |
| 23502 | 422 | `NOT_NULL_VIOLATION` | 缺必填字段 |
| 23514 | 422 | `CONSTRAINT_VIOLATION` | 违反 CHECK 约束 |
| 42501 | 403 | `WORKSPACE_FORBIDDEN` | RLS 拒绝写入 |
| 其他 | 500 | `DATABASE_ERROR` | `details.sqlstate` 便于排查 |

全部业务错误码（当前共 222 条）按状态码列在[附录 B](#sec-errors)。各业务域开头另有本域高频错误表。

### 1.6 分页

只有两类列表使用键集分页：`GET /workspaces/{id}/events` 与 RSS 运行记录（`/rss/runs`、`/rss/sources/{id}/runs`）。响应结构：

```json
{"items": [ ... ], "next_cursor": "MjAyNi0xMi0xM1QxMDozMDoxMi4"}
```

| 参数 | 说明 |
|---|---|
| `limit` | 1–100，默认 20 |
| `cursor` | 上一页的 `next_cursor`，不透明字符串 |

- `next_cursor=null` 表示没有下一页。游标编码 `(created_at, id)`，不要自己拼，也不要跨数据集复用。
- 其余列表接口用 `limit` 截断、按时间倒序，直接返回数组，没有总数。

### 1.7 异步任务与 SSE

耗时操作返回 `202 Accepted` 与 `TaskRef`：

```json
{"task_id": "019aa1b2-...-...", "dedup_key": "article-brief:..."}
```

随后轮询 `GET /workspaces/{id}/tasks/{task_id}`，必要时读 `/tasks/{task_id}/trail` 查看执行轨迹。任务状态见第 3 节。

Agent 流式接口 `POST /agent/conversations/{id}/messages/stream` 返回 `text/event-stream`，每帧形如 `data: {json}` 后跟空行。事件顺序为 `intent` → `tool` / `tool_result` 若干 → `answer` → `done`；异常时以 `error` 结束。因为请求是 POST，浏览器原生 `EventSource` 不适用，请用 `fetch` 读取流。

### 1.8 文件上传

对象存储直传采用两段式：

1. `POST .../media/upload/presign` 或 `POST .../knowledge/assets/presign` 获取上传 URL 与对象 ID；
2. 客户端直接 `PUT` 文件字节到该 URL；
3. `POST .../upload/{media_id}/commit` 或 `POST .../knowledge/assets/{asset_id}/commit` 收尾入库。

小文件也可走 `POST /assets/import-file`（`multipart/form-data`）一次完成。大小上限以接口返回与 `FILE_TOO_LARGE` 错误为准。

### 1.9 幂等与并发

- `POST /events/ingest` 按 `(workspace_id, source_type, external_id)` 幂等，重复提交不会产生第二行。
- `POST /topics/recommend` 幂等，可安全重试。
- `POST /contents/{id}/approve` 对已 `READY` 的内容幂等。
- 清空回收站必须显式 `confirm=true`；创作会话重挖/重出题需要 `force=true`。
- 版本化对象（战略、IP 档案、内容正文）没有“原地改历史”的接口，回滚=把旧内容复制成新版本。

---

<a id="sec-domains"></a>
## 2. 业务域与端点

每个业务域先给出本域错误码与端点索引，再逐条展开参数、请求体和响应。路径中的 `{workspace_id}` 等为 UUID 路径参数。

<a id="domain-system"></a>
### 2.1 系统与元信息（3 个操作）

健康探针不经过 `/api/v1` 前缀，用于容器编排判断存活与就绪；`ping` 只回显版本。

**端点索引**

| # | 方法 | 路径 | 说明 | 认证 | 权限 |
|---|---|---|---|---|---|
| 1 | GET | [`/healthz`](#op-1) | 存活探针 | 公开 | — |
| 2 | GET | [`/readyz`](#op-2) | 就绪探针 | 公开 | — |
| 3 | GET | [`/api/v1/ping`](#op-3) | Ping | 公开 | — |

<a id="op-1"></a>
#### 1. `GET /healthz` — 存活探针

不触碰任何外部依赖，只证明进程还活着。

**认证** 公开

**响应**

| 状态 | 内容 |
|---|---|
| 200 | map<string, string> |

**错误** 无额外通用错误；本域专有错误见本节开头的错误表。

<a id="op-2"></a>
#### 2. `GET /readyz` — 就绪探针

逐个检查下游依赖。任一不可用返回 503，便于编排层做摘流。

**认证** 公开

**响应**

| 状态 | 内容 |
|---|---|
| 200 | 无响应体 |

**错误** 无额外通用错误；本域专有错误见本节开头的错误表。

<a id="op-3"></a>
#### 3. `GET /api/v1/ping` — Ping

**认证** 公开

**响应**

| 状态 | 内容 |
|---|---|
| 200 | map<string, string> |

**错误** 无额外通用错误；本域专有错误见本节开头的错误表。

---

<a id="domain-auth"></a>
### 2.2 认证与账号（17 个操作）

邮箱密码、会话管理、邮箱验证、密码重置，以及 GitHub OAuth（网页回调与桌面端回环票据）。登录成功后服务端种 HttpOnly Cookie，也接受 `Authorization: Bearer`。

**本域错误码**

| HTTP | code | 说明 |
|---|---|---|
| 400 | `ALREADY_VERIFIED` | 邮箱已经验证过了 |
| 400 | `INVALID_REDIRECT_URI` | 桌面端回调地址必须是 http://127.0.0.1:<端口>/callback |
| 400 | `INVALID_TOKEN` | 链接无效或已被使用 |
| 400 | `OAUTH_STATE` | 登录票据无效，请重新登录 / 登录票据已过期，请重新登录 |
| 400 | `TOKEN_EXPIRED` | 链接已过期，请重新申请 |
| 400 | `TOKEN_USED` | 链接已经被使用过了 |
| 401 | `INVALID_CREDENTIALS` | 邮箱或密码不正确 |
| 401 | `SESSION_EXPIRED` | 登录已过期，请重新登录 |
| 401 | `UNAUTHENTICATED` | 账号不存在 / 登录状态已失效，请重新登录 / 请先登录 |
| 403 | `ACCOUNT_SUSPENDED` | 账号已被停用 / 账号已被停用，请联系管理员 |
| 403 | `INVALID_CURRENT_PASSWORD` | 当前密码不正确 |
| 403 | `OAUTH_EMAIL_REQUIRED` | 该登录方式没有提供已验证的邮箱，请先在对应平台验证邮箱 |
| 403 | `PASSWORD_NOT_SET` | 这个账号没有设置密码，请使用 GitHub 登录或通过邮件重置密码 |
| 404 | `OAUTH_DISABLED` | 未配置该登录方式 / 不支持的登录方式 |
| 404 | `SESSION_NOT_FOUND` | 会话不存在 |
| 404 | `USER_NOT_FOUND` | 用户不存在 |
| 409 | `EMAIL_TAKEN` | 这个邮箱已经注册过了 |
| 409 | `OAUTH_ALREADY_LINKED` | 该第三方账号已绑定其他用户 |
| 422 | `CURRENT_PASSWORD_REQUIRED` | 请输入当前密码 |
| 422 | `INVALID_DISPLAY_NAME` | 显示名不能为空 |
| 422 | `SAME_PASSWORD` | 新密码不能和当前密码相同 |
| 502 | `MAIL_DELIVERY_FAILED` | 邮件发送失败，请稍后重试 |
| 502 | `OAUTH_PROFILE_FAILED` | 读取 GitHub 资料失败 / GitHub 返回的资料缺少用户 ID |
| 503 | `OAUTH_UNAVAILABLE` | 登录服务暂时不可用 |

**端点索引**

| # | 方法 | 路径 | 说明 | 认证 | 权限 |
|---|---|---|---|---|---|
| 4 | POST | [`/api/v1/auth/register`](#op-4) | 注册（自动建首个工作区并登录） | 公开 | — |
| 5 | POST | [`/api/v1/auth/login`](#op-5) | 登录 | 公开 | — |
| 6 | POST | [`/api/v1/auth/logout`](#op-6) | 退出登录 | 公开 | — |
| 7 | GET | [`/api/v1/auth/me`](#op-7) | 当前用户与工作区 | 登录 | — |
| 8 | PATCH | [`/api/v1/auth/me`](#op-8) | 修改个人资料 | 登录 | — |
| 9 | POST | [`/api/v1/auth/password`](#op-9) | 修改密码（踢掉其他设备） | 登录 | — |
| 10 | GET | [`/api/v1/auth/sessions`](#op-10) | 我的登录设备 | 登录 | — |
| 11 | DELETE | [`/api/v1/auth/sessions/{session_id}`](#op-11) | 踢掉某个设备 | 登录 | — |
| 12 | POST | [`/api/v1/auth/verify-email`](#op-12) | 验证邮箱 | 公开 | — |
| 13 | POST | [`/api/v1/auth/resend-verification`](#op-13) | 重发验证邮件 | 登录 | — |
| 14 | POST | [`/api/v1/auth/forgot-password`](#op-14) | 发送重置邮件（永远成功） | 公开 | — |
| 15 | POST | [`/api/v1/auth/reset-password`](#op-15) | 用邮件令牌设置新密码 | 公开 | — |
| 16 | GET | [`/api/v1/auth/providers`](#op-16) | 可用的登录方式 | 公开 | — |
| 17 | GET | [`/api/v1/auth/oauth/{provider}/start`](#op-17) | 跳转第三方授权 | 公开 | — |
| 18 | POST | [`/api/v1/auth/oauth/{provider}/desktop/start`](#op-18) | 桌面端发起第三方授权 | 公开 | — |
| 19 | GET | [`/api/v1/auth/oauth/{provider}/callback`](#op-19) | 第三方登录回调 | 公开 | — |
| 20 | POST | [`/api/v1/auth/oauth/{provider}/desktop/exchange`](#op-20) | 桌面端用一次性票据换取会话 | 公开 | — |

<a id="op-4"></a>
#### 4. `POST /api/v1/auth/register` — 注册（自动建首个工作区并登录）

**认证** 公开

**请求体** · `application/json` · [RegisterRequest](#schema-RegisterRequest)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `email` | string | 是 | — | 格式：email |
| `password` | string | 是 | — | 长度：1–200 |
| `display_name` | string | 是 | — | 长度：1–100 |
| `workspace_name` | string \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 201 | [MeOut](#schema-MeOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-5"></a>
#### 5. `POST /api/v1/auth/login` — 登录

**认证** 公开

**请求体** · `application/json` · [LoginRequest](#schema-LoginRequest)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `email` | string | 是 | — | 格式：email |
| `password` | string | 是 | — | 长度：1–200 |
| `remember` | boolean | 否 | `false` | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [MeOut](#schema-MeOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-6"></a>
#### 6. `POST /api/v1/auth/logout` — 退出登录

**认证** 公开

**响应**

| 状态 | 内容 |
|---|---|
| 204 | 无响应体 |

**错误** 无额外通用错误；本域专有错误见本节开头的错误表。

<a id="op-7"></a>
#### 7. `GET /api/v1/auth/me` — 当前用户与工作区

**认证** 需要登录

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [MeOut](#schema-MeOut) |

**错误** 通用：`401 UNAUTHENTICATED`。本域专有错误见本节开头的错误表。

<a id="op-8"></a>
#### 8. `PATCH /api/v1/auth/me` — 修改个人资料

**认证** 需要登录

**请求体** · `application/json` · [UpdateProfileRequest](#schema-UpdateProfileRequest)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `display_name` | string \| null | 否 | — | — |
| `avatar_url` | string \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [MeOut](#schema-MeOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-9"></a>
#### 9. `POST /api/v1/auth/password` — 修改密码（踢掉其他设备）

**认证** 需要登录

**请求体** · `application/json` · [ChangePasswordRequest](#schema-ChangePasswordRequest)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `current_password` | string \| null | 否 | — | — |
| `new_password` | string | 是 | — | 长度：1–200 |

**响应**

| 状态 | 内容 |
|---|---|
| 204 | 无响应体 |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-10"></a>
#### 10. `GET /api/v1/auth/sessions` — 我的登录设备

**认证** 需要登录

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [xing__schemas__auth__SessionOut](#schema-xing__schemas__auth__SessionOut)[] |

**错误** 通用：`401 UNAUTHENTICATED`。本域专有错误见本节开头的错误表。

<a id="op-11"></a>
#### 11. `DELETE /api/v1/auth/sessions/{session_id}` — 踢掉某个设备

**认证** 需要登录

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `session_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 204 | 无响应体 |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-12"></a>
#### 12. `POST /api/v1/auth/verify-email` — 验证邮箱

**认证** 公开

**请求体** · `application/json` · [VerifyEmailRequest](#schema-VerifyEmailRequest)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `token` | string | 是 | — | 长度：10–200 |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [UserOut](#schema-UserOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-13"></a>
#### 13. `POST /api/v1/auth/resend-verification` — 重发验证邮件

**认证** 需要登录 · **异步** 202 + `TaskRef`

**响应**

| 状态 | 内容 |
|---|---|
| 202 | 无响应体 |

**错误** 通用：`401 UNAUTHENTICATED`。本域专有错误见本节开头的错误表。

<a id="op-14"></a>
#### 14. `POST /api/v1/auth/forgot-password` — 发送重置邮件（永远成功）

**认证** 公开 · **异步** 202 + `TaskRef`

**请求体** · `application/json` · [ForgotPasswordRequest](#schema-ForgotPasswordRequest)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `email` | string | 是 | — | 格式：email |

**响应**

| 状态 | 内容 |
|---|---|
| 202 | 无响应体 |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-15"></a>
#### 15. `POST /api/v1/auth/reset-password` — 用邮件令牌设置新密码

**认证** 公开

**请求体** · `application/json` · [ResetPasswordRequest](#schema-ResetPasswordRequest)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `token` | string | 是 | — | 长度：10–200 |
| `new_password` | string | 是 | — | 长度：1–200 |

**响应**

| 状态 | 内容 |
|---|---|
| 204 | 无响应体 |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-16"></a>
#### 16. `GET /api/v1/auth/providers` — 可用的登录方式

**认证** 公开

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [AuthProvidersOut](#schema-AuthProvidersOut) |

**错误** 无额外通用错误；本域专有错误见本节开头的错误表。

<a id="op-17"></a>
#### 17. `GET /api/v1/auth/oauth/{provider}/start` — 跳转第三方授权

**认证** 公开

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `provider` | path | string | 是 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | 无响应体 |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-18"></a>
#### 18. `POST /api/v1/auth/oauth/{provider}/desktop/start` — 桌面端发起第三方授权

生成授权 URL，并把桌面端回环地址记进 state。

GitHub 只登记了网页回调地址，所以这里仍然走网页回调；后端在回调里
再把 code 封成一次性 ticket，302 到桌面端的 127.0.0.1 回环地址。

**认证** 公开

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `provider` | path | string | 是 | — | — |

**请求体** · `application/json` · [OAuthDesktopStartRequest](#schema-OAuthDesktopStartRequest)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `redirect_uri` | string | 是 | — | 长度：1–300 |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [OAuthDesktopStartOut](#schema-OAuthDesktopStartOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-19"></a>
#### 19. `GET /api/v1/auth/oauth/{provider}/callback` — 第三方登录回调

换取 token、归并账号、建会话，最后 302 回前端。

失败也 302 回登录页并带 ``error``，而不是抛 JSON —— 这是浏览器主导航，
直接展示一坨 problem+json 对用户没有意义。

**认证** 公开

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `provider` | path | string | 是 | — | — |
| `code` | query | string | 否 | `""` | — |
| `state` | query | string | 否 | `""` | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | 无响应体 |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-20"></a>
#### 20. `POST /api/v1/auth/oauth/{provider}/desktop/exchange` — 桌面端用一次性票据换取会话

消费 ticket、换 token、建会话。

请求必须经过桌面端的本地代理，否则 Set-Cookie 会落在 API 域，
Electron 窗口的 127.0.0.1:<随机端口> origin 收不到。

**认证** 公开

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `provider` | path | string | 是 | — | — |

**请求体** · `application/json` · [OAuthDesktopExchangeRequest](#schema-OAuthDesktopExchangeRequest)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `ticket` | string | 是 | — | 长度：20–200 |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [MeOut](#schema-MeOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

---

<a id="domain-workspace"></a>
### 2.3 工作区与成员（12 个操作）

工作区是租户边界；成员接口管理角色、邀请与所有权转让。只有 `POST /invites/{token}/accept` 不在工作区路径下，因为接受邀请时用户可能还不是成员。

**本域错误码**

| HTTP | code | 说明 |
|---|---|---|
| 403 | `FORBIDDEN` | 只有 OWNER 能转让所有权 / 只有 OWNER 能管理 OWNER |
| 403 | `INVITE_EMAIL_MISMATCH` | 这张邀请不是发给当前账号的 |
| 404 | `INVITE_NOT_FOUND` | 邀请不存在或已被处理 / 邀请不存在或已被撤销 |
| 404 | `MEMBER_NOT_FOUND` | 该用户不是这个工作区的成员 |
| 404 | `WORKSPACE_NOT_FOUND` | 工作区不存在或无权访问 |
| 409 | `ALREADY_MEMBER` | 这个邮箱已经是工作区成员了 |
| 409 | `INVITE_ACCEPTED` | 这张邀请已经被使用过了 |
| 409 | `INVITE_PENDING` | 这个邮箱已经有一张待接受的邀请了 |
| 409 | `LAST_OWNER` | 工作区至少要有一个 OWNER |
| 410 | `INVITE_EXPIRED` | 邀请已过期，请让管理员重新发送 |
| 422 | `CANNOT_REMOVE_SELF` | 不能移除自己 |
| 502 | `MAIL_DELIVERY_FAILED` | 邮件发送失败，请稍后重试 |

**端点索引**

| # | 方法 | 路径 | 说明 | 认证 | 权限 |
|---|---|---|---|---|---|
| 21 | GET | [`/api/v1/workspaces`](#op-21) | 我参与的工作区 | 登录 | — |
| 22 | POST | [`/api/v1/workspaces`](#op-22) | 创建工作区 | 登录 | — |
| 23 | GET | [`/api/v1/workspaces/{workspace_id}`](#op-23) | 工作区详情 | 登录 | 成员 |
| 24 | PATCH | [`/api/v1/workspaces/{workspace_id}`](#op-24) | 更新工作区 | 登录 | 成员 |
| 25 | GET | [`/api/v1/workspaces/{workspace_id}/members`](#op-25) | 成员列表 | 登录 | 成员 |
| 26 | PATCH | [`/api/v1/workspaces/{workspace_id}/members/{user_id}`](#op-26) | 改成员角色 | 登录 | `member:update_role` |
| 27 | DELETE | [`/api/v1/workspaces/{workspace_id}/members/{user_id}`](#op-27) | 移除成员 | 登录 | `member:update_role` |
| 28 | POST | [`/api/v1/workspaces/{workspace_id}/members/{user_id}/transfer-ownership`](#op-28) | 转让所有权 | 登录 | `member:update_role` |
| 29 | GET | [`/api/v1/workspaces/{workspace_id}/invites`](#op-29) | 待接受的邀请 | 登录 | `member:invite` |
| 30 | POST | [`/api/v1/workspaces/{workspace_id}/invites`](#op-30) | 创建邀请链接 | 登录 | `member:invite` |
| 31 | DELETE | [`/api/v1/workspaces/{workspace_id}/invites/{invite_id}`](#op-31) | 撤销邀请 | 登录 | `member:invite` |
| 32 | POST | [`/api/v1/invites/{token}/accept`](#op-32) | 接受邀请 | 登录 | — |

<a id="op-21"></a>
#### 21. `GET /api/v1/workspaces` — 我参与的工作区

**认证** 需要登录

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `include_archived` | query | boolean | 否 | `false` | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [WorkspaceOut](#schema-WorkspaceOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-22"></a>
#### 22. `POST /api/v1/workspaces` — 创建工作区

**认证** 需要登录

**请求体** · `application/json` · [WorkspaceCreate](#schema-WorkspaceCreate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `name` | string | 是 | — | 长度：1–100 |

**响应**

| 状态 | 内容 |
|---|---|
| 201 | [WorkspaceOut](#schema-WorkspaceOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-23"></a>
#### 23. `GET /api/v1/workspaces/{workspace_id}` — 工作区详情

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [WorkspaceOut](#schema-WorkspaceOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-24"></a>
#### 24. `PATCH /api/v1/workspaces/{workspace_id}` — 更新工作区

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [WorkspaceUpdate](#schema-WorkspaceUpdate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `name` | string \| null | 否 | — | — |
| `status` | string \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [WorkspaceOut](#schema-WorkspaceOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-25"></a>
#### 25. `GET /api/v1/workspaces/{workspace_id}/members` — 成员列表

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [MemberOut](#schema-MemberOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-26"></a>
#### 26. `PATCH /api/v1/workspaces/{workspace_id}/members/{user_id}` — 改成员角色

**认证** 需要登录 · 权限 `member:update_role`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `user_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [MemberRoleUpdate](#schema-MemberRoleUpdate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `role` | string | 是 | — | 枚举：`ADMIN` / `EDITOR` / `VIEWER` |

**响应**

| 状态 | 内容 |
|---|---|
| 204 | 无响应体 |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-27"></a>
#### 27. `DELETE /api/v1/workspaces/{workspace_id}/members/{user_id}` — 移除成员

**认证** 需要登录 · 权限 `member:update_role`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `user_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 204 | 无响应体 |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-28"></a>
#### 28. `POST /api/v1/workspaces/{workspace_id}/members/{user_id}/transfer-ownership` — 转让所有权

**认证** 需要登录 · 权限 `member:update_role`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `user_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 204 | 无响应体 |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-29"></a>
#### 29. `GET /api/v1/workspaces/{workspace_id}/invites` — 待接受的邀请

**认证** 需要登录 · 权限 `member:invite`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [InviteOut](#schema-InviteOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-30"></a>
#### 30. `POST /api/v1/workspaces/{workspace_id}/invites` — 创建邀请链接

**认证** 需要登录 · 权限 `member:invite`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [InviteCreate](#schema-InviteCreate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `email` | string | 是 | — | 格式：email |
| `role` | string | 否 | `"EDITOR"` | 枚举：`ADMIN` / `EDITOR` / `VIEWER` |

**响应**

| 状态 | 内容 |
|---|---|
| 201 | [InviteCreatedOut](#schema-InviteCreatedOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-31"></a>
#### 31. `DELETE /api/v1/workspaces/{workspace_id}/invites/{invite_id}` — 撤销邀请

**认证** 需要登录 · 权限 `member:invite`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `invite_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 204 | 无响应体 |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-32"></a>
#### 32. `POST /api/v1/invites/{token}/accept` — 接受邀请

**认证** 需要登录

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `token` | path | string | 是 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [InviteAcceptedOut](#schema-InviteAcceptedOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

---

<a id="domain-strategy"></a>
### 2.4 战略（8 个操作）

战略是版本化对象。修改配置必须“新增版本”，不能原地覆盖；同一工作区同时最多一条 `ACTIVE` 战略。

**本域错误码**

| HTTP | code | 说明 |
|---|---|---|
| 404 | `NO_ACTIVE_STRATEGY` | 当前没有生效中的战略 |
| 404 | `STRATEGY_NOT_FOUND` | 战略不存在 |
| 409 | `STRATEGY_ARCHIVED` | 已归档的战略不能新增版本 / 已归档的战略不能激活 |

**端点索引**

| # | 方法 | 路径 | 说明 | 认证 | 权限 |
|---|---|---|---|---|---|
| 33 | GET | [`/api/v1/workspaces/{workspace_id}/strategies`](#op-33) | 战略列表 | 登录 | 成员 |
| 34 | POST | [`/api/v1/workspaces/{workspace_id}/strategies`](#op-34) | 创建战略 | 登录 | `strategy:write` |
| 35 | GET | [`/api/v1/workspaces/{workspace_id}/strategy`](#op-35) | 当前生效战略 | 登录 | 成员 |
| 36 | GET | [`/api/v1/workspaces/{workspace_id}/strategies/{strategy_id}`](#op-36) | 战略详情 | 登录 | 成员 |
| 37 | PATCH | [`/api/v1/workspaces/{workspace_id}/strategies/{strategy_id}`](#op-37) | 重命名战略 | 登录 | `strategy:write` |
| 38 | GET | [`/api/v1/workspaces/{workspace_id}/strategies/{strategy_id}/versions`](#op-38) | 战略版本历史 | 登录 | 成员 |
| 39 | POST | [`/api/v1/workspaces/{workspace_id}/strategies/{strategy_id}/versions`](#op-39) | 新增战略版本 | 登录 | `strategy:write` |
| 40 | POST | [`/api/v1/workspaces/{workspace_id}/strategies/{strategy_id}/activate`](#op-40) | 激活战略 | 登录 | `strategy:write` |

<a id="op-33"></a>
#### 33. `GET /api/v1/workspaces/{workspace_id}/strategies` — 战略列表

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [StrategyOut](#schema-StrategyOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-34"></a>
#### 34. `POST /api/v1/workspaces/{workspace_id}/strategies` — 创建战略

**认证** 需要登录 · 权限 `strategy:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [StrategyCreate](#schema-StrategyCreate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `name` | string | 是 | — | 长度：1–100 |
| `strategy_config` | object | 否 | — | — |
| `change_summary` | string \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 201 | [StrategyOut](#schema-StrategyOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-35"></a>
#### 35. `GET /api/v1/workspaces/{workspace_id}/strategy` — 当前生效战略

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [StrategyOut](#schema-StrategyOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-36"></a>
#### 36. `GET /api/v1/workspaces/{workspace_id}/strategies/{strategy_id}` — 战略详情

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `strategy_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [StrategyOut](#schema-StrategyOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-37"></a>
#### 37. `PATCH /api/v1/workspaces/{workspace_id}/strategies/{strategy_id}` — 重命名战略

只改名字。配置必须走「新增版本」，否则历史版本会指向被改过的内容。

**认证** 需要登录 · 权限 `strategy:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `strategy_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [StrategyUpdate](#schema-StrategyUpdate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `name` | string | 是 | — | 长度：1–100 |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [StrategyOut](#schema-StrategyOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-38"></a>
#### 38. `GET /api/v1/workspaces/{workspace_id}/strategies/{strategy_id}/versions` — 战略版本历史

只读。战略版本不可修改，要「回滚」只能把旧配置复制成新版本。

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `strategy_id` | path | string | 是 | — | 格式：uuid |
| `limit` | query | integer | 否 | `20` | 取值：1–100 |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [StrategyVersionListOut](#schema-StrategyVersionListOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-39"></a>
#### 39. `POST /api/v1/workspaces/{workspace_id}/strategies/{strategy_id}/versions` — 新增战略版本

**认证** 需要登录 · 权限 `strategy:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `strategy_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [StrategyVersionCreate](#schema-StrategyVersionCreate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `strategy_config` | object | 是 | — | — |
| `change_summary` | string \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 201 | [StrategyOut](#schema-StrategyOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-40"></a>
#### 40. `POST /api/v1/workspaces/{workspace_id}/strategies/{strategy_id}/activate` — 激活战略

**认证** 需要登录 · 权限 `strategy:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `strategy_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [StrategyOut](#schema-StrategyOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

---

<a id="domain-profile"></a>
### 2.5 IP 档案（14 个操作）

一个工作区一份 IP 档案，档案本身版本化；内容支柱、风格档案、证据画像与观点分析都挂在档案下。

**本域错误码**

| HTTP | code | 说明 |
|---|---|---|
| 404 | `OPINION_ANALYSIS_NOT_FOUND` | 还没有观点分析结果 |
| 404 | `PILLAR_NOT_FOUND` | 内容支柱不存在 |
| 404 | `PROFILE_NOT_FOUND` | IP Profile 不存在 / 还没有建立 IP Profile |
| 404 | `TASK_NOT_FOUND` | 任务不存在 |
| 409 | `NO_ASSETS` | 至少需要导入一篇资产 |
| 409 | `PILLAR_EXISTS` | 已经有同名支柱了 |
| 409 | `PROFILE_EXISTS` | 这个工作区已经有 IP Profile 了 |
| 409 | `PROFILE_VERSION_MISSING` | 当前版本快照缺失，无法增量修改，请整体提交一次 |
| 409 | `TASK_NOT_CANCELLABLE` | 任务已结束，无法取消 |
| 409 | `TASK_NOT_RETRYABLE` | 只有失败或已取消的任务可以重试；成功任务请新建任务 |
| 422 | `FIELD_REQUIRED` | name 不能为空 |
| 422 | `NOTHING_TO_CHANGE` | 没有提供任何要修改的字段 |

**端点索引**

| # | 方法 | 路径 | 说明 | 认证 | 权限 |
|---|---|---|---|---|---|
| 41 | POST | [`/api/v1/workspaces/{workspace_id}/ip-profiles`](#op-41) | 建立 IP 档案 | 登录 | `profile:write` |
| 42 | GET | [`/api/v1/workspaces/{workspace_id}/ip-profiles/current`](#op-42) | 当前 IP 档案（含在用支柱） | 登录 | 成员 |
| 43 | POST | [`/api/v1/workspaces/{workspace_id}/ip-profiles/style-profile`](#op-43) | 生成写作风格档案 | 登录 | `profile:write` |
| 44 | POST | [`/api/v1/workspaces/{workspace_id}/ip-profiles/derive-evidence`](#op-44) | 从资产反推带字段证据的画像 | 登录 | `profile:write` |
| 45 | POST | [`/api/v1/workspaces/{workspace_id}/ip-profiles/opinion-analysis`](#op-45) | 生成观点聚类与变化分析 | 登录 | `profile:write` |
| 46 | GET | [`/api/v1/workspaces/{workspace_id}/ip-profiles/opinion-analysis`](#op-46) | 最新观点聚类与变化分析 | 登录 | 成员 |
| 47 | GET | [`/api/v1/workspaces/{workspace_id}/ip-profiles/opinion-map`](#op-47) | 观点地图 | 登录 | 成员 |
| 48 | PATCH | [`/api/v1/workspaces/{workspace_id}/ip-profiles/{profile_id}`](#op-48) | 增量修改（生成新版本） | 登录 | `profile:write` |
| 49 | GET | [`/api/v1/workspaces/{workspace_id}/ip-profiles/{profile_id}/versions`](#op-49) | 档案版本历史 | 登录 | 成员 |
| 50 | POST | [`/api/v1/workspaces/{workspace_id}/ip-profiles/{profile_id}/versions`](#op-50) | 新增档案版本（整体替换） | 登录 | `profile:write` |
| 51 | GET | [`/api/v1/workspaces/{workspace_id}/ip-profiles/{profile_id}/pillars`](#op-51) | 内容支柱列表 | 登录 | 成员 |
| 52 | POST | [`/api/v1/workspaces/{workspace_id}/ip-profiles/{profile_id}/pillars`](#op-52) | 新增内容支柱 | 登录 | `profile:write` |
| 53 | PATCH | [`/api/v1/workspaces/{workspace_id}/ip-profiles/{profile_id}/pillars/{pillar_id}`](#op-53) | 修改内容支柱 | 登录 | `profile:write` |
| 54 | DELETE | [`/api/v1/workspaces/{workspace_id}/ip-profiles/{profile_id}/pillars/{pillar_id}`](#op-54) | 归档内容支柱（不删行） | 登录 | `profile:write` |

<a id="op-41"></a>
#### 41. `POST /api/v1/workspaces/{workspace_id}/ip-profiles` — 建立 IP 档案

一个工作区一条。第二条返回 409 而不是覆盖 —— 覆盖会悄悄丢掉历史。

**认证** 需要登录 · 权限 `profile:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [ProfileCreate](#schema-ProfileCreate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `display_name` | string | 是 | — | 长度：1–100 |
| `headline` | string \| null | 否 | — | — |
| `bio` | string \| null | 否 | — | — |
| `domain` | string \| null | 否 | — | — |
| `positioning` | string \| null | 否 | — | — |
| `differentiation` | string \| null | 否 | — | — |
| `target_audience` | string \| null | 否 | — | — |
| `audience_pain` | string \| null | 否 | — | — |
| `business_goal` | string \| null | 否 | — | — |
| `voice` | object | 否 | — | — |
| `change_summary` | string \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 201 | [ProfileOut](#schema-ProfileOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-42"></a>
#### 42. `GET /api/v1/workspaces/{workspace_id}/ip-profiles/current` — 当前 IP 档案（含在用支柱）

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [ProfileDetailOut](#schema-ProfileDetailOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-43"></a>
#### 43. `POST /api/v1/workspaces/{workspace_id}/ip-profiles/style-profile` — 生成写作风格档案

**认证** 需要登录 · 权限 `profile:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [ProfileDeriveRequest](#schema-ProfileDeriveRequest)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `asset_ids` | string[] \| null | 否 | — | — |
| `instruction` | string \| null | 否 | — | — |
| `change_summary` | string | 否 | `"从资产反推的草稿"` | 长度：1–200 |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [StyleProfileOut](#schema-StyleProfileOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-44"></a>
#### 44. `POST /api/v1/workspaces/{workspace_id}/ip-profiles/derive-evidence` — 从资产反推带字段证据的画像

**认证** 需要登录 · 权限 `profile:write` · **异步** 202 + `TaskRef`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [ProfileDeriveRequest](#schema-ProfileDeriveRequest)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `asset_ids` | string[] \| null | 否 | — | — |
| `instruction` | string \| null | 否 | — | — |
| `change_summary` | string | 否 | `"从资产反推的草稿"` | 长度：1–200 |

**响应**

| 状态 | 内容 |
|---|---|
| 202 | [TaskRef](#schema-TaskRef) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-45"></a>
#### 45. `POST /api/v1/workspaces/{workspace_id}/ip-profiles/opinion-analysis` — 生成观点聚类与变化分析

**认证** 需要登录 · 权限 `profile:write` · **异步** 202 + `TaskRef`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [ProfileDeriveRequest](#schema-ProfileDeriveRequest)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `asset_ids` | string[] \| null | 否 | — | — |
| `instruction` | string \| null | 否 | — | — |
| `change_summary` | string | 否 | `"从资产反推的草稿"` | 长度：1–200 |

**响应**

| 状态 | 内容 |
|---|---|
| 202 | [TaskRef](#schema-TaskRef) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-46"></a>
#### 46. `GET /api/v1/workspaces/{workspace_id}/ip-profiles/opinion-analysis` — 最新观点聚类与变化分析

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [OpinionAnalysisOut](#schema-OpinionAnalysisOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-47"></a>
#### 47. `GET /api/v1/workspaces/{workspace_id}/ip-profiles/opinion-map` — 观点地图

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `limit` | query | integer | 否 | `100` | 取值：1–500 |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [OpinionPointOut](#schema-OpinionPointOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-48"></a>
#### 48. `PATCH /api/v1/workspaces/{workspace_id}/ip-profiles/{profile_id}` — 增量修改（生成新版本）

只传要改的字段。服务端在行锁内把它合并进当前快照，写成一版新的。

**认证** 需要登录 · 权限 `profile:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `profile_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [ProfilePatch](#schema-ProfilePatch)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `display_name` | string \| null | 否 | — | — |
| `headline` | string \| null | 否 | — | — |
| `bio` | string \| null | 否 | — | — |
| `domain` | string \| null | 否 | — | — |
| `positioning` | string \| null | 否 | — | — |
| `differentiation` | string \| null | 否 | — | — |
| `target_audience` | string \| null | 否 | — | — |
| `audience_pain` | string \| null | 否 | — | — |
| `business_goal` | string \| null | 否 | — | — |
| `voice` | object \| null | 否 | — | — |
| `change_summary` | string | 是 | — | 长度：1–200 |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [ProfileOut](#schema-ProfileOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-49"></a>
#### 49. `GET /api/v1/workspaces/{workspace_id}/ip-profiles/{profile_id}/versions` — 档案版本历史

只读。要「回滚」只能把旧快照当底稿再提交一次，历史本身不动。

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `profile_id` | path | string | 是 | — | 格式：uuid |
| `limit` | query | integer | 否 | `20` | 取值：1–100 |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [ProfileVersionListOut](#schema-ProfileVersionListOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-50"></a>
#### 50. `POST /api/v1/workspaces/{workspace_id}/ip-profiles/{profile_id}/versions` — 新增档案版本（整体替换）

**认证** 需要登录 · 权限 `profile:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `profile_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [ProfileVersionCreate](#schema-ProfileVersionCreate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `snapshot` | [ProfileFields](#schema-ProfileFields) | 是 | — | — |
| `evidence` | map<string, [ProfileEvidenceOut](#schema-ProfileEvidenceOut)[]> | 否 | — | — |
| `evidence_gaps` | string[] | 否 | — | — |
| `change_summary` | string | 是 | — | 长度：1–200 |

**响应**

| 状态 | 内容 |
|---|---|
| 201 | [ProfileOut](#schema-ProfileOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-51"></a>
#### 51. `GET /api/v1/workspaces/{workspace_id}/ip-profiles/{profile_id}/pillars` — 内容支柱列表

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `profile_id` | path | string | 是 | — | 格式：uuid |
| `include_archived` | query | boolean | 否 | `false` | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [PillarOut](#schema-PillarOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-52"></a>
#### 52. `POST /api/v1/workspaces/{workspace_id}/ip-profiles/{profile_id}/pillars` — 新增内容支柱

**认证** 需要登录 · 权限 `profile:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `profile_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [PillarCreate](#schema-PillarCreate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `name` | string | 是 | — | 长度：1–60 |
| `description` | string \| null | 否 | — | — |
| `weight` | number \| string | 否 | `"0.25"` | — |

**响应**

| 状态 | 内容 |
|---|---|
| 201 | [PillarOut](#schema-PillarOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-53"></a>
#### 53. `PATCH /api/v1/workspaces/{workspace_id}/ip-profiles/{profile_id}/pillars/{pillar_id}` — 修改内容支柱

**认证** 需要登录 · 权限 `profile:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `profile_id` | path | string | 是 | — | 格式：uuid |
| `pillar_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [PillarUpdate](#schema-PillarUpdate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `name` | string \| null | 否 | — | — |
| `description` | string \| null | 否 | — | — |
| `weight` | number \| string \| null | 否 | — | — |
| `status` | string \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [PillarOut](#schema-PillarOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-54"></a>
#### 54. `DELETE /api/v1/workspaces/{workspace_id}/ip-profiles/{profile_id}/pillars/{pillar_id}` — 归档内容支柱（不删行）

语义是「不再推荐这个方向」，不是「从没存在过」。

历史选题的 ``fit_reason`` 存的是支柱名字，删行会让那些引用指向虚空；
而支柱又不是版本化对象，没有别的地方能查到它曾经叫什么。

**认证** 需要登录 · 权限 `profile:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `profile_id` | path | string | 是 | — | 格式：uuid |
| `pillar_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 204 | 无响应体 |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

---

<a id="domain-intel"></a>
### 2.6 外部事件与热点（6 个操作）

`events/ingest` 是外部热点进入系统的唯一入口；热点接口读取已聚合/排序的事件视图。

**本域错误码**

| HTTP | code | 说明 |
|---|---|---|
| 404 | `EVENT_NOT_FOUND` | 事件不存在 |
| 404 | `VERDICT_NOT_FOUND` | 线索判定不存在 |

**端点索引**

| # | 方法 | 路径 | 说明 | 认证 | 权限 |
|---|---|---|---|---|---|
| 55 | POST | [`/api/v1/workspaces/{workspace_id}/events/ingest`](#op-55) | 采集事件（幂等） | 登录 | `event:write` |
| 56 | GET | [`/api/v1/workspaces/{workspace_id}/events`](#op-56) | 事件列表（键集分页） | 登录 | 成员 |
| 57 | POST | [`/api/v1/workspaces/{workspace_id}/events/{event_id}/fetch`](#op-57) | 按需抓取正文（lazy fetch） | 登录 | `event:write` |
| 58 | POST | [`/api/v1/workspaces/{workspace_id}/events/{event_id}/clues`](#op-58) | 按需生成线索（单条事件） | 登录 | `content:write` |
| 59 | GET | [`/api/v1/workspaces/{workspace_id}/events/{event_id}`](#op-59) | 事件详情 | 登录 | 成员 |
| 60 | GET | [`/api/v1/workspaces/{workspace_id}/hot-topics`](#op-60) | 与资产匹配的热点 | 登录 | 成员 |

<a id="op-55"></a>
#### 55. `POST /api/v1/workspaces/{workspace_id}/events/ingest` — 采集事件（幂等）

同一 workspace 下 (source_type, external_id) 唯一；重复投递返回 200 并更新原记录。

**认证** 需要登录 · 权限 `event:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [EventIngest](#schema-EventIngest)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `source_type` | string | 是 | — | 枚举：`NEWS` / `SEARCH` / `SOCIAL` / `RSS` / `API` / `MANUAL` / `OTHER` |
| `external_id` | string | 是 | — | 长度：1–255 |
| `title` | string | 是 | — | 长度：1–∞ |
| `summary` | string \| null | 否 | — | — |
| `url` | string \| null | 否 | — | — |
| `source_published_at` | string \| null | 否 | — | — |
| `raw_payload` | object \| null | 否 | — | — |
| `source_platform` | string \| null | 否 | — | — |
| `source_kind` | string \| null | 否 | — | — |
| `feed_kind` | string \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 201 | [EventIngestResult](#schema-EventIngestResult) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-56"></a>
#### 56. `GET /api/v1/workspaces/{workspace_id}/events` — 事件列表（键集分页）

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `limit` | query | integer | 否 | `20` | 取值：1–100 |
| `cursor` | query | string \| null | 否 | — | — |
| `source_type` | query | string \| null | 否 | — | — |
| `q` | query | string \| null | 否 | — | 标题/摘要模糊匹配；标题/摘要模糊匹配 |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [Page_EventOut_](#schema-Page_EventOut_) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-57"></a>
#### 57. `POST /api/v1/workspaces/{workspace_id}/events/{event_id}/fetch` — 按需抓取正文（lazy fetch）

**认证** 需要登录 · 权限 `event:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `event_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [EventFetchOut](#schema-EventFetchOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-58"></a>
#### 58. `POST /api/v1/workspaces/{workspace_id}/events/{event_id}/clues` — 按需生成线索（单条事件）

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `event_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [EventCluesOut](#schema-EventCluesOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-59"></a>
#### 59. `GET /api/v1/workspaces/{workspace_id}/events/{event_id}` — 事件详情

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `event_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [EventOut](#schema-EventOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-60"></a>
#### 60. `GET /api/v1/workspaces/{workspace_id}/hot-topics` — 与资产匹配的热点

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `limit` | query | integer | 否 | `20` | 取值：1–100 |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [HotTopicOut](#schema-HotTopicOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

---

<a id="domain-topic"></a>
### 2.7 选题与决策（18 个操作）

选题链路是“推荐 → 选定/拒绝”，选定会同时写一条决策记录“为什么”。`readiness` 回答能不能选，`chain` 回答七环走到哪。

**本域错误码**

| HTTP | code | 说明 |
|---|---|---|
| 404 | `DECISION_NOT_FOUND` | 决策不存在 |
| 404 | `ITEM_NOT_FOUND` | 没有这条知识 |
| 404 | `LINK_NOT_FOUND` | 这条知识没有挂在这个选题上 |
| 404 | `TASK_NOT_FOUND` | 任务不存在 |
| 404 | `TOPIC_NOT_FOUND` | 选题不存在 / 没有这个选题 |
| 409 | `DECISION_NOT_PROPOSED` | 只有 PROPOSED 状态的决策可以审核 |
| 409 | `NO_ACTIVE_STRATEGY` | 没有生效中的战略（或其当前版本不存在），无法记录决策 / 没有生效中的战略，无法评估选题相关性；请先创建并激活一条战略 |
| 409 | `STEP_NOT_FOUND` | 上游环节还没有成功，不能重跑这一步 |
| 409 | `TASK_NOT_CANCELLABLE` | 任务已结束，无法取消 |
| 409 | `TASK_NOT_RETRYABLE` | 只有失败或已取消的任务可以重试；成功任务请新建任务 |
| 409 | `TOPIC_IN_USE` | 这篇选题已经选定并在写作中，不能直接删除；先处理它对应的资产 |
| 409 | `TOPIC_NOT_SELECTED` | 选题还没选定，不能重跑后续环节 |

**端点索引**

| # | 方法 | 路径 | 说明 | 认证 | 权限 |
|---|---|---|---|---|---|
| 61 | POST | [`/api/v1/workspaces/{workspace_id}/topics/recommend`](#op-61) | 推荐选题 | 登录 | `topic:write` |
| 62 | GET | [`/api/v1/workspaces/{workspace_id}/topics`](#op-62) | 选题列表 | 登录 | 成员 |
| 63 | GET | [`/api/v1/workspaces/{workspace_id}/topics/{topic_id}`](#op-63) | 选题详情 | 登录 | 成员 |
| 64 | GET | [`/api/v1/workspaces/{workspace_id}/topics/{topic_id}/knowledge`](#op-64) | 选题的证据清单 | 登录 | 成员 |
| 65 | POST | [`/api/v1/workspaces/{workspace_id}/topics/{topic_id}/knowledge`](#op-65) | 把知识挂到选题上 | 登录 | `topic:write` |
| 66 | PATCH | [`/api/v1/workspaces/{workspace_id}/topics/{topic_id}/knowledge/{item_id}`](#op-66) | 确认或否掉一条选题知识 | 登录 | `topic:write` |
| 67 | DELETE | [`/api/v1/workspaces/{workspace_id}/topics/{topic_id}/knowledge/{item_id}`](#op-67) | 从选题移除一条知识 | 登录 | `topic:write` |
| 68 | GET | [`/api/v1/workspaces/{workspace_id}/topics/{topic_id}/readiness`](#op-68) | 能不能选定、还差什么 | 登录 | 成员 |
| 69 | GET | [`/api/v1/workspaces/{workspace_id}/topics/{topic_id}/chain`](#op-69) | 链路状态（七环） | 登录 | 成员 |
| 70 | POST | [`/api/v1/workspaces/{workspace_id}/topics/{topic_id}/chain/retry`](#op-70) | 重跑失败环节 | 登录 | `topic:write` |
| 71 | POST | [`/api/v1/workspaces/{workspace_id}/topics/{topic_id}/select`](#op-71) | 选定选题 | 登录 | `topic:write` |
| 72 | POST | [`/api/v1/workspaces/{workspace_id}/topics/{topic_id}/reject`](#op-72) | 拒绝选题 | 登录 | `topic:write` |
| 73 | DELETE | [`/api/v1/workspaces/{workspace_id}/topics/{topic_id}`](#op-73) | 删除选题 | 登录 | `topic:write` |
| 74 | POST | [`/api/v1/workspaces/{workspace_id}/decisions`](#op-74) | 记录决策 | 登录 | `content:write` |
| 75 | GET | [`/api/v1/workspaces/{workspace_id}/decisions`](#op-75) | 决策列表 | 登录 | 成员 |
| 76 | GET | [`/api/v1/workspaces/{workspace_id}/decisions/{decision_id}`](#op-76) | 决策详情（含证据） | 登录 | 成员 |
| 77 | POST | [`/api/v1/workspaces/{workspace_id}/decisions/{decision_id}/approve`](#op-77) | 批准决策 | 登录 | `content:approve` |
| 78 | POST | [`/api/v1/workspaces/{workspace_id}/decisions/{decision_id}/reject`](#op-78) | 否决决策 | 登录 | `content:approve` |

<a id="op-61"></a>
#### 61. `POST /api/v1/workspaces/{workspace_id}/topics/recommend` — 推荐选题

把近期未被覆盖的事件转为候选，按战略相关性/新鲜度/素材完备度打分排序。幂等。

**认证** 需要登录 · 权限 `topic:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `limit` | query | integer | 否 | `10` | 取值：1–50 |
| `lookback_days` | query | integer | 否 | `14` | 取值：1–90 |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [TopicRecommendation](#schema-TopicRecommendation)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-62"></a>
#### 62. `GET /api/v1/workspaces/{workspace_id}/topics` — 选题列表

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `status` | query | string \| null | 否 | — | — |
| `limit` | query | integer | 否 | `20` | 取值：1–100 |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [TopicOut](#schema-TopicOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-63"></a>
#### 63. `GET /api/v1/workspaces/{workspace_id}/topics/{topic_id}` — 选题详情

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `topic_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [TopicOut](#schema-TopicOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-64"></a>
#### 64. `GET /api/v1/workspaces/{workspace_id}/topics/{topic_id}/knowledge` — 选题的证据清单

列出挂在这个选题上的知识，按关系（支持 / 反方 / 背景 / 来源）与状态过滤。被否掉的默认也返回，前端要能看见「哪些被排除过」。

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `topic_id` | path | string | 是 | — | 格式：uuid |
| `state` | query | string \| null | 否 | — | — |
| `relation` | query | string \| null | 否 | — | — |
| `include_rejected` | query | boolean | 否 | `true` | — |
| `limit` | query | integer | 否 | `100` | 取值：1–200 |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [TopicKnowledgeOut](#schema-TopicKnowledgeOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-65"></a>
#### 65. `POST /api/v1/workspaces/{workspace_id}/topics/{topic_id}/knowledge` — 把知识挂到选题上

人显式建立的关系直接是 CONFIRMED，并记一次 ACCEPTED 事件。

**认证** 需要登录 · 权限 `topic:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `topic_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [TopicKnowledgeCreate](#schema-TopicKnowledgeCreate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `item_id` | string | 是 | — | 格式：uuid |
| `relation` | string | 否 | `"SUPPORTS"` | 枚举：`SUPPORTS` / `CONTRASTS` / `CONTEXT` / `SOURCE` |
| `weight` | number | 否 | `1.0` | 取值：0.0–1.0 |
| `note` | string \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 201 | [TopicKnowledgeOut](#schema-TopicKnowledgeOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-66"></a>
#### 66. `PATCH /api/v1/workspaces/{workspace_id}/topics/{topic_id}/knowledge/{item_id}` — 确认或否掉一条选题知识

只能由人调用。CONFIRMED 记 ACCEPTED、REJECTED 记 REJECTED；同一状态重复提交不会重复记事件。

**认证** 需要登录 · 权限 `topic:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `topic_id` | path | string | 是 | — | 格式：uuid |
| `item_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [TopicKnowledgeUpdate](#schema-TopicKnowledgeUpdate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `relation` | string | 否 | `"SUPPORTS"` | 枚举：`SUPPORTS` / `CONTRASTS` / `CONTEXT` / `SOURCE` |
| `state` | string | 是 | — | 枚举：`PENDING` / `CONFIRMED` / `REJECTED` |
| `note` | string \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [TopicKnowledgeOut](#schema-TopicKnowledgeOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-67"></a>
#### 67. `DELETE /api/v1/workspaces/{workspace_id}/topics/{topic_id}/knowledge/{item_id}` — 从选题移除一条知识

删除关系前先记一次 REJECTED 事件：删除本身就是判断。

**认证** 需要登录 · 权限 `topic:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `topic_id` | path | string | 是 | — | 格式：uuid |
| `item_id` | path | string | 是 | — | 格式：uuid |
| `relation` | query | string | 否 | `"SUPPORTS"` | 枚举：`SUPPORTS` / `CONTRASTS` / `CONTEXT` / `SOURCE` |

**响应**

| 状态 | 内容 |
|---|---|
| 204 | 无响应体 |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-68"></a>
#### 68. `GET /api/v1/workspaces/{workspace_id}/topics/{topic_id}/readiness` — 能不能选定、还差什么

只回答决策问题：can_select 为假时 reason/code 说明拦在哪，missing 列出缺的东西（opinion / brief / thesis / evidence）。与 /chain 分开：那个回答「走到哪」，这个回答「能不能点」。

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `topic_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [TopicReadiness](#schema-TopicReadiness) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-69"></a>
#### 69. `GET /api/v1/workspaces/{workspace_id}/topics/{topic_id}/chain` — 链路状态（七环）

把七环的进度合成一个答案。

前端原来靠「拉 20 条任务再按 task_type + input.topic_id 找」来猜，任务一多就漏；
现在只问这一个端点。``can_select`` 是闸门的展示面，真正的拒绝在 ``select``。

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `topic_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [ChainStatus](#schema-ChainStatus) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-70"></a>
#### 70. `POST /api/v1/workspaces/{workspace_id}/topics/{topic_id}/chain/retry` — 重跑失败环节

只允许重跑深入/写作/审核。expand 会换掉整批候选，opinion/score 重跑没有意义。

**认证** 需要登录 · 权限 `topic:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `topic_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [ChainRetry](#schema-ChainRetry)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `step` | string | 是 | — | 枚举：`deepen` / `write` / `review` |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [ChainStatus](#schema-ChainStatus) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-71"></a>
#### 71. `POST /api/v1/workspaces/{workspace_id}/topics/{topic_id}/select` — 选定选题

选定会同时写一条 TOPIC_SELECTION 决策，绑定到当前生效战略版本。

**认证** 需要登录 · 权限 `topic:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `topic_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [TopicSelect](#schema-TopicSelect)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `selected_option` | string \| null | 否 | — | — |
| `rationale` | string \| null | 否 | — | — |
| `enqueue_chain` | boolean | 否 | `true` | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [TopicOut](#schema-TopicOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-72"></a>
#### 72. `POST /api/v1/workspaces/{workspace_id}/topics/{topic_id}/reject` — 拒绝选题

**认证** 需要登录 · 权限 `topic:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `topic_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [TopicReject](#schema-TopicReject)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `reason` | string \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [TopicOut](#schema-TopicOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-73"></a>
#### 73. `DELETE /api/v1/workspaces/{workspace_id}/topics/{topic_id}` — 删除选题

**认证** 需要登录 · 权限 `topic:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `topic_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 204 | 无响应体 |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-74"></a>
#### 74. `POST /api/v1/workspaces/{workspace_id}/decisions` — 记录决策

strategy_version_id 由服务端按当前生效战略解析，请求体里没有这个字段。

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [DecisionCreate](#schema-DecisionCreate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `decision_type` | string | 是 | — | 枚举：`TOPIC_SELECTION` / `ANGLE_SELECTION` / `CONTENT_DIRECTION` / `PUBLISHING` / `STRATEGY` |
| `topic_id` | string \| null | 否 | — | — |
| `selected_option` | string \| null | 否 | — | — |
| `rationale` | string \| null | 否 | — | — |
| `score` | number \| null | 否 | — | — |
| `traces` | [DecisionTraceIn](#schema-DecisionTraceIn)[] | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 201 | [DecisionOut](#schema-DecisionOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-75"></a>
#### 75. `GET /api/v1/workspaces/{workspace_id}/decisions` — 决策列表

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `decision_type` | query | string \| null | 否 | — | — |
| `limit` | query | integer | 否 | `20` | 取值：1–100 |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [DecisionOut](#schema-DecisionOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-76"></a>
#### 76. `GET /api/v1/workspaces/{workspace_id}/decisions/{decision_id}` — 决策详情（含证据）

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `decision_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [DecisionOut](#schema-DecisionOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-77"></a>
#### 77. `POST /api/v1/workspaces/{workspace_id}/decisions/{decision_id}/approve` — 批准决策

**认证** 需要登录 · 权限 `content:approve`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `decision_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [DecisionReview](#schema-DecisionReview)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `comment` | string \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [DecisionOut](#schema-DecisionOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-78"></a>
#### 78. `POST /api/v1/workspaces/{workspace_id}/decisions/{decision_id}/reject` — 否决决策

**认证** 需要登录 · 权限 `content:approve`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `decision_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [DecisionReview](#schema-DecisionReview)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `comment` | string \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [DecisionOut](#schema-DecisionOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

---

<a id="domain-content"></a>
### 2.8 内容与编辑（28 个操作）

内容正文通过版本接口追加，不直接 PATCH 正文；编辑流程（editorial run）把评审、修订和人工终审串成可推进的状态机。

**本域错误码**

| HTTP | code | 说明 |
|---|---|---|
| 404 | `ASSET_NOT_FOUND` | 资产不存在 |
| 404 | `ASSET_VERSION_NOT_FOUND` | 资产还没有正文版本 |
| 404 | `CANDIDATE_NOT_FOUND` | 候选图不存在 |
| 404 | `COLLECTION_NOT_FOUND` | 集合不存在或已归档 / 集合不存在 |
| 404 | `CONTENT_NOT_FOUND` | 内容不存在 |
| 404 | `MEDIA_NOT_FOUND` | 素材不存在 |
| 404 | `OPINION_ANALYSIS_NOT_FOUND` | 还没有观点分析结果 |
| 404 | `PARENT_ASSET_NOT_FOUND` | 父资产不存在 |
| 404 | `PILLAR_NOT_FOUND` | 内容支柱不存在 |
| 404 | `PROFILE_NOT_FOUND` | IP Profile 不存在 / 还没有建立 IP Profile |
| 404 | `RESOURCE_NOT_FOUND` | 资源不存在或无权访问 |
| 404 | `RSS_ITEM_NOT_FOUND` | 这条内容不存在或不属于 RSS 采集 |
| 404 | `RSS_SOURCE_NOT_FOUND` | RSS 源不存在 |
| 404 | `RUN_NOT_FOUND` | 流程不存在 |
| 404 | `SLOT_NOT_FOUND` | 配图槽位不存在 |
| 404 | `TASK_NOT_FOUND` | 任务不存在 |
| 404 | `TOPIC_NOT_FOUND` | 选题不存在 |
| 404 | `VERSION_NOT_FOUND` | 正文版本不存在 |
| 404 | `VOICE_FEEDBACK_NOT_FOUND` | 反馈事件不存在 |
| 409 | `ASSET_ARCHIVED` | 已归档的资产不能修改 |
| 409 | `ASSET_EMPTY` | 资产还没有正文版本，不能标记 READY / 母资产还没有正文版本，不能生成变体 |
| 409 | `ASSET_NOT_ARCHIVED` | 资产未归档 |
| 409 | `CANDIDATE_FAILED` | 这张候选图不可用 |
| 409 | `CONTENT_ARCHIVED` | 已归档的内容不能审核 / 已归档的内容不能新增版本 |
| 409 | `CONTENT_HAS_NO_BODY` | 这篇内容还没有正文，先写点什么再提取 |
| 409 | `NOT_A_BRIEF` | 这不是一份可编辑的 Brief 资产 |
| 409 | `NO_ACTIVE_STRATEGY` | 没有生效中的战略，无法评估选题相关性；请先创建并激活一条战略 / 没有生效中的战略（或其当前版本不存在），无法记录决策 |
| 409 | `PILLAR_EXISTS` | 已经有同名支柱了 |
| 409 | `PROFILE_EXISTS` | 这个工作区已经有 IP Profile 了 |
| 409 | `PROFILE_VERSION_MISSING` | 当前版本快照缺失，无法增量修改，请整体提交一次 |
| 409 | `RSSHUB_NOT_CONFIGURED` | 尚未配置 RSSHub 实例。请设置 XING_RSSHUB_BASE 后重试。 |
| 409 | `RSS_SOURCE_COOLDOWN` | 刚抓取过，请稍后再试 |
| 409 | `RSS_SOURCE_EXISTS` | 这个 RSS 地址已经添加过了 |
| 409 | `RUN_CANCELLED` | 作品已中断，请重新开始一条作品 |
| 409 | `TASK_NOT_CANCELLABLE` | 任务已结束，无法取消 |
| 409 | `TASK_NOT_RETRYABLE` | 只有失败或已取消的任务可以重试；成功任务请新建任务 |
| 409 | `TOPIC_IN_USE` | 这篇选题已经选定并在写作中，不能直接删除；先处理它对应的资产 |
| 409 | `UPLOAD_MISSING` | 上传未完成或已过期 |
| 409 | `WORK_NOT_CANCELLABLE` | 作品当前状态不能中断 |
| 409 | `WORK_NOT_CANCELLED` | 只有已中断的作品可以重新开始 |
| 422 | `ACL_DUPLICATE_GRANT` | 同一主体和权限不能重复授权 |
| 422 | `ACL_GRANTS_REQUIRED` | 共享资源至少需要一条授权 / 共享集合至少需要一条授权 |
| 422 | `ACL_SUBJECT_INVALID` | USER 授权必须且只能提供 user_id / ROLE 授权必须且只能提供 role |
| 422 | `ACL_SUBJECT_NOT_MEMBER` | 只能授权给工作区成员 |
| 422 | `BAD_CONTENT_ID` | content_id 不是合法 UUID |
| 422 | `BAD_FEEDBACK_ACTION` | action 只能是 CONSUME 或 REJECT |
| 422 | `BAD_VERSION_SOURCE` | API 新增版本的 source 只接受 human: 前缀（机器版本由 worker 写入） |
| 422 | `EMPTY_TEXT` | 文本为空，无法建立索引 |
| 422 | `EVALUATE_INPUT_REQUIRED` | text 与 content_id 至少要给一个 |
| 422 | `FIELD_REQUIRED` | name 不能为空 |
| 422 | `FILE_TOO_LARGE` | 图片超过大小上限 |
| 422 | `INVALID_ANCHOR` | 锚点越界 / 内文配图不能落在相邻段落 |
| 422 | `INVALID_PLAN` | 内文配图需要 2~4 个槽位 / 配图方案必须且只能有一个封面 |
| 422 | `NOTHING_TO_CHANGE` | 没有提供任何要修改的字段 |
| 422 | `RUN_SOURCE_REQUIRED` | 必须且只能指定 topic_id 或 content_id |
| 422 | `VOICE_NO_SAMPLES` | 还没有可用来学习风格的正文（导入或定稿后会自动学习） |
| 422 | `WORK_TOPIC_MISSING` | 这条作品没有选题，无法重新开始 |

**端点索引**

| # | 方法 | 路径 | 说明 | 认证 | 权限 |
|---|---|---|---|---|---|
| 79 | POST | [`/api/v1/workspaces/{workspace_id}/contents`](#op-79) | 创建内容 | 登录 | `content:write` |
| 80 | GET | [`/api/v1/workspaces/{workspace_id}/contents`](#op-80) | 内容列表 | 登录 | 成员 |
| 81 | GET | [`/api/v1/workspaces/{workspace_id}/contents/{content_id}`](#op-81) | 内容详情（含当前版本） | 登录 | 成员 |
| 82 | GET | [`/api/v1/workspaces/{workspace_id}/contents/{content_id}/titles`](#op-82) | 标题候选 | 登录 | 成员 |
| 83 | POST | [`/api/v1/workspaces/{workspace_id}/contents/{content_id}/titles/select`](#op-83) | 选择标题 | 登录 | `content:write` |
| 84 | GET | [`/api/v1/workspaces/{workspace_id}/contents/{content_id}/versions`](#op-84) | 版本历史 | 登录 | 成员 |
| 85 | POST | [`/api/v1/workspaces/{workspace_id}/contents/{content_id}/versions`](#op-85) | 新增版本 | 登录 | `content:write` |
| 86 | POST | [`/api/v1/workspaces/{workspace_id}/contents/{content_id}/revise`](#op-86) | 整篇改写 | 登录 | `content:write` |
| 87 | POST | [`/api/v1/workspaces/{workspace_id}/contents/{content_id}/atoms/extract`](#op-87) | 提取原子 | 登录 | `content:write` |
| 88 | POST | [`/api/v1/workspaces/{workspace_id}/contents/{content_id}/approve`](#op-88) | 审核通过 | 登录 | `content:approve` |
| 89 | POST | [`/api/v1/workspaces/{workspace_id}/contents/{content_id}/reject`](#op-89) | 审核驳回 | 登录 | `content:approve` |
| 90 | GET | [`/api/v1/workspaces/{workspace_id}/contents/{content_id}/approvals`](#op-90) | 审批历史 | 登录 | 成员 |
| 91 | POST | [`/api/v1/workspaces/{workspace_id}/editorial/runs`](#op-91) | 开一条流程 | 登录 | `content:write` |
| 92 | GET | [`/api/v1/workspaces/{workspace_id}/editorial/runs`](#op-92) | 流程列表 | 登录 | `content:write` |
| 93 | GET | [`/api/v1/workspaces/{workspace_id}/editorial/runs/{run_id}`](#op-93) | 流程详情 | 登录 | `content:write` |
| 94 | POST | [`/api/v1/workspaces/{workspace_id}/editorial/runs/{run_id}/advance`](#op-94) | 执行下一步建议 | 登录 | `content:write` |
| 95 | GET | [`/api/v1/workspaces/{workspace_id}/voice`](#op-95) | 风格档案 | 登录 | `content:write` |
| 96 | GET | [`/api/v1/workspaces/{workspace_id}/voice/preview`](#op-96) | 渲染后的风格提示词 | 登录 | `content:write` |
| 97 | POST | [`/api/v1/workspaces/{workspace_id}/voice/rebuild`](#op-97) | 重算风格档案 | 登录 | `profile:write` |
| 98 | POST | [`/api/v1/workspaces/{workspace_id}/voice/evaluate`](#op-98) | 自包络评测 | 登录 | `content:write` |
| 99 | GET | [`/api/v1/workspaces/{workspace_id}/voice/feedback`](#op-99) | 反馈事件列表 | 登录 | `content:write` |
| 100 | POST | [`/api/v1/workspaces/{workspace_id}/voice/feedback/{event_id}/resolve`](#op-100) | 确认或忽略一条反馈 | 登录 | `content:write` |
| 101 | POST | [`/api/v1/workspaces/{workspace_id}/voice/feedback`](#op-101) | 显式反馈 | 登录 | `content:write` |
| 102 | GET | [`/api/v1/workspaces/{workspace_id}/works`](#op-102) | 作品列表（聚合） | 登录 | 成员 |
| 103 | GET | [`/api/v1/workspaces/{workspace_id}/works/{work_id}`](#op-103) | 作品详情（聚合） | 登录 | 成员 |
| 104 | POST | [`/api/v1/workspaces/{workspace_id}/works/{work_id}/cancel`](#op-104) | 中断作品 | 登录 | `content:write` |
| 105 | POST | [`/api/v1/workspaces/{workspace_id}/works/{work_id}/restart`](#op-105) | 重新开始作品 | 登录 | `content:write` |
| 106 | GET | [`/api/v1/workspaces/{workspace_id}/works/{work_id}/events`](#op-106) | 作品事件流（SSE） | 登录 | 成员 |

<a id="op-79"></a>
#### 79. `POST /api/v1/workspaces/{workspace_id}/contents` — 创建内容

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [ContentCreate](#schema-ContentCreate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `title` | string | 是 | — | 长度：1–∞ |
| `content_type` | string | 否 | `"VIDEO_SCRIPT"` | 枚举：`VIDEO_SCRIPT` / `ARTICLE` / `POST` / `AUDIO` / `OTHER` |
| `topic_id` | string \| null | 否 | — | — |
| `decision_id` | string \| null | 否 | — | — |
| `body` | string \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 201 | [ContentOut](#schema-ContentOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-80"></a>
#### 80. `GET /api/v1/workspaces/{workspace_id}/contents` — 内容列表

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `status` | query | string \| null | 否 | — | — |
| `topic_id` | query | string \| null | 否 | — | — |
| `limit` | query | integer | 否 | `20` | 取值：1–100 |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [ContentOut](#schema-ContentOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-81"></a>
#### 81. `GET /api/v1/workspaces/{workspace_id}/contents/{content_id}` — 内容详情（含当前版本）

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `content_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [ContentOut](#schema-ContentOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-82"></a>
#### 82. `GET /api/v1/workspaces/{workspace_id}/contents/{content_id}/titles` — 标题候选

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `content_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | object |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-83"></a>
#### 83. `POST /api/v1/workspaces/{workspace_id}/contents/{content_id}/titles/select` — 选择标题

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `content_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [TitleSelectIn](#schema-TitleSelectIn)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `title` | string | 是 | — | 长度：1–120 |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [ContentOut](#schema-ContentOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-84"></a>
#### 84. `GET /api/v1/workspaces/{workspace_id}/contents/{content_id}/versions` — 版本历史

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `content_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [ContentVersionOut](#schema-ContentVersionOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-85"></a>
#### 85. `POST /api/v1/workspaces/{workspace_id}/contents/{content_id}/versions` — 新增版本

已通过审批的内容新增版本后会自动回到 REVIEW —— 审批是针对某一版的。

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `content_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [ContentVersionCreate](#schema-ContentVersionCreate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `body` | string | 是 | — | 长度：1–∞ |
| `title` | string \| null | 否 | — | — |
| `change_summary` | string \| null | 否 | — | — |
| `source` | string \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 201 | [ContentOut](#schema-ContentOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-86"></a>
#### 86. `POST /api/v1/workspaces/{workspace_id}/contents/{content_id}/revise` — 整篇改写

排一个 ``rewrite_content`` 任务：按 ``instruction`` 重写整篇，产出新版本，旧版保留。``base_version`` 是「我看着哪一版提的要求」，落后于当前版本会用那一版作为底稿。

**认证** 需要登录 · 权限 `content:write` · **异步** 202 + `TaskRef`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `content_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [ContentRevise](#schema-ContentRevise)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `instruction` | string | 是 | — | 长度：1–2000 |
| `base_version` | integer \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 202 | [TaskRef](#schema-TaskRef) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-87"></a>
#### 87. `POST /api/v1/workspaces/{workspace_id}/contents/{content_id}/atoms/extract` — 提取原子

排一个 ``extract_atoms`` 任务：从当前版本的正文里抽出立场/事实/案例，每条带原文引用。quote 不是原文子串的会被丢弃并计数。同一版本重复请求返回既有任务；改稿后是新的一次提取。

**认证** 需要登录 · 权限 `content:write` · **异步** 202 + `TaskRef`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `content_id` | path | string | 是 | — | 格式：uuid |
| `force` | query | boolean | 否 | `false` | 同一版本已经抽过、但结果不能用时，强制再抽一次；同一版本已经抽过、但结果不能用时，强制再抽一次 |

**响应**

| 状态 | 内容 |
|---|---|
| 202 | [TaskRef](#schema-TaskRef) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-88"></a>
#### 88. `POST /api/v1/workspaces/{workspace_id}/contents/{content_id}/approve` — 审核通过

**认证** 需要登录 · 权限 `content:approve`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `content_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [ContentReview](#schema-ContentReview)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `comment` | string \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [ContentOut](#schema-ContentOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-89"></a>
#### 89. `POST /api/v1/workspaces/{workspace_id}/contents/{content_id}/reject` — 审核驳回

**认证** 需要登录 · 权限 `content:approve`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `content_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [ContentReview](#schema-ContentReview)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `comment` | string \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [ContentOut](#schema-ContentOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-90"></a>
#### 90. `GET /api/v1/workspaces/{workspace_id}/contents/{content_id}/approvals` — 审批历史

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `content_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [ApprovalOut](#schema-ApprovalOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-91"></a>
#### 91. `POST /api/v1/workspaces/{workspace_id}/editorial/runs` — 开一条流程

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [EditorialRunCreate](#schema-EditorialRunCreate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `topic_id` | string \| null | 否 | — | — |
| `content_id` | string \| null | 否 | — | — |
| `max_chars` | integer \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 201 | [EditorialAdvanceOut](#schema-EditorialAdvanceOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-92"></a>
#### 92. `GET /api/v1/workspaces/{workspace_id}/editorial/runs` — 流程列表

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [EditorialRunOut](#schema-EditorialRunOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-93"></a>
#### 93. `GET /api/v1/workspaces/{workspace_id}/editorial/runs/{run_id}` — 流程详情

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `run_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [EditorialRunOut](#schema-EditorialRunOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-94"></a>
#### 94. `POST /api/v1/workspaces/{workspace_id}/editorial/runs/{run_id}/advance` — 执行下一步建议

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `run_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [EditorialAdvanceOut](#schema-EditorialAdvanceOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-95"></a>
#### 95. `GET /api/v1/workspaces/{workspace_id}/voice` — 风格档案

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `content_type` | query | string | 否 | `"GENERAL"` | — |
| `kind` | query | string | 否 | `"BODY"` | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [VoiceOut](#schema-VoiceOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-96"></a>
#### 96. `GET /api/v1/workspaces/{workspace_id}/voice/preview` — 渲染后的风格提示词

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `content_type` | query | string | 否 | `"GENERAL"` | — |
| `kind` | query | string | 否 | `"BODY"` | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [VoicePreviewOut](#schema-VoicePreviewOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-97"></a>
#### 97. `POST /api/v1/workspaces/{workspace_id}/voice/rebuild` — 重算风格档案

异步：算指纹要分词、归纳规则要问模型，都不该压在请求里。

``dedup_key`` 按档位生成 —— 连点两次「重新学习」不该跑两遍同样的活。

**认证** 需要登录 · 权限 `profile:write` · **异步** 202 + `TaskRef`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [VoiceRebuildIn](#schema-VoiceRebuildIn)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `kind` | string | 否 | `"BODY"` | 正则：`^(BODY\|TITLE)$` |
| `content_type` | string | 否 | `"GENERAL"` | 长度：0–32 |

**响应**

| 状态 | 内容 |
|---|---|
| 202 | [TaskRef](#schema-TaskRef) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-98"></a>
#### 98. `POST /api/v1/workspaces/{workspace_id}/voice/evaluate` — 自包络评测

拿一段正文跟作者自己的分布比。

输入二选一：直接给 ``text``（还没保存的草稿），或给 ``content_id``
（``version_number`` 缺省取当前版本）。输出只有分位数与可执行的差异项，
没有总分 —— 没有校准集的「风格 82 分」是假精度。

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [VoiceEvaluateIn](#schema-VoiceEvaluateIn)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `text` | string \| null | 否 | — | — |
| `content_id` | string \| null | 否 | — | — |
| `version_number` | integer \| null | 否 | — | — |
| `content_type` | string | 否 | `"GENERAL"` | 长度：0–32 |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [VoiceEvaluateOut](#schema-VoiceEvaluateOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-99"></a>
#### 99. `GET /api/v1/workspaces/{workspace_id}/voice/feedback` — 反馈事件列表

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `status` | query | string | 否 | `"PENDING"` | — |
| `limit` | query | integer | 否 | `50` | 取值：1–200 |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [VoiceFeedbackEventOut](#schema-VoiceFeedbackEventOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-100"></a>
#### 100. `POST /api/v1/workspaces/{workspace_id}/voice/feedback/{event_id}/resolve` — 确认或忽略一条反馈

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `event_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [VoiceFeedbackResolveIn](#schema-VoiceFeedbackResolveIn)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `action` | string | 是 | — | 枚举：`CONSUME` / `REJECT` |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [VoiceFeedbackEventOut](#schema-VoiceFeedbackEventOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-101"></a>
#### 101. `POST /api/v1/workspaces/{workspace_id}/voice/feedback` — 显式反馈

同步落一条事件，不重算档案。

为什么不立刻学：一次「这句不像我」可能只是不喜欢这个观点。信号要攒成批次，
由 ``derive_voice`` 统一消费 —— 这是防止一次偶然修改污染整个模型的那道闸。

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [VoiceFeedbackIn](#schema-VoiceFeedbackIn)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `before` | string | 是 | — | 长度：1–4000 |
| `after` | string | 是 | — | 长度：1–4000 |
| `content_id` | string \| null | 否 | — | — |
| `origin` | string | 否 | `"EXPLICIT"` | 正则：`^(EXPLICIT\|REJECTED_DRAFT\|SELECTION)$` |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [VoiceFeedbackOut](#schema-VoiceFeedbackOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-102"></a>
#### 102. `GET /api/v1/workspaces/{workspace_id}/works` — 作品列表（聚合）

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | object[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-103"></a>
#### 103. `GET /api/v1/workspaces/{workspace_id}/works/{work_id}` — 作品详情（聚合）

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `work_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | object |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-104"></a>
#### 104. `POST /api/v1/workspaces/{workspace_id}/works/{work_id}/cancel` — 中断作品

中断一条作品，保留已生成内容。

中断不是放弃选题：选题仍然是 SELECTED，之后可以 restart 重新开一条作品。

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `work_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [WorkCancelIn](#schema-WorkCancelIn)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `reason` | string \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | object |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-105"></a>
#### 105. `POST /api/v1/workspaces/{workspace_id}/works/{work_id}/restart` — 重新开始作品

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `work_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | object |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-106"></a>
#### 106. `GET /api/v1/workspaces/{workspace_id}/works/{work_id}/events` — 作品事件流（SSE）

**认证** 需要登录 · 工作区成员 · **流式** SSE

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `work_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | `text/event-stream`，`data: {json}` 帧 |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

---

<a id="domain-publish"></a>
### 2.9 配图与发布（12 个操作）

成稿配图分槽位与候选图；发布登记记录渠道与表现数据；公众号接口提供排版模板。

**本域错误码**

| HTTP | code | 说明 |
|---|---|---|
| 404 | `CANDIDATE_NOT_FOUND` | 候选图不存在 |
| 404 | `CONTENT_NOT_FOUND` | 内容不存在 |
| 404 | `MEDIA_NOT_FOUND` | 素材不存在 |
| 404 | `PUBLICATION_NOT_FOUND` | 发布记录不存在 |
| 404 | `SLOT_NOT_FOUND` | 配图槽位不存在 |
| 404 | `TASK_NOT_FOUND` | 任务不存在 |
| 404 | `VERSION_NOT_FOUND` | 正文版本不存在 |
| 409 | `CANDIDATE_FAILED` | 这张候选图不可用 |
| 409 | `TASK_NOT_CANCELLABLE` | 任务已结束，无法取消 |
| 409 | `TASK_NOT_RETRYABLE` | 只有失败或已取消的任务可以重试；成功任务请新建任务 |
| 409 | `UPLOAD_MISSING` | 上传未完成或已过期 |
| 422 | `CONTENT_EMPTY` | 内容还没有版本，不能登记发布 |
| 422 | `FILE_TOO_LARGE` | 图片超过大小上限 |
| 422 | `INVALID_ANCHOR` | 锚点越界 / 内文配图不能落在相邻段落 |
| 422 | `INVALID_PLAN` | 内文配图需要 2~4 个槽位 / 配图方案必须且只能有一个封面 |

**端点索引**

| # | 方法 | 路径 | 说明 | 认证 | 权限 |
|---|---|---|---|---|---|
| 107 | GET | [`/api/v1/workspaces/{workspace_id}/contents/{content_id}/illustrations/export`](#op-107) | 导出配图 ZIP | 登录 | 成员 |
| 108 | POST | [`/api/v1/workspaces/{workspace_id}/contents/{content_id}/illustrations/run`](#op-108) | 为成稿生成配图方案 | 登录 | `content:write` |
| 109 | GET | [`/api/v1/workspaces/{workspace_id}/contents/{content_id}/illustrations`](#op-109) | 读取成稿配图 | 登录 | 成员 |
| 110 | POST | [`/api/v1/workspaces/{workspace_id}/illustration-slots/{slot_id}/rerun`](#op-110) | 重新为单个槽位找图 | 登录 | `content:write` |
| 111 | PATCH | [`/api/v1/workspaces/{workspace_id}/illustration-slots/{slot_id}`](#op-111) | 调整配图槽位 | 登录 | `content:write` |
| 112 | POST | [`/api/v1/workspaces/{workspace_id}/illustration-candidates/{candidate_id}/select`](#op-112) | 选中候选图 | 登录 | `content:write` |
| 113 | POST | [`/api/v1/workspaces/{workspace_id}/illustration-candidates/{candidate_id}/reject`](#op-113) | 拒绝候选图 | 登录 | `content:write` |
| 114 | POST | [`/api/v1/workspaces/{workspace_id}/contents/{content_id}/publish`](#op-114) | 登记发布 | 登录 | `content:write` |
| 115 | POST | [`/api/v1/workspaces/{workspace_id}/publications/{publication_id}/metrics`](#op-115) | 录入表现指标 | 登录 | `content:write` |
| 116 | GET | [`/api/v1/workspaces/{workspace_id}/contents/{content_id}/publications`](#op-116) | 内容的发布记录 | 登录 | 成员 |
| 117 | GET | [`/api/v1/workspaces/{workspace_id}/publications/{publication_id}/metrics`](#op-117) | 发布记录的表现快照 | 登录 | 成员 |
| 118 | GET | [`/api/v1/workspaces/{workspace_id}/wechat/templates`](#op-118) | 公众号排版模板列表 | 登录 | 成员 |

<a id="op-107"></a>
#### 107. `GET /api/v1/workspaces/{workspace_id}/contents/{content_id}/illustrations/export` — 导出配图 ZIP

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `content_id` | path | string | 是 | — | 格式：uuid |
| `version_number` | query | integer \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | 无响应体 |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-108"></a>
#### 108. `POST /api/v1/workspaces/{workspace_id}/contents/{content_id}/illustrations/run` — 为成稿生成配图方案

**认证** 需要登录 · 权限 `content:write` · **异步** 202 + `TaskRef`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `content_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [IllustrationRunIn](#schema-IllustrationRunIn)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `version_number` | integer \| null | 否 | — | — |
| `max_inline` | integer | 否 | `3` | 取值：2.0–4.0 |
| `style_key` | string | 否 | `"editorial_film"` | 长度：0–60 |
| `source_preference` | string | 否 | `"AUTO"` | 枚举：`AUTO` / `LIBRARY_ONLY` / `WEB_ONLY` / `NO_AI` / `AI_ONLY` |
| `auto_attach` | boolean | 否 | `true` | — |
| `force` | boolean | 否 | `false` | — |

**响应**

| 状态 | 内容 |
|---|---|
| 202 | [TaskRef](#schema-TaskRef) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-109"></a>
#### 109. `GET /api/v1/workspaces/{workspace_id}/contents/{content_id}/illustrations` — 读取成稿配图

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `content_id` | path | string | 是 | — | 格式：uuid |
| `version_number` | query | integer \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [IllustrationListOut](#schema-IllustrationListOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-110"></a>
#### 110. `POST /api/v1/workspaces/{workspace_id}/illustration-slots/{slot_id}/rerun` — 重新为单个槽位找图

**认证** 需要登录 · 权限 `content:write` · **异步** 202 + `TaskRef`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `slot_id` | path | string | 是 | — | 格式：uuid |
| `instruction` | query | string \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 202 | [TaskRef](#schema-TaskRef) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-111"></a>
#### 111. `PATCH /api/v1/workspaces/{workspace_id}/illustration-slots/{slot_id}` — 调整配图槽位

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `slot_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [IllustrationSlotPatch](#schema-IllustrationSlotPatch)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `purpose` | string \| null | 否 | — | — |
| `search_brief` | string \| null | 否 | — | — |
| `visual_brief` | string \| null | 否 | — | — |
| `search_queries` | string[] \| null | 否 | — | — |
| `source_preference` | string \| null | 否 | — | — |
| `aspect_ratio` | string \| null | 否 | — | — |
| `anchor_segment_index` | integer \| null | 否 | — | — |
| `anchor_segment_hash` | string \| null | 否 | — | — |
| `status` | string \| null | 否 | — | — |
| `sort_order` | integer \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [IllustrationSlotOut](#schema-IllustrationSlotOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-112"></a>
#### 112. `POST /api/v1/workspaces/{workspace_id}/illustration-candidates/{candidate_id}/select` — 选中候选图

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `candidate_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [IllustrationSelectOut](#schema-IllustrationSelectOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-113"></a>
#### 113. `POST /api/v1/workspaces/{workspace_id}/illustration-candidates/{candidate_id}/reject` — 拒绝候选图

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `candidate_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [IllustrationSelectOut](#schema-IllustrationSelectOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-114"></a>
#### 114. `POST /api/v1/workspaces/{workspace_id}/contents/{content_id}/publish` — 登记发布

写 production + publication + 活动事件。不需要新表。

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `content_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [PublicationRegister](#schema-PublicationRegister)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `platform` | string | 是 | — | 长度：1–40 |
| `publish_url` | string \| null | 否 | — | — |
| `external_post_id` | string \| null | 否 | — | — |
| `published_at` | string \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 201 | [PublicationOut](#schema-PublicationOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-115"></a>
#### 115. `POST /api/v1/workspaces/{workspace_id}/publications/{publication_id}/metrics` — 录入表现指标

按 (publication_id, age_bucket) UPSERT；重复录入是覆盖，不是追加。

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `publication_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [MetricsRecord](#schema-MetricsRecord)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `age_bucket` | string | 是 | — | 枚举：`1H` / `6H` / `24H` / `7D` / `30D` |
| `views` | integer | 否 | `0` | 取值：0.0–+∞ |
| `likes` | integer | 否 | `0` | 取值：0.0–+∞ |
| `comments` | integer | 否 | `0` | 取值：0.0–+∞ |
| `shares` | integer | 否 | `0` | 取值：0.0–+∞ |
| `saves` | integer | 否 | `0` | 取值：0.0–+∞ |
| `followers_gained` | integer | 否 | `0` | — |
| `watch_time_ms` | integer | 否 | `0` | 取值：0.0–+∞ |
| `completion_rate` | number \| null | 否 | — | — |
| `raw_metrics` | object | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [PerformanceSnapshotOut](#schema-PerformanceSnapshotOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-116"></a>
#### 116. `GET /api/v1/workspaces/{workspace_id}/contents/{content_id}/publications` — 内容的发布记录

按登记时间倒序返回这篇内容在各平台的发布记录。

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `content_id` | path | string | 是 | — | 格式：uuid |
| `limit` | query | integer | 否 | `50` | 取值：1–100 |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [PublicationOut](#schema-PublicationOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-117"></a>
#### 117. `GET /api/v1/workspaces/{workspace_id}/publications/{publication_id}/metrics` — 发布记录的表现快照

按 1H → 6H → 24H → 7D → 30D 的顺序返回，同一时间桶只有一条。

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `publication_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [PerformanceSnapshotOut](#schema-PerformanceSnapshotOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-118"></a>
#### 118. `GET /api/v1/workspaces/{workspace_id}/wechat/templates` — 公众号排版模板列表

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [WechatTemplateOut](#schema-WechatTemplateOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

---

<a id="domain-asset"></a>
### 2.10 素材与媒体（51 个操作）

素材库覆盖版本、变体、标签、权限、回收站与导出；媒体接口负责对象存储直传；集合与标签体系负责组织素材。

**本域错误码**

| HTTP | code | 说明 |
|---|---|---|
| 400 | `CONFIRM_REQUIRED` | 删除需要二次确认：传 confirm=true / 清空回收站需要二次确认：传 confirm=true / 彻底删除不可恢复：传 confirm=true |
| 403 | `RESOURCE_FORBIDDEN` | 没有权限从集合移除资产 / 没有权限把资产加入这个集合 |
| 404 | `ASSET_NOT_FOUND` | 资产不存在 |
| 404 | `ASSET_VERSION_NOT_FOUND` | 资产还没有正文版本 |
| 404 | `COLLECTION_NOT_FOUND` | 集合不存在或已归档 / 集合不存在 |
| 404 | `CONTENT_NOT_FOUND` | 内容不存在 |
| 404 | `MEDIA_NOT_FOUND` | 素材不存在 |
| 404 | `PARENT_ASSET_NOT_FOUND` | 父资产不存在 |
| 404 | `PARENT_TAG_NOT_FOUND` | 父标签不存在 |
| 404 | `RESOURCE_NOT_FOUND` | 资源不存在或无权访问 |
| 404 | `SKILL_NOT_FOUND` | Skill 不存在或不可用 |
| 404 | `SKILL_RUN_NOT_FOUND` | Skill 执行记录不存在 |
| 404 | `TAG_NOT_FOUND` | 标签不存在 |
| 404 | `TASK_NOT_FOUND` | 任务不存在 |
| 404 | `VOICE_FEEDBACK_NOT_FOUND` | 反馈事件不存在 |
| 409 | `ASSET_ARCHIVED` | 已归档的资产不能修改 |
| 409 | `ASSET_EMPTY` | 资产还没有正文版本，不能标记 READY / 母资产还没有正文版本，不能生成变体 |
| 409 | `ASSET_IN_USE` | 这篇资产还有下游产物引用，先删除产物再彻底删除 |
| 409 | `ASSET_NOT_ARCHIVED` | 资产未归档 |
| 409 | `ASSET_NOT_TRASHED` | 只能彻底删除回收站里的资产，请先移入回收站 / 资产不在回收站 |
| 409 | `COLLECTION_EXISTS` | 集合名称已存在 |
| 409 | `NOT_A_BRIEF` | 这不是一份可编辑的 Brief 资产 |
| 409 | `NOT_A_VARIANT` | 这篇资产不在任何变体组里 |
| 409 | `TAG_EXISTS` | 同一维度下已存在同名标签 |
| 409 | `TASK_NOT_CANCELLABLE` | 任务已结束，无法取消 |
| 409 | `TASK_NOT_RETRYABLE` | 只有失败或已取消的任务可以重试；成功任务请新建任务 |
| 409 | `UPLOAD_MISSING` | 上传未完成或已过期 |
| 413 | `FILE_TOO_LARGE` | 文件超过 20MB |
| 422 | `ACL_DUPLICATE_GRANT` | 同一主体和权限不能重复授权 |
| 422 | `ACL_GRANTS_REQUIRED` | 共享资源至少需要一条授权 / 共享集合至少需要一条授权 |
| 422 | `ACL_SUBJECT_INVALID` | USER 授权必须且只能提供 user_id / ROLE 授权必须且只能提供 role |
| 422 | `ACL_SUBJECT_NOT_MEMBER` | 只能授权给工作区成员 |
| 422 | `BAD_FEEDBACK_ACTION` | action 只能是 CONSUME 或 REJECT |
| 422 | `BAD_VERSION_SOURCE` | API 新增版本的 source 只接受 human: 前缀 |
| 422 | `EMPTY_TEXT` | 文本为空，无法建立索引 |
| 422 | `FILE_TOO_LARGE` | 图片超过大小上限 |
| 422 | `TAG_INVALID` | 包含不存在或已归档的标签 |
| 422 | `TOO_MANY_TAGS` | 单资产最多 8 个标签 |
| 422 | `USE_PERMISSIONS_ENDPOINT` | 改为 SHARED 时请通过集合权限接口同时提交授权 |
| 422 | `VARIANT_PARAMS_INVALID` | source_asset_id 由服务端设置 |
| 422 | `VOICE_NO_SAMPLES` | 还没有可用来学习风格的正文（导入或定稿后会自动学习） |

**端点索引**

| # | 方法 | 路径 | 说明 | 认证 | 权限 |
|---|---|---|---|---|---|
| 119 | POST | [`/api/v1/workspaces/{workspace_id}/assets`](#op-119) | 创建资产 | 登录 | `content:write` |
| 120 | GET | [`/api/v1/workspaces/{workspace_id}/assets`](#op-120) | 资产列表 | 登录 | 成员 |
| 121 | POST | [`/api/v1/workspaces/{workspace_id}/assets/import`](#op-121) | 导入文本并建立索引 | 登录 | `content:write` |
| 122 | POST | [`/api/v1/workspaces/{workspace_id}/assets/import-url`](#op-122) | 从网页导入资产 | 登录 | `content:write` |
| 123 | POST | [`/api/v1/workspaces/{workspace_id}/assets/import-file`](#op-123) | 上传文件并建立索引 | 登录 | `content:write` |
| 124 | GET | [`/api/v1/workspaces/{workspace_id}/assets/trash`](#op-124) | 回收站列表 | 登录 | 成员 |
| 125 | POST | [`/api/v1/workspaces/{workspace_id}/assets/trash/empty`](#op-125) | 清空回收站 | 登录 | `content:write` |
| 126 | GET | [`/api/v1/workspaces/{workspace_id}/assets/export`](#op-126) | 整库导出 ZIP | 登录 | 成员 |
| 127 | POST | [`/api/v1/workspaces/{workspace_id}/assets/{asset_id}/reindex`](#op-127) | 只重索当前资产 | 登录 | `content:write` |
| 128 | GET | [`/api/v1/workspaces/{workspace_id}/assets/{asset_id}`](#op-128) | 资产详情 | 登录 | 成员 |
| 129 | GET | [`/api/v1/workspaces/{workspace_id}/assets/{asset_id}/export`](#op-129) | 单篇导出 Markdown | 登录 | 成员 |
| 130 | GET | [`/api/v1/workspaces/{workspace_id}/assets/{asset_id}/export/wechat`](#op-130) | 单篇导出公众号 HTML | 登录 | 成员 |
| 131 | DELETE | [`/api/v1/workspaces/{workspace_id}/assets/{asset_id}`](#op-131) | 移入回收站 | 登录 | `content:write` |
| 132 | DELETE | [`/api/v1/workspaces/{workspace_id}/assets/{asset_id}/purge`](#op-132) | 彻底删除（不可恢复） | 登录 | `content:write` |
| 133 | POST | [`/api/v1/workspaces/{workspace_id}/assets/{asset_id}/trash/restore`](#op-133) | 从回收站恢复 | 登录 | `content:write` |
| 134 | PATCH | [`/api/v1/workspaces/{workspace_id}/assets/{asset_id}`](#op-134) | 更新资产元数据 | 登录 | `content:write` |
| 135 | GET | [`/api/v1/workspaces/{workspace_id}/assets/{asset_id}/versions`](#op-135) | 资产版本历史 | 登录 | 成员 |
| 136 | POST | [`/api/v1/workspaces/{workspace_id}/assets/{asset_id}/versions`](#op-136) | 新增资产版本 | 登录 | `content:write` |
| 137 | POST | [`/api/v1/workspaces/{workspace_id}/assets/{asset_id}/variants`](#op-137) | 从母资产生成变体 | 登录 | `content:write` |
| 138 | GET | [`/api/v1/workspaces/{workspace_id}/assets/{asset_id}/variants`](#op-138) | 资产变体列表 | 登录 | 成员 |
| 139 | PUT | [`/api/v1/workspaces/{workspace_id}/assets/{asset_id}/brief`](#op-139) | 更新 Brief 资产（新增版本） | 登录 | `content:write` |
| 140 | POST | [`/api/v1/workspaces/{workspace_id}/assets/{asset_id}/variants/generate`](#op-140) | 用 Skill 生成变体 | 登录 | `content:write` |
| 141 | POST | [`/api/v1/workspaces/{workspace_id}/assets/{asset_id}/detach`](#op-141) | 变体脱钩 | 登录 | `content:write` |
| 142 | GET | [`/api/v1/workspaces/{workspace_id}/assets/{asset_id}/variant-group`](#op-142) | 查看变体组 | 登录 | 成员 |
| 143 | GET | [`/api/v1/workspaces/{workspace_id}/assets/{asset_id}/fact-check`](#op-143) | 当前版本事实检查结果 | 登录 | 成员 |
| 144 | GET | [`/api/v1/workspaces/{workspace_id}/assets/{asset_id}/tags`](#op-144) | 资产标签 | 登录 | 成员 |
| 145 | PUT | [`/api/v1/workspaces/{workspace_id}/assets/{asset_id}/tags`](#op-145) | 设置资产标签 | 登录 | `content:write` |
| 146 | POST | [`/api/v1/workspaces/{workspace_id}/assets/{asset_id}/ready`](#op-146) | 标记 READY（署名） | 登录 | `content:write` |
| 147 | POST | [`/api/v1/workspaces/{workspace_id}/assets/{asset_id}/restore`](#op-147) | 恢复归档资产 | 登录 | `content:write` |
| 148 | POST | [`/api/v1/workspaces/{workspace_id}/assets/{asset_id}/archive`](#op-148) | 归档资产 | 登录 | `content:write` |
| 149 | GET | [`/api/v1/workspaces/{workspace_id}/assets/{asset_id}/permissions`](#op-149) | 资产权限 | 登录 | 成员 |
| 150 | PUT | [`/api/v1/workspaces/{workspace_id}/assets/{asset_id}/permissions`](#op-150) | 替换资产权限 | 登录 | `content:write` |
| 151 | GET | [`/api/v1/workspaces/{workspace_id}/media`](#op-151) | 素材库列表 / 搜索 | 登录 | 成员 |
| 152 | GET | [`/api/v1/workspaces/{workspace_id}/media/{asset_id}`](#op-152) | 素材详情 | 登录 | 成员 |
| 153 | POST | [`/api/v1/workspaces/{workspace_id}/media/upload/presign`](#op-153) | 申请图片上传地址 | 登录 | `content:write` |
| 154 | POST | [`/api/v1/workspaces/{workspace_id}/media/upload/{media_id}/commit`](#op-154) | 确认图片上传 | 登录 | `content:write` |
| 155 | DELETE | [`/api/v1/workspaces/{workspace_id}/media/{asset_id}`](#op-155) | 删除素材 | 登录 | `content:write` |
| 156 | GET | [`/api/v1/workspaces/{workspace_id}/collections`](#op-156) | 集合列表 | 登录 | 成员 |
| 157 | POST | [`/api/v1/workspaces/{workspace_id}/collections`](#op-157) | 创建集合 | 登录 | `content:write` |
| 158 | PATCH | [`/api/v1/workspaces/{workspace_id}/collections/{collection_id}`](#op-158) | 更新集合 | 登录 | `content:write` |
| 159 | POST | [`/api/v1/workspaces/{workspace_id}/collections/{collection_id}/archive`](#op-159) | 归档集合 | 登录 | `content:write` |
| 160 | GET | [`/api/v1/workspaces/{workspace_id}/collections/{collection_id}/permissions`](#op-160) | 集合权限 | 登录 | 成员 |
| 161 | PUT | [`/api/v1/workspaces/{workspace_id}/collections/{collection_id}/permissions`](#op-161) | 替换集合权限 | 登录 | `content:write` |
| 162 | GET | [`/api/v1/workspaces/{workspace_id}/collections/{collection_id}/assets`](#op-162) | 集合内资产 | 登录 | 成员 |
| 163 | POST | [`/api/v1/workspaces/{workspace_id}/collections/{collection_id}/items/{content_id}`](#op-163) | 加入集合 | 登录 | `content:write` |
| 164 | DELETE | [`/api/v1/workspaces/{workspace_id}/collections/{collection_id}/items/{content_id}`](#op-164) | 移出集合 | 登录 | `content:write` |
| 165 | DELETE | [`/api/v1/workspaces/{workspace_id}/collections/{collection_id}`](#op-165) | 删除集合 | 登录 | `content:write` |
| 166 | GET | [`/api/v1/workspaces/{workspace_id}/taxonomy/tags`](#op-166) | 标签列表 | 登录 | 成员 |
| 167 | POST | [`/api/v1/workspaces/{workspace_id}/taxonomy/tags`](#op-167) | 创建标签 | 登录 | `content:write` |
| 168 | PATCH | [`/api/v1/workspaces/{workspace_id}/taxonomy/tags/{tag_id}`](#op-168) | 更新标签 | 登录 | `content:write` |
| 169 | POST | [`/api/v1/workspaces/{workspace_id}/taxonomy/tags/{tag_id}/archive`](#op-169) | 归档标签 | 登录 | `content:write` |

<a id="op-119"></a>
#### 119. `POST /api/v1/workspaces/{workspace_id}/assets` — 创建资产

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [AssetCreate](#schema-AssetCreate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `title` | string | 是 | — | 长度：1–300 |
| `body` | string \| null | 否 | — | — |
| `asset_type` | string | 否 | `"ARTICLE"` | 枚举：`ARTICLE` / `POST` / `SCRIPT` / `AUDIO` / `NOTE` / `SUMMARY` / `BRIEF` / `TEMPLATE` / `FAQ` / `VARIANT` |
| `asset_kind` | string | 否 | `"COMPOSED"` | 枚举：`SOURCE` / `DERIVED` / `COMPOSED` |
| `summary` | string \| null | 否 | — | — |
| `source_type` | string | 否 | `"GENERATED"` | 枚举：`UPLOAD` / `URL` / `PASTE` / `GENERATED` / `CHAT` / `IMPORT` |
| `source_ref` | string \| null | 否 | — | — |
| `parent_asset_id` | string \| null | 否 | — | — |
| `collection_id` | string \| null | 否 | — | — |
| `visibility` | string | 否 | `"WORKSPACE"` | 枚举：`PRIVATE` / `WORKSPACE` / `SHARED` |
| `language` | string | 否 | `"zh"` | 长度：2–16 |

**响应**

| 状态 | 内容 |
|---|---|
| 201 | [xing__schemas__asset__AssetOut](#schema-xing__schemas__asset__AssetOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-120"></a>
#### 120. `GET /api/v1/workspaces/{workspace_id}/assets` — 资产列表

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `asset_type` | query | string \| null | 否 | — | — |
| `asset_kind` | query | string \| null | 否 | — | — |
| `status` | query | string \| null | 否 | — | — |
| `collection_id` | query | string \| null | 否 | — | — |
| `q` | query | string \| null | 否 | — | — |
| `limit` | query | integer | 否 | `50` | 取值：1–100 |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [xing__schemas__asset__AssetOut](#schema-xing__schemas__asset__AssetOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-121"></a>
#### 121. `POST /api/v1/workspaces/{workspace_id}/assets/import` — 导入文本并建立索引

P0 先支持粘贴文本；文件/URL 复用同一套分块与向量化链路。

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [AssetImport](#schema-AssetImport)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `title` | string | 是 | — | 长度：1–300 |
| `text` | string | 是 | — | 长度：1–2000000 |
| `asset_type` | string | 否 | `"NOTE"` | 枚举：`ARTICLE` / `POST` / `SCRIPT` / `AUDIO` / `NOTE` / `SUMMARY` / `BRIEF` / `TEMPLATE` / `FAQ` / `VARIANT` |
| `asset_kind` | string | 否 | `"SOURCE"` | 枚举：`SOURCE` / `DERIVED` / `COMPOSED` |
| `summary` | string \| null | 否 | — | — |
| `source_type` | string | 否 | `"PASTE"` | 枚举：`UPLOAD` / `URL` / `PASTE` / `GENERATED` / `CHAT` / `IMPORT` |
| `source_ref` | string \| null | 否 | — | — |
| `parent_asset_id` | string \| null | 否 | — | — |
| `collection_id` | string \| null | 否 | — | — |
| `visibility` | string | 否 | `"WORKSPACE"` | 枚举：`PRIVATE` / `WORKSPACE` / `SHARED` |
| `language` | string | 否 | `"zh"` | 长度：2–16 |

**响应**

| 状态 | 内容 |
|---|---|
| 201 | [AssetImportOut](#schema-AssetImportOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-122"></a>
#### 122. `POST /api/v1/workspaces/{workspace_id}/assets/import-url` — 从网页导入资产

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [AssetUrlImport](#schema-AssetUrlImport)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `url` | string | 是 | — | 长度：8–2048 |

**响应**

| 状态 | 内容 |
|---|---|
| 201 | [AssetImportOut](#schema-AssetImportOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-123"></a>
#### 123. `POST /api/v1/workspaces/{workspace_id}/assets/import-file` — 上传文件并建立索引

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `multipart/form-data` · [Body_import_file_api_v1_workspaces__workspace_id__assets_import_file_post](#schema-Body_import_file_api_v1_workspaces__workspace_id__assets_import_file_post)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `file` | string | 是 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 201 | [AssetImportOut](#schema-AssetImportOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-124"></a>
#### 124. `GET /api/v1/workspaces/{workspace_id}/assets/trash` — 回收站列表

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `limit` | query | integer | 否 | `50` | 取值：1–200 |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [TrashedAssetOut](#schema-TrashedAssetOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-125"></a>
#### 125. `POST /api/v1/workspaces/{workspace_id}/assets/trash/empty` — 清空回收站

清空回收站。

必须放在 ``/{asset_id}`` 之前：``trash`` 不是合法 UUID，路径参数版本
会把它当 id 解析并返回 422，用户看到的错误与真实原因完全无关。

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `confirm` | query | boolean | 否 | `false` | 必须显式传 true；必须显式传 true |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | map<string, integer> |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-126"></a>
#### 126. `GET /api/v1/workspaces/{workspace_id}/assets/export` — 整库导出 ZIP

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | 无响应体 |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-127"></a>
#### 127. `POST /api/v1/workspaces/{workspace_id}/assets/{asset_id}/reindex` — 只重索当前资产

**认证** 需要登录 · 权限 `content:write` · **异步** 202 + `TaskRef`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `asset_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 202 | [TaskRef](#schema-TaskRef) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-128"></a>
#### 128. `GET /api/v1/workspaces/{workspace_id}/assets/{asset_id}` — 资产详情

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `asset_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [xing__schemas__asset__AssetOut](#schema-xing__schemas__asset__AssetOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-129"></a>
#### 129. `GET /api/v1/workspaces/{workspace_id}/assets/{asset_id}/export` — 单篇导出 Markdown

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `asset_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | 无响应体 |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-130"></a>
#### 130. `GET /api/v1/workspaces/{workspace_id}/assets/{asset_id}/export/wechat` — 单篇导出公众号 HTML

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `asset_id` | path | string | 是 | — | 格式：uuid |
| `with_title` | query | boolean | 否 | `true` | — |
| `with_summary` | query | boolean | 否 | `true` | — |
| `template` | query | string | 否 | `"paper"` | 排版模板 id，见 /wechat/templates；排版模板 id，见 /wechat/templates |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | 无响应体 |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-131"></a>
#### 131. `DELETE /api/v1/workspaces/{workspace_id}/assets/{asset_id}` — 移入回收站

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `asset_id` | path | string | 是 | — | 格式：uuid |
| `confirm` | query | boolean | 否 | `false` | 必须显式传 true；必须显式传 true |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [TrashedAssetOut](#schema-TrashedAssetOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-132"></a>
#### 132. `DELETE /api/v1/workspaces/{workspace_id}/assets/{asset_id}/purge` — 彻底删除（不可恢复）

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `asset_id` | path | string | 是 | — | 格式：uuid |
| `confirm` | query | boolean | 否 | `false` | 必须显式传 true；必须显式传 true |

**响应**

| 状态 | 内容 |
|---|---|
| 204 | 无响应体 |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-133"></a>
#### 133. `POST /api/v1/workspaces/{workspace_id}/assets/{asset_id}/trash/restore` — 从回收站恢复

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `asset_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [xing__schemas__asset__AssetOut](#schema-xing__schemas__asset__AssetOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-134"></a>
#### 134. `PATCH /api/v1/workspaces/{workspace_id}/assets/{asset_id}` — 更新资产元数据

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `asset_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [AssetUpdate](#schema-AssetUpdate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `title` | string \| null | 否 | — | — |
| `summary` | string \| null | 否 | — | — |
| `asset_type` | string \| null | 否 | — | — |
| `asset_kind` | string \| null | 否 | — | — |
| `source_type` | string \| null | 否 | — | — |
| `source_ref` | string \| null | 否 | — | — |
| `collection_id` | string \| null | 否 | — | — |
| `visibility` | string \| null | 否 | — | — |
| `language` | string \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [xing__schemas__asset__AssetOut](#schema-xing__schemas__asset__AssetOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-135"></a>
#### 135. `GET /api/v1/workspaces/{workspace_id}/assets/{asset_id}/versions` — 资产版本历史

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `asset_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [ContentVersionOut](#schema-ContentVersionOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-136"></a>
#### 136. `POST /api/v1/workspaces/{workspace_id}/assets/{asset_id}/versions` — 新增资产版本

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `asset_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [ContentVersionCreate](#schema-ContentVersionCreate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `body` | string | 是 | — | 长度：1–∞ |
| `title` | string \| null | 否 | — | — |
| `change_summary` | string \| null | 否 | — | — |
| `source` | string \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 201 | [xing__schemas__asset__AssetOut](#schema-xing__schemas__asset__AssetOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-137"></a>
#### 137. `POST /api/v1/workspaces/{workspace_id}/assets/{asset_id}/variants` — 从母资产生成变体

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `asset_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [AssetVariantCreate](#schema-AssetVariantCreate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `title` | string \| null | 否 | — | — |
| `asset_type` | string | 否 | `"POST"` | 枚举：`ARTICLE` / `POST` / `SCRIPT` / `AUDIO` / `NOTE` / `SUMMARY` / `BRIEF` / `TEMPLATE` / `FAQ` / `VARIANT` |
| `body` | string \| null | 否 | — | — |
| `collection_id` | string \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 201 | [xing__schemas__asset__AssetOut](#schema-xing__schemas__asset__AssetOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-138"></a>
#### 138. `GET /api/v1/workspaces/{workspace_id}/assets/{asset_id}/variants` — 资产变体列表

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `asset_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [xing__schemas__asset__AssetOut](#schema-xing__schemas__asset__AssetOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-139"></a>
#### 139. `PUT /api/v1/workspaces/{workspace_id}/assets/{asset_id}/brief` — 更新 Brief 资产（新增版本）

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `asset_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [AssetBriefUpdate](#schema-AssetBriefUpdate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `brief` | [BriefDoc](#schema-BriefDoc) | 是 | — | — |
| `change_summary` | string | 是 | — | 长度：1–300 |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [xing__schemas__asset__AssetOut](#schema-xing__schemas__asset__AssetOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-140"></a>
#### 140. `POST /api/v1/workspaces/{workspace_id}/assets/{asset_id}/variants/generate` — 用 Skill 生成变体

**认证** 需要登录 · 权限 `content:write` · **异步** 202 + `TaskRef`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `asset_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [VariantGenerate](#schema-VariantGenerate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `asset_type` | string | 否 | `"POST"` | 枚举：`ARTICLE` / `POST` / `SCRIPT` / `AUDIO` / `NOTE` / `SUMMARY` / `BRIEF` / `TEMPLATE` / `FAQ` / `VARIANT` |
| `skill_key` | string | 否 | `"variant.post"` | 长度：1–100 |
| `instruction` | string \| null | 否 | — | — |
| `audience` | string \| null | 否 | — | — |
| `params` | object | 否 | — | — |
| `collection_id` | string \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 202 | [TaskRef](#schema-TaskRef) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-141"></a>
#### 141. `POST /api/v1/workspaces/{workspace_id}/assets/{asset_id}/detach` — 变体脱钩

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `asset_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [xing__schemas__asset__AssetOut](#schema-xing__schemas__asset__AssetOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-142"></a>
#### 142. `GET /api/v1/workspaces/{workspace_id}/assets/{asset_id}/variant-group` — 查看变体组

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `asset_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [VariantGroupOut](#schema-VariantGroupOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-143"></a>
#### 143. `GET /api/v1/workspaces/{workspace_id}/assets/{asset_id}/fact-check` — 当前版本事实检查结果

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `asset_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [FactCheckOut](#schema-FactCheckOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-144"></a>
#### 144. `GET /api/v1/workspaces/{workspace_id}/assets/{asset_id}/tags` — 资产标签

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `asset_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [AssetTagOut](#schema-AssetTagOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-145"></a>
#### 145. `PUT /api/v1/workspaces/{workspace_id}/assets/{asset_id}/tags` — 设置资产标签

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `asset_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [AssetTagsSet](#schema-AssetTagsSet)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `tag_ids` | string[] | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [AssetTagOut](#schema-AssetTagOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-146"></a>
#### 146. `POST /api/v1/workspaces/{workspace_id}/assets/{asset_id}/ready` — 标记 READY（署名）

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `asset_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [AssetReady](#schema-AssetReady)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `note` | string \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [xing__schemas__asset__AssetOut](#schema-xing__schemas__asset__AssetOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-147"></a>
#### 147. `POST /api/v1/workspaces/{workspace_id}/assets/{asset_id}/restore` — 恢复归档资产

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `asset_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [xing__schemas__asset__AssetOut](#schema-xing__schemas__asset__AssetOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-148"></a>
#### 148. `POST /api/v1/workspaces/{workspace_id}/assets/{asset_id}/archive` — 归档资产

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `asset_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [xing__schemas__asset__AssetOut](#schema-xing__schemas__asset__AssetOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-149"></a>
#### 149. `GET /api/v1/workspaces/{workspace_id}/assets/{asset_id}/permissions` — 资产权限

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `asset_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [PermissionsOut](#schema-PermissionsOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-150"></a>
#### 150. `PUT /api/v1/workspaces/{workspace_id}/assets/{asset_id}/permissions` — 替换资产权限

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `asset_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [PermissionsUpdate](#schema-PermissionsUpdate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `visibility` | string | 是 | — | 枚举：`PRIVATE` / `WORKSPACE` / `SHARED` |
| `grants` | [PermissionGrantIn](#schema-PermissionGrantIn)[] | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [PermissionsOut](#schema-PermissionsOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-151"></a>
#### 151. `GET /api/v1/workspaces/{workspace_id}/media` — 素材库列表 / 搜索

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `query` | query | string \| null | 否 | — | — |
| `source_type` | query | string \| null | 否 | — | — |
| `license_type` | query | string \| null | 否 | — | — |
| `tags` | query | string \| null | 否 | — | — |
| `limit` | query | integer | 否 | `30` | 取值：1–100 |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [MediaAssetOut](#schema-MediaAssetOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-152"></a>
#### 152. `GET /api/v1/workspaces/{workspace_id}/media/{asset_id}` — 素材详情

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `asset_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [MediaAssetOut](#schema-MediaAssetOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-153"></a>
#### 153. `POST /api/v1/workspaces/{workspace_id}/media/upload/presign` — 申请图片上传地址

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [MediaUploadPresignIn](#schema-MediaUploadPresignIn)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `filename` | string | 是 | — | 长度：1–255 |
| `content_type` | string | 否 | `"image/jpeg"` | 长度：0–100 |
| `size_bytes` | integer | 是 | — | 取值：−∞–20971520.0 |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [MediaUploadPresignOut](#schema-MediaUploadPresignOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-154"></a>
#### 154. `POST /api/v1/workspaces/{workspace_id}/media/upload/{media_id}/commit` — 确认图片上传

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `media_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [MediaUploadCommitOut](#schema-MediaUploadCommitOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-155"></a>
#### 155. `DELETE /api/v1/workspaces/{workspace_id}/media/{asset_id}` — 删除素材

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `asset_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 204 | 无响应体 |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-156"></a>
#### 156. `GET /api/v1/workspaces/{workspace_id}/collections` — 集合列表

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `include_archived` | query | boolean | 否 | `false` | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [CollectionOut](#schema-CollectionOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-157"></a>
#### 157. `POST /api/v1/workspaces/{workspace_id}/collections` — 创建集合

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [CollectionCreate](#schema-CollectionCreate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `name` | string | 是 | — | 长度：1–120 |
| `description` | string \| null | 否 | — | — |
| `kind` | string | 否 | `"SERIES"` | 枚举：`SERIES` / `PROJECT` / `CLIENT` / `TOPIC` |
| `visibility` | string | 否 | `"WORKSPACE"` | 枚举：`PRIVATE` / `WORKSPACE` / `SHARED` |

**响应**

| 状态 | 内容 |
|---|---|
| 201 | [CollectionOut](#schema-CollectionOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-158"></a>
#### 158. `PATCH /api/v1/workspaces/{workspace_id}/collections/{collection_id}` — 更新集合

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `collection_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [CollectionUpdate](#schema-CollectionUpdate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `name` | string \| null | 否 | — | — |
| `description` | string \| null | 否 | — | — |
| `kind` | string \| null | 否 | — | — |
| `visibility` | string \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [CollectionOut](#schema-CollectionOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-159"></a>
#### 159. `POST /api/v1/workspaces/{workspace_id}/collections/{collection_id}/archive` — 归档集合

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `collection_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [CollectionOut](#schema-CollectionOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-160"></a>
#### 160. `GET /api/v1/workspaces/{workspace_id}/collections/{collection_id}/permissions` — 集合权限

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `collection_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [PermissionsOut](#schema-PermissionsOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-161"></a>
#### 161. `PUT /api/v1/workspaces/{workspace_id}/collections/{collection_id}/permissions` — 替换集合权限

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `collection_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [PermissionsUpdate](#schema-PermissionsUpdate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `visibility` | string | 是 | — | 枚举：`PRIVATE` / `WORKSPACE` / `SHARED` |
| `grants` | [PermissionGrantIn](#schema-PermissionGrantIn)[] | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [PermissionsOut](#schema-PermissionsOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-162"></a>
#### 162. `GET /api/v1/workspaces/{workspace_id}/collections/{collection_id}/assets` — 集合内资产

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `collection_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [xing__schemas__asset__AssetOut](#schema-xing__schemas__asset__AssetOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-163"></a>
#### 163. `POST /api/v1/workspaces/{workspace_id}/collections/{collection_id}/items/{content_id}` — 加入集合

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `collection_id` | path | string | 是 | — | 格式：uuid |
| `content_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 204 | 无响应体 |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-164"></a>
#### 164. `DELETE /api/v1/workspaces/{workspace_id}/collections/{collection_id}/items/{content_id}` — 移出集合

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `collection_id` | path | string | 是 | — | 格式：uuid |
| `content_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 204 | 无响应体 |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-165"></a>
#### 165. `DELETE /api/v1/workspaces/{workspace_id}/collections/{collection_id}` — 删除集合

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `collection_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 204 | 无响应体 |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-166"></a>
#### 166. `GET /api/v1/workspaces/{workspace_id}/taxonomy/tags` — 标签列表

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `dimension` | query | string \| null | 否 | — | — |
| `include_archived` | query | boolean | 否 | `false` | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [TagOut](#schema-TagOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-167"></a>
#### 167. `POST /api/v1/workspaces/{workspace_id}/taxonomy/tags` — 创建标签

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [TagCreate](#schema-TagCreate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `dimension` | string | 是 | — | 枚举：`TOPIC` / `AUDIENCE` / `FUNNEL` / `GENRE` / `CHANNEL` / `SENSITIVITY` |
| `name` | string | 是 | — | 长度：1–80 |
| `description` | string \| null | 否 | — | — |
| `parent_id` | string \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 201 | [TagOut](#schema-TagOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-168"></a>
#### 168. `PATCH /api/v1/workspaces/{workspace_id}/taxonomy/tags/{tag_id}` — 更新标签

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `tag_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [TagUpdate](#schema-TagUpdate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `name` | string \| null | 否 | — | — |
| `description` | string \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [TagOut](#schema-TagOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-169"></a>
#### 169. `POST /api/v1/workspaces/{workspace_id}/taxonomy/tags/{tag_id}/archive` — 归档标签

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `tag_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [TagOut](#schema-TagOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

---

<a id="domain-creative"></a>
### 2.11 创作工作台（38 个操作）

先谈清楚写什么，再写：创作会话挖信号/出创意/写简报，对话接口产出简报与初稿，ASK 负责基于内容的问答，推荐接口聚合发现页数据。

**本域错误码**

| HTTP | code | 说明 |
|---|---|---|
| 400 | `SCOPE_IDS_REQUIRED` | 按标签选择时至少要给一个标签 / 按集合选择时至少要给一个集合 / 按单篇选择时至少要给一篇 |
| 404 | `ASSET_NOT_FOUND` | 资产不存在 |
| 404 | `ASSET_VERSION_NOT_FOUND` | 资产还没有正文版本 |
| 404 | `BRIEF_NOT_FOUND` | 这个创意还没有简报 / 简报不存在 |
| 404 | `COLLECTION_NOT_FOUND` | 集合不存在或已归档 / 集合不存在 |
| 404 | `CONTENT_NOT_FOUND` | 有内容不存在或不属于当前工作区 / 文章不存在 / 这篇文章还没有正文版本 / 内容不存在 |
| 404 | `CONVERSATION_NOT_FOUND` | 会话不存在 / 对话不存在 |
| 404 | `EVENT_NOT_FOUND` | 事件不存在 |
| 404 | `IDEA_NOT_FOUND` | 创意不存在 |
| 404 | `MESSAGE_NOT_FOUND` | 消息不存在 |
| 404 | `PARENT_ASSET_NOT_FOUND` | 父资产不存在 |
| 404 | `RESOURCE_NOT_FOUND` | 资源不存在或无权访问 |
| 404 | `SESSION_NOT_FOUND` | 创作会话不存在 |
| 404 | `TASK_NOT_FOUND` | 任务不存在 |
| 404 | `TOPIC_NOT_FOUND` | 选题不存在 |
| 404 | `VERDICT_NOT_FOUND` | 线索判定不存在 |
| 404 | `VOICE_FEEDBACK_NOT_FOUND` | 反馈事件不存在 |
| 409 | `ASSET_ARCHIVED` | 资产已归档，恢复后才能对话 / 已归档的资产不能修改 |
| 409 | `ASSET_EMPTY` | 资产还没有正文版本，不能标记 READY / 母资产还没有正文版本，不能生成变体 |
| 409 | `ASSET_NOT_ARCHIVED` | 资产未归档 |
| 409 | `BRIEF_UNREADABLE` | 这条消息里没有可用的简报 |
| 409 | `CONTENT_ARCHIVED` | 已归档的内容不能审核 / 已归档的内容不能新增版本 |
| 409 | `IDEA_ARCHIVED` | 已归档的创意不能编辑 / 已归档的创意不能采纳 / 已归档的创意不能拒绝 |
| 409 | `IDEA_HAS_BRIEF` | 这条创意已经写了简报，删掉会连带删掉简报；先处理简报再删 |
| 409 | `IDEA_NOT_SELECTED` | 先采纳这个创意，再生成简报 |
| 409 | `IDEA_REJECTED` | 已拒绝的创意不能提升为选题 |
| 409 | `NOT_ASSISTANT_MESSAGE` | 只能保存助手回答为资产 |
| 409 | `NOT_A_BRIEF` | 这不是一份可编辑的 Brief 资产 |
| 409 | `NO_ACTIVE_STRATEGY` | 没有生效中的战略，无法评估选题相关性；请先创建并激活一条战略 / 没有生效中的战略（或其当前版本不存在），无法记录决策 |
| 409 | `NO_BRIEF` | 还没有确认过的简报，先让模型写一份 |
| 409 | `NO_CONTENT` | 这个会话还没有成稿，先按简报写一版正文 |
| 409 | `SESSION_ALREADY_GENERATED` | 这次会话已经出过创意；要重新生成请带 force=true（会替换未采纳的那批） |
| 409 | `SESSION_ALREADY_MINED` | 这次会话已经挖过信号；要重挖请带 force=true（会替换现有信号） |
| 409 | `SESSION_GENERATING` | 这次会话正在出题，等一下 |
| 409 | `SESSION_IDEAS_DECIDED` | 这次会话里已经有被采纳或拒绝的创意，不能再整批重生成 |
| 409 | `SESSION_MINING` | 这次会话正在挖掘，等一下 |
| 409 | `SESSION_NO_SIGNALS` | 这次会话还没有信号，先挖掘一次再出题 |
| 409 | `SESSION_NO_SOURCES` | 这次会话既没有资产，也没有关联选题 / 至少需要一批资产或一条选题调研 |
| 409 | `TASK_NOT_CANCELLABLE` | 任务已结束，无法取消 |
| 409 | `TASK_NOT_RETRYABLE` | 只有失败或已取消的任务可以重试；成功任务请新建任务 |
| 409 | `TOPIC_IN_USE` | 这篇选题已经选定并在写作中，不能直接删除；先处理它对应的资产 |
| 409 | `TOPIC_NOT_USABLE` | 这条选题已被拒绝或过期 |
| 422 | `ACL_DUPLICATE_GRANT` | 同一主体和权限不能重复授权 |
| 422 | `ACL_GRANTS_REQUIRED` | 共享资源至少需要一条授权 / 共享集合至少需要一条授权 |
| 422 | `ACL_SUBJECT_INVALID` | USER 授权必须且只能提供 user_id / ROLE 授权必须且只能提供 role |
| 422 | `ACL_SUBJECT_NOT_MEMBER` | 只能授权给工作区成员 |
| 422 | `BAD_FEEDBACK_ACTION` | action 只能是 CONSUME 或 REJECT |
| 422 | `BRIEF_PATCH_EMPTY` | 没有提交任何要改的字段 |
| 422 | `EMPTY_UPDATE` | 没有要修改的字段 |
| 422 | `NO_GOAL` | 先说一句要写什么，再生成简报 |
| 422 | `SEGMENT_INDEX_MISMATCH` | 路径里的下标与请求体不一致 |
| 422 | `SESSION_AUDIENCE_REQUIRED` | 这条会话还没有受众：选题简报里没有，战略里也没有，请在创建时填写 |
| 422 | `VOICE_NO_SAMPLES` | 还没有可用来学习风格的正文（导入或定稿后会自动学习） |
| 500 | `ASSET_EVENT_MISSING` | 资产证据落库失败 |
| 500 | `ATOM_SOURCE_MISSING` | 知识条目既没有知识资产也没有来源内容 |

**端点索引**

| # | 方法 | 路径 | 说明 | 认证 | 权限 |
|---|---|---|---|---|---|
| 170 | GET | [`/api/v1/workspaces/{workspace_id}/creative/asset-pipeline`](#op-170) | 资产派生链路体检 | 登录 | 成员 |
| 171 | POST | [`/api/v1/workspaces/{workspace_id}/creative/scope/preview`](#op-171) | 预览资产范围 | 登录 | 成员 |
| 172 | POST | [`/api/v1/workspaces/{workspace_id}/creative/sessions`](#op-172) | 创建创作会话 | 登录 | `content:write` |
| 173 | GET | [`/api/v1/workspaces/{workspace_id}/creative/sessions`](#op-173) | 会话列表 | 登录 | 成员 |
| 174 | GET | [`/api/v1/workspaces/{workspace_id}/creative/sessions/{session_id}`](#op-174) | 会话详情 | 登录 | 成员 |
| 175 | POST | [`/api/v1/workspaces/{workspace_id}/creative/sessions/{session_id}/mine`](#op-175) | 挖掘信号 | 登录 | `content:write` |
| 176 | GET | [`/api/v1/workspaces/{workspace_id}/creative/sessions/{session_id}/signals`](#op-176) | 信号列表 | 登录 | 成员 |
| 177 | POST | [`/api/v1/workspaces/{workspace_id}/creative/sessions/{session_id}/ideas/generate`](#op-177) | 生成创意 | 登录 | `content:write` |
| 178 | GET | [`/api/v1/workspaces/{workspace_id}/creative/sessions/{session_id}/ideas`](#op-178) | 创意列表 | 登录 | 成员 |
| 179 | GET | [`/api/v1/workspaces/{workspace_id}/creative/ideas/{idea_id}`](#op-179) | 创意详情 | 登录 | 成员 |
| 180 | PATCH | [`/api/v1/workspaces/{workspace_id}/creative/ideas/{idea_id}`](#op-180) | 编辑创意 | 登录 | `content:write` |
| 181 | POST | [`/api/v1/workspaces/{workspace_id}/creative/ideas/{idea_id}/select`](#op-181) | 采纳创意 | 登录 | `content:write` |
| 182 | POST | [`/api/v1/workspaces/{workspace_id}/creative/ideas/{idea_id}/reject`](#op-182) | 拒绝创意 | 登录 | `content:write` |
| 183 | POST | [`/api/v1/workspaces/{workspace_id}/creative/ideas/{idea_id}/brief`](#op-183) | 从创意生成简报并排初稿 | 登录 | `content:write` |
| 184 | GET | [`/api/v1/workspaces/{workspace_id}/creative/ideas/{idea_id}/brief`](#op-184) | 创意简报 | 登录 | 成员 |
| 185 | PATCH | [`/api/v1/workspaces/{workspace_id}/creative/ideas/{idea_id}/brief`](#op-185) | 修改简报（留一个新版本） | 登录 | `content:write` |
| 186 | GET | [`/api/v1/workspaces/{workspace_id}/creative/ideas/{idea_id}/feedback`](#op-186) | 创意评价历史 | 登录 | 成员 |
| 187 | GET | [`/api/v1/workspaces/{workspace_id}/creative/asset-candidates`](#op-187) | 资产派生候选 | 登录 | 成员 |
| 188 | POST | [`/api/v1/workspaces/{workspace_id}/creative/ideas/{idea_id}/promote-to-topic`](#op-188) | 创意提升为选题 | 登录 | `content:write` |
| 189 | DELETE | [`/api/v1/workspaces/{workspace_id}/creative/sessions/{session_id}`](#op-189) | 删除创作会话 | 登录 | `content:write` |
| 190 | DELETE | [`/api/v1/workspaces/{workspace_id}/creative/ideas/{idea_id}`](#op-190) | 删除创意 | 登录 | `content:write` |
| 191 | POST | [`/api/v1/workspaces/{workspace_id}/conversations`](#op-191) | 建会话 | 登录 | `content:write` |
| 192 | GET | [`/api/v1/workspaces/{workspace_id}/conversations`](#op-192) | 会话列表 | 登录 | 成员 |
| 193 | GET | [`/api/v1/workspaces/{workspace_id}/conversations/{conversation_id}`](#op-193) | 会话详情 | 登录 | 成员 |
| 194 | PATCH | [`/api/v1/workspaces/{workspace_id}/conversations/{conversation_id}`](#op-194) | 改标题 / 归档 | 登录 | `content:write` |
| 195 | POST | [`/api/v1/workspaces/{workspace_id}/conversations/{conversation_id}/messages`](#op-195) | 发一条消息 | 登录 | `content:write` |
| 196 | POST | [`/api/v1/workspaces/{workspace_id}/conversations/{conversation_id}/briefs`](#op-196) | 生成简报 | 登录 | `content:write` |
| 197 | PATCH | [`/api/v1/workspaces/{workspace_id}/conversations/{conversation_id}/brief`](#op-197) | 改简报 | 登录 | `content:write` |
| 198 | POST | [`/api/v1/workspaces/{workspace_id}/conversations/{conversation_id}/drafts`](#op-198) | 按简报写正文 | 登录 | `content:write` |
| 199 | POST | [`/api/v1/workspaces/{workspace_id}/conversations/{conversation_id}/segments/{index}/rewrite`](#op-199) | 重写第 N 段 | 登录 | `content:write` |
| 200 | POST | [`/api/v1/workspaces/{workspace_id}/ask/conversations`](#op-200) | 创建 ASK 对话 | 登录 | `content:write` |
| 201 | GET | [`/api/v1/workspaces/{workspace_id}/ask/conversations`](#op-201) | ASK 对话列表 | 登录 | 成员 |
| 202 | GET | [`/api/v1/workspaces/{workspace_id}/ask/conversations/{conversation_id}`](#op-202) | ASK 对话详情 | 登录 | 成员 |
| 203 | POST | [`/api/v1/workspaces/{workspace_id}/ask/conversations/{conversation_id}/messages`](#op-203) | 发消息并得到带引用的回答 | 登录 | `content:write` |
| 204 | POST | [`/api/v1/workspaces/{workspace_id}/ask/conversations/{conversation_id}/messages/{message_id}/save-as-asset`](#op-204) | 把助手回答保存为资产 | 登录 | `content:write` |
| 205 | POST | [`/api/v1/workspaces/{workspace_id}/article-briefs`](#op-205) | 生成文章简报 | 登录 | `content:write` |
| 206 | POST | [`/api/v1/workspaces/{workspace_id}/article-drafts`](#op-206) | 从简报生成初稿 | 登录 | `content:write` |
| 207 | GET | [`/api/v1/workspaces/{workspace_id}/recommendations`](#op-207) | 发现页混合推荐 | 登录 | 成员 |

<a id="op-170"></a>
#### 170. `GET /api/v1/workspaces/{workspace_id}/creative/asset-pipeline` — 资产派生链路体检

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [AssetPipelineOut](#schema-AssetPipelineOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-171"></a>
#### 171. `POST /api/v1/workspaces/{workspace_id}/creative/scope/preview` — 预览资产范围

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [ScopeIn](#schema-ScopeIn)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `mode` | string | 是 | — | 枚举：`ALL` / `COLLECTION` / `TAG` / `ASSET` / `TOPIC` |
| `ids` | string[] | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [ScopePreviewOut](#schema-ScopePreviewOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-172"></a>
#### 172. `POST /api/v1/workspaces/{workspace_id}/creative/sessions` — 创建创作会话

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [SessionCreate](#schema-SessionCreate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `goal` | string | 是 | — | 长度：1–500 |
| `audience` | string \| null | 否 | — | — |
| `format` | string | 是 | — | 长度：1–100 |
| `constraints` | object | 否 | — | — |
| `source_scope` | [ScopeIn](#schema-ScopeIn) \| null | 否 | — | — |
| `topic_id` | string \| null | 否 | — | — |
| `research_mode` | string \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 201 | [xing__schemas__creative__SessionOut](#schema-xing__schemas__creative__SessionOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-173"></a>
#### 173. `GET /api/v1/workspaces/{workspace_id}/creative/sessions` — 会话列表

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `limit` | query | integer | 否 | `20` | 取值：1–100 |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [xing__schemas__creative__SessionOut](#schema-xing__schemas__creative__SessionOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-174"></a>
#### 174. `GET /api/v1/workspaces/{workspace_id}/creative/sessions/{session_id}` — 会话详情

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `session_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [SessionDetailOut](#schema-SessionDetailOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-175"></a>
#### 175. `POST /api/v1/workspaces/{workspace_id}/creative/sessions/{session_id}/mine` — 挖掘信号

**认证** 需要登录 · 权限 `content:write` · **异步** 202 + `TaskRef`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `session_id` | path | string | 是 | — | 格式：uuid |
| `force` | query | boolean | 否 | `false` | 已经挖过、要整体替换现有信号时置 true；已经挖过、要整体替换现有信号时置 true |

**响应**

| 状态 | 内容 |
|---|---|
| 202 | [TaskRef](#schema-TaskRef) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-176"></a>
#### 176. `GET /api/v1/workspaces/{workspace_id}/creative/sessions/{session_id}/signals` — 信号列表

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `session_id` | path | string | 是 | — | 格式：uuid |
| `signal_type` | query | string \| null | 否 | — | 按类型筛选；按类型筛选 |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [SignalOut](#schema-SignalOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-177"></a>
#### 177. `POST /api/v1/workspaces/{workspace_id}/creative/sessions/{session_id}/ideas/generate` — 生成创意

**认证** 需要登录 · 权限 `content:write` · **异步** 202 + `TaskRef`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `session_id` | path | string | 是 | — | 格式：uuid |
| `force` | query | boolean | 否 | `false` | 已经出过一批、要整批替换未采纳的创意时置 true；已经出过一批、要整批替换未采纳的创意时置 true |

**响应**

| 状态 | 内容 |
|---|---|
| 202 | [TaskRef](#schema-TaskRef) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-178"></a>
#### 178. `GET /api/v1/workspaces/{workspace_id}/creative/sessions/{session_id}/ideas` — 创意列表

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `session_id` | path | string | 是 | — | 格式：uuid |
| `status` | query | string \| null | 否 | — | 按状态筛选，如 PROPOSED；按状态筛选，如 PROPOSED |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [IdeaOut](#schema-IdeaOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-179"></a>
#### 179. `GET /api/v1/workspaces/{workspace_id}/creative/ideas/{idea_id}` — 创意详情

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `idea_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [IdeaOut](#schema-IdeaOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-180"></a>
#### 180. `PATCH /api/v1/workspaces/{workspace_id}/creative/ideas/{idea_id}` — 编辑创意

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `idea_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [IdeaUpdate](#schema-IdeaUpdate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `title` | string \| null | 否 | — | — |
| `one_liner` | string \| null | 否 | — | — |
| `thesis` | string \| null | 否 | — | — |
| `angle` | string \| null | 否 | — | — |
| `why_now` | string \| null | 否 | — | — |
| `why_you` | string \| null | 否 | — | — |
| `audience` | string \| null | 否 | — | — |
| `format` | string \| null | 否 | — | — |
| `differentiation` | string \| null | 否 | — | — |
| `risk` | string \| null | 否 | — | — |
| `first_step` | string \| null | 否 | — | — |
| `asset_gap` | string \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [IdeaOut](#schema-IdeaOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-181"></a>
#### 181. `POST /api/v1/workspaces/{workspace_id}/creative/ideas/{idea_id}/select` — 采纳创意

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `idea_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [IdeaOut](#schema-IdeaOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-182"></a>
#### 182. `POST /api/v1/workspaces/{workspace_id}/creative/ideas/{idea_id}/reject` — 拒绝创意

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `idea_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [IdeaReject](#schema-IdeaReject)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `reason_code` | string | 是 | — | 枚举：`NOT_MY_ANGLE` / `TOO_GENERIC` / `NO_EVIDENCE` / `ALREADY_WRITTEN` / `NOT_TIMELY` / `TOO_HARD` / `OTHER` |
| `reason_text` | string \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [IdeaOut](#schema-IdeaOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-183"></a>
#### 183. `POST /api/v1/workspaces/{workspace_id}/creative/ideas/{idea_id}/brief` — 从创意生成简报并排初稿

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `idea_id` | path | string | 是 | — | 格式：uuid |
| `content_type` | query | string | 否 | `"ARTICLE"` | ARTICLE/VIDEO_SCRIPT 等；ARTICLE/VIDEO_SCRIPT 等 |

**响应**

| 状态 | 内容 |
|---|---|
| 201 | [CreativeBriefOut](#schema-CreativeBriefOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-184"></a>
#### 184. `GET /api/v1/workspaces/{workspace_id}/creative/ideas/{idea_id}/brief` — 创意简报

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `idea_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [CreativeBriefOut](#schema-CreativeBriefOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-185"></a>
#### 185. `PATCH /api/v1/workspaces/{workspace_id}/creative/ideas/{idea_id}/brief` — 修改简报（留一个新版本）

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `idea_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [CreativeBriefUpdate](#schema-CreativeBriefUpdate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `working_title` | string \| null | 否 | — | — |
| `goal` | string \| null | 否 | — | — |
| `audience` | string \| null | 否 | — | — |
| `audience_state` | string \| null | 否 | — | — |
| `angle` | string \| null | 否 | — | — |
| `thesis` | string \| null | 否 | — | — |
| `keywords` | string[] \| null | 否 | — | — |
| `title_options` | string[] \| null | 否 | — | — |
| `hook` | string \| null | 否 | — | — |
| `outline` | [BriefSection](#schema-BriefSection)[] \| null | 否 | — | — |
| `story_beats` | string[] \| null | 否 | — | — |
| `style` | string \| null | 否 | — | — |
| `cta` | string \| null | 否 | — | — |
| `risks` | string[] \| null | 否 | — | — |
| `evidence_gaps` | string[] \| null | 否 | — | — |
| `change_summary` | string \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [CreativeBriefOut](#schema-CreativeBriefOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-186"></a>
#### 186. `GET /api/v1/workspaces/{workspace_id}/creative/ideas/{idea_id}/feedback` — 创意评价历史

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `idea_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [CreativeFeedbackOut](#schema-CreativeFeedbackOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-187"></a>
#### 187. `GET /api/v1/workspaces/{workspace_id}/creative/asset-candidates` — 资产派生候选

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `limit` | query | integer | 否 | `20` | 取值：1–50 |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [AssetCandidateOut](#schema-AssetCandidateOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-188"></a>
#### 188. `POST /api/v1/workspaces/{workspace_id}/creative/ideas/{idea_id}/promote-to-topic` — 创意提升为选题

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `idea_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 201 | [TopicOut](#schema-TopicOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-189"></a>
#### 189. `DELETE /api/v1/workspaces/{workspace_id}/creative/sessions/{session_id}` — 删除创作会话

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `session_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 204 | 无响应体 |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-190"></a>
#### 190. `DELETE /api/v1/workspaces/{workspace_id}/creative/ideas/{idea_id}` — 删除创意

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `idea_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 204 | 无响应体 |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-191"></a>
#### 191. `POST /api/v1/workspaces/{workspace_id}/conversations` — 建会话

带 ``content_id`` = 对已有文章继续改；不带 = 从零聊一篇。两者共用同一个面板，所以只有一个端点。

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [ConversationCreate](#schema-ConversationCreate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `title` | string \| null | 否 | — | — |
| `content_id` | string \| null | 否 | — | — |
| `topic_id` | string \| null | 否 | — | — |
| `kind` | string | 否 | `"DRAFT"` | 枚举：`DRAFT` / `REVISE` |

**响应**

| 状态 | 内容 |
|---|---|
| 201 | [ConversationOut](#schema-ConversationOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-192"></a>
#### 192. `GET /api/v1/workspaces/{workspace_id}/conversations` — 会话列表

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `content_id` | query | string \| null | 否 | — | 按文章过滤；按文章过滤 |
| `limit` | query | integer | 否 | `30` | 取值：1–100 |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [ConversationOut](#schema-ConversationOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-193"></a>
#### 193. `GET /api/v1/workspaces/{workspace_id}/conversations/{conversation_id}` — 会话详情

消息按时间升序返回（渲染顺序），分页游标向过去翻：``before=<message_id>``。``current_brief`` 冗余给一份，省掉前端在 messages 里按 id 找。

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `conversation_id` | path | string | 是 | — | 格式：uuid |
| `before` | query | string \| null | 否 | — | 取比这条更早的消息；取比这条更早的消息 |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [ConversationDetail](#schema-ConversationDetail) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-194"></a>
#### 194. `PATCH /api/v1/workspaces/{workspace_id}/conversations/{conversation_id}` — 改标题 / 归档

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `conversation_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [ConversationUpdate](#schema-ConversationUpdate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `title` | string \| null | 否 | — | — |
| `status` | string \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [ConversationOut](#schema-ConversationOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-195"></a>
#### 195. `POST /api/v1/workspaces/{workspace_id}/conversations/{conversation_id}/messages` — 发一条消息

同步返回两条消息：用户那条和助手那条。助手失败不抛错 —— 会以 ``kind=NOTICE`` 的一条消息留在对话里，用户能接着问。

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `conversation_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [MessageCreate](#schema-MessageCreate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `content` | string | 是 | — | 长度：1–4000 |
| `segment_index` | integer \| null | 否 | — | — |
| `segment_hash` | string \| null | 否 | — | — |
| `base_version` | integer \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 201 | [MessageOut](#schema-MessageOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-196"></a>
#### 196. `POST /api/v1/workspaces/{workspace_id}/conversations/{conversation_id}/briefs` — 生成简报

排一个 ``generate_brief`` 任务。同一状态下重复点只排一个 —— 幂等键是「请求时最后一条消息」，简报产出后再点才是真正的重生成。

**认证** 需要登录 · 权限 `content:write` · **异步** 202 + `TaskRef`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `conversation_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [BriefGenerate](#schema-BriefGenerate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `instruction` | string \| null | 否 | — | — |
| `content_type` | string | 否 | `"ARTICLE"` | — |

**响应**

| 状态 | 内容 |
|---|---|
| 202 | [TaskRef](#schema-TaskRef) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-197"></a>
#### 197. `PATCH /api/v1/workspaces/{workspace_id}/conversations/{conversation_id}/brief` — 改简报

插一条新的 BRIEF 消息并把会话指针移过去。旧的那份仍然在对话里。

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `conversation_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [BriefEdit](#schema-BriefEdit)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `brief` | [BriefDoc](#schema-BriefDoc) | 是 | — | — |
| `change_summary` | string \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [MessageOut](#schema-MessageOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-198"></a>
#### 198. `POST /api/v1/workspaces/{workspace_id}/conversations/{conversation_id}/drafts` — 按简报写正文

排一个 ``write_content`` 任务，``brief_doc`` 整个进任务入参。同一份简报重复点只产一版；改了简报自然是新任务。

**认证** 需要登录 · 权限 `content:write` · **异步** 202 + `TaskRef`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `conversation_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [DraftRequest](#schema-DraftRequest)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `brief_message_id` | string \| null | 否 | — | — |
| `content_type` | string | 否 | `"ARTICLE"` | — |
| `title` | string \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 202 | [TaskRef](#schema-TaskRef) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-199"></a>
#### 199. `POST /api/v1/workspaces/{workspace_id}/conversations/{conversation_id}/segments/{index}/rewrite` — 重写第 N 段

排一个 ``rewrite_segment`` 任务。``segment_hash`` 由客户端从当前版本回传 —— 不匹配说明别人刚存了新稿，任务会以 ``SEGMENT_DRIFT`` 失败，前端刷新即可。

**认证** 需要登录 · 权限 `content:write` · **异步** 202 + `TaskRef`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `conversation_id` | path | string | 是 | — | 格式：uuid |
| `index` | path | integer | 是 | — | — |

**请求体** · `application/json` · [SegmentRewriteRequest](#schema-SegmentRewriteRequest)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `base_version` | integer | 是 | — | 取值：1.0–+∞ |
| `segment_index` | integer | 是 | — | 取值：0.0–+∞ |
| `segment_hash` | string | 是 | — | 长度：1–64 |
| `instruction` | string | 是 | — | 长度：1–1000 |

**响应**

| 状态 | 内容 |
|---|---|
| 202 | [TaskRef](#schema-TaskRef) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-200"></a>
#### 200. `POST /api/v1/workspaces/{workspace_id}/ask/conversations` — 创建 ASK 对话

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [AskConversationCreate](#schema-AskConversationCreate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `title` | string \| null | 否 | — | — |
| `scope_type` | string | 否 | `"WORKSPACE"` | 枚举：`WORKSPACE` / `ASSET` |
| `scope_id` | string \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 201 | [ConversationOut](#schema-ConversationOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-201"></a>
#### 201. `GET /api/v1/workspaces/{workspace_id}/ask/conversations` — ASK 对话列表

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `limit` | query | integer | 否 | `50` | 取值：1–100 |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [ConversationOut](#schema-ConversationOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-202"></a>
#### 202. `GET /api/v1/workspaces/{workspace_id}/ask/conversations/{conversation_id}` — ASK 对话详情

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `conversation_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [ConversationDetail](#schema-ConversationDetail) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-203"></a>
#### 203. `POST /api/v1/workspaces/{workspace_id}/ask/conversations/{conversation_id}/messages` — 发消息并得到带引用的回答

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `conversation_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [AskMessageCreate](#schema-AskMessageCreate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `content` | string | 是 | — | 长度：1–4000 |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [AskSendOut](#schema-AskSendOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-204"></a>
#### 204. `POST /api/v1/workspaces/{workspace_id}/ask/conversations/{conversation_id}/messages/{message_id}/save-as-asset` — 把助手回答保存为资产

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `conversation_id` | path | string | 是 | — | 格式：uuid |
| `message_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 201 | [xing__schemas__asset__AssetOut](#schema-xing__schemas__asset__AssetOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-205"></a>
#### 205. `POST /api/v1/workspaces/{workspace_id}/article-briefs` — 生成文章简报

**认证** 需要登录 · 权限 `content:write` · **异步** 202 + `TaskRef`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [ArticleBriefCreate](#schema-ArticleBriefCreate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `topic` | string | 是 | — | 长度：1–500 |
| `objective` | string | 是 | — | 长度：1–300 |
| `audience` | string | 是 | — | 长度：1–300 |
| `source_asset_ids` | string[] | 是 | — | — |
| `channel` | string \| null | 否 | — | — |
| `instruction` | string \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 202 | [TaskRef](#schema-TaskRef) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-206"></a>
#### 206. `POST /api/v1/workspaces/{workspace_id}/article-drafts` — 从简报生成初稿

**认证** 需要登录 · 权限 `content:write` · **异步** 202 + `TaskRef`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [ArticleDraftCreate](#schema-ArticleDraftCreate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `brief_asset_id` | string | 是 | — | 格式：uuid |
| `instruction` | string \| null | 否 | — | — |
| `target_chars` | integer \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 202 | [TaskRef](#schema-TaskRef) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-207"></a>
#### 207. `GET /api/v1/workspaces/{workspace_id}/recommendations` — 发现页混合推荐

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `limit` | query | integer | 否 | `10` | 取值：1–30 |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [RecommendationOut](#schema-RecommendationOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

---

<a id="domain-knowledge"></a>
### 2.12 知识库与记忆（22 个操作）

知识库管理知识条目、资料资产、检索、模板与选题关联；记忆接口管理可复用的长期事实、偏好与图谱。

**本域错误码**

| HTTP | code | 说明 |
|---|---|---|
| 404 | `ASSET_NOT_FOUND` | 没有这份文件 |
| 404 | `ITEM_NOT_FOUND` | 没有这条知识 |
| 404 | `LINK_NOT_FOUND` | 这条知识没有挂在这个选题上 |
| 404 | `TASK_NOT_FOUND` | 任务不存在 |
| 404 | `TEMPLATE_NOT_FOUND` | 没有这个模板 |
| 404 | `TOPIC_NOT_FOUND` | 没有这个选题 |
| 409 | `TASK_NOT_CANCELLABLE` | 任务已结束，无法取消 |
| 409 | `TASK_NOT_RETRYABLE` | 只有失败或已取消的任务可以重试；成功任务请新建任务 |
| 409 | `TEMPLATE_NAME_TAKEN` | 同名模板已存在 |
| 409 | `UPLOAD_MISSING` | 对象存储里没有这个文件，上传可能没完成或已过期 |
| 422 | `CONFIRM_IRREVERSIBLE` | 确认不可撤回；如果这条是错的，请删掉它，而不是取消确认 |
| 422 | `EMPTY_FILE` | 文件是空的 |

**端点索引**

| # | 方法 | 路径 | 说明 | 认证 | 权限 |
|---|---|---|---|---|---|
| 208 | POST | [`/api/v1/workspaces/{workspace_id}/knowledge/assets/presign`](#op-208) | 申请上传位 | 登录 | `knowledge:write` |
| 209 | POST | [`/api/v1/workspaces/{workspace_id}/knowledge/assets/{asset_id}/commit`](#op-209) | 提交上传 | 登录 | `knowledge:write` |
| 210 | GET | [`/api/v1/workspaces/{workspace_id}/knowledge/assets`](#op-210) | 文件列表 | 登录 | 成员 |
| 211 | DELETE | [`/api/v1/workspaces/{workspace_id}/knowledge/assets/{asset_id}`](#op-211) | 删除文件 | 登录 | `knowledge:write` |
| 212 | POST | [`/api/v1/workspaces/{workspace_id}/knowledge/url`](#op-212) | 从网页导入 | 登录 | `knowledge:write` |
| 213 | GET | [`/api/v1/workspaces/{workspace_id}/knowledge/search`](#op-213) | 检索知识库 | 登录 | 成员 |
| 214 | GET | [`/api/v1/workspaces/{workspace_id}/knowledge/templates`](#op-214) | 结构模板列表 | 登录 | 成员 |
| 215 | POST | [`/api/v1/workspaces/{workspace_id}/knowledge/templates`](#op-215) | 新建结构模板 | 登录 | `knowledge:write` |
| 216 | PATCH | [`/api/v1/workspaces/{workspace_id}/knowledge/templates/{template_id}`](#op-216) | 更新结构模板 | 登录 | `knowledge:write` |
| 217 | DELETE | [`/api/v1/workspaces/{workspace_id}/knowledge/templates/{template_id}`](#op-217) | 删除结构模板 | 登录 | `knowledge:write` |
| 218 | POST | [`/api/v1/workspaces/{workspace_id}/knowledge/templates/{template_id}/use`](#op-218) | 记一次模板使用 | 登录 | `knowledge:write` |
| 219 | GET | [`/api/v1/workspaces/{workspace_id}/knowledge/items`](#op-219) | 知识条目列表 | 登录 | 成员 |
| 220 | GET | [`/api/v1/workspaces/{workspace_id}/knowledge/items/{item_id}`](#op-220) | 知识条目详情 | 登录 | 成员 |
| 221 | GET | [`/api/v1/workspaces/{workspace_id}/knowledge/items/{item_id}/topics`](#op-221) | 这条知识被哪些选题引用 | 登录 | 成员 |
| 222 | PATCH | [`/api/v1/workspaces/{workspace_id}/knowledge/items/{item_id}`](#op-222) | 校订知识条目 | 登录 | `knowledge:write` |
| 223 | GET | [`/api/v1/workspaces/{workspace_id}/memories`](#op-223) | 记忆列表 | 登录 | `memory:read` |
| 224 | POST | [`/api/v1/workspaces/{workspace_id}/memories`](#op-224) | 记住一条事实 | 登录 | `memory:write` |
| 225 | GET | [`/api/v1/workspaces/{workspace_id}/memories/graph`](#op-225) | 记忆图谱（节点/边） | 登录 | `memory:read` |
| 226 | POST | [`/api/v1/workspaces/{workspace_id}/memories/search`](#op-226) | 记忆混合检索 | 登录 | `memory:read` |
| 227 | PATCH | [`/api/v1/workspaces/{workspace_id}/memories/{memory_id}`](#op-227) | 修改记忆（产生新版本） | 登录 | `memory:write` |
| 228 | DELETE | [`/api/v1/workspaces/{workspace_id}/memories/{memory_id}`](#op-228) | 删除记忆（软删除） | 登录 | `memory:write` |
| 229 | POST | [`/api/v1/workspaces/{workspace_id}/memories/{memory_id}/feedback`](#op-229) | 记忆反馈 | 登录 | `memory:write` |

<a id="op-208"></a>
#### 208. `POST /api/v1/workspaces/{workspace_id}/knowledge/assets/presign` — 申请上传位

返回预签名 PUT URL；浏览器直接上传到对象存储，字节不经过 API。

**认证** 需要登录 · 权限 `knowledge:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [AssetPresign](#schema-AssetPresign)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `filename` | string | 是 | — | 长度：1–255 |
| `size_bytes` | integer | 是 | — | 取值：−∞–52428800.0 |
| `mime` | string | 否 | `""` | 长度：0–120 |

**响应**

| 状态 | 内容 |
|---|---|
| 201 | [AssetPresignOut](#schema-AssetPresignOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-209"></a>
#### 209. `POST /api/v1/workspaces/{workspace_id}/knowledge/assets/{asset_id}/commit` — 提交上传

核对对象存在与大小、服务端计算 sha256、排解析任务。同一个文件第二次提交返回既有资产（duplicate=true），不会重复解析。

**认证** 需要登录 · 权限 `knowledge:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `asset_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [AssetCommitOut](#schema-AssetCommitOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-210"></a>
#### 210. `GET /api/v1/workspaces/{workspace_id}/knowledge/assets` — 文件列表

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `limit` | query | integer | 否 | `50` | 取值：1–200 |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [xing__schemas__knowledge__AssetOut](#schema-xing__schemas__knowledge__AssetOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-211"></a>
#### 211. `DELETE /api/v1/workspaces/{workspace_id}/knowledge/assets/{asset_id}` — 删除文件

连带删除它解析出的条目与切片；对象存储里的字节一并清掉。

**认证** 需要登录 · 权限 `knowledge:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `asset_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 204 | 无响应体 |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-212"></a>
#### 212. `POST /api/v1/workspaces/{workspace_id}/knowledge/url` — 从网页导入

抓取正文存为资产，与上传文件走同一条解析链路。

**认证** 需要登录 · 权限 `knowledge:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [UrlImport](#schema-UrlImport)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `url` | string | 是 | — | 长度：8–2048 |

**响应**

| 状态 | 内容 |
|---|---|
| 201 | [xing__schemas__knowledge__AssetOut](#schema-xing__schemas__knowledge__AssetOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-213"></a>
#### 213. `GET /api/v1/workspaces/{workspace_id}/knowledge/search` — 检索知识库

向量与全文两路各取 40 条候选，用 RRF 融合后返回。每条结果带 hit_path：VEC 表示只有语义命中，FTS 表示只有关键词命中，BOTH 表示两路都命中。

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `q` | query | string | 是 | — | 查询文本；查询文本；长度：1–500 |
| `k` | query | integer | 否 | `8` | 返回条数；返回条数；取值：1–50 |
| `kinds` | query | string[] \| null | 否 | — | 只在这些条目类型里找；不传表示不限；只在这些条目类型里找；不传表示不限 |
| `min_score` | query | number \| null | 否 | — | RRF 分数下限。两路都命中约 0.033，单路第一约 0.016；RRF 分数下限。两路都命中约 0.033，单路第一约 0.016 |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [SearchHit](#schema-SearchHit)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-214"></a>
#### 214. `GET /api/v1/workspaces/{workspace_id}/knowledge/templates` — 结构模板列表

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `kind` | query | string \| null | 否 | — | — |
| `status` | query | string \| null | 否 | — | — |
| `limit` | query | integer | 否 | `50` | 取值：1–200 |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [KnowledgeTemplateOut](#schema-KnowledgeTemplateOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-215"></a>
#### 215. `POST /api/v1/workspaces/{workspace_id}/knowledge/templates` — 新建结构模板

**认证** 需要登录 · 权限 `knowledge:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [KnowledgeTemplateCreate](#schema-KnowledgeTemplateCreate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `name` | string | 是 | — | 长度：1–120 |
| `template_kind` | string | 否 | `"OPENING"` | 枚举：`OPENING` / `ARGUMENT` / `LIST` / `STORY` / `CONTRAST` / `RETRO` |
| `skeleton` | string | 是 | — | 长度：1–8000 |
| `variables` | any[] | 否 | — | — |
| `example_content_id` | string \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 201 | [KnowledgeTemplateOut](#schema-KnowledgeTemplateOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-216"></a>
#### 216. `PATCH /api/v1/workspaces/{workspace_id}/knowledge/templates/{template_id}` — 更新结构模板

**认证** 需要登录 · 权限 `knowledge:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `template_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [KnowledgeTemplateUpdate](#schema-KnowledgeTemplateUpdate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `name` | string \| null | 否 | — | — |
| `template_kind` | string \| null | 否 | — | — |
| `skeleton` | string \| null | 否 | — | — |
| `variables` | any[] \| null | 否 | — | — |
| `example_content_id` | string \| null | 否 | — | — |
| `status` | string \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [KnowledgeTemplateOut](#schema-KnowledgeTemplateOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-217"></a>
#### 217. `DELETE /api/v1/workspaces/{workspace_id}/knowledge/templates/{template_id}` — 删除结构模板

**认证** 需要登录 · 权限 `knowledge:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `template_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 204 | 无响应体 |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-218"></a>
#### 218. `POST /api/v1/workspaces/{workspace_id}/knowledge/templates/{template_id}/use` — 记一次模板使用

**认证** 需要登录 · 权限 `knowledge:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `template_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [KnowledgeTemplateOut](#schema-KnowledgeTemplateOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-219"></a>
#### 219. `GET /api/v1/workspaces/{workspace_id}/knowledge/items` — 知识条目列表

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `kind` | query | string \| null | 否 | — | — |
| `library` | query | string \| null | 否 | — | — |
| `pillar_id` | query | string \| null | 否 | — | — |
| `confirmed` | query | boolean \| null | 否 | — | — |
| `asset_id` | query | string \| null | 否 | — | — |
| `limit` | query | integer | 否 | `50` | 取值：1–200 |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [ItemBrief](#schema-ItemBrief)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-220"></a>
#### 220. `GET /api/v1/workspaces/{workspace_id}/knowledge/items/{item_id}` — 知识条目详情

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `item_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [ItemOut](#schema-ItemOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-221"></a>
#### 221. `GET /api/v1/workspaces/{workspace_id}/knowledge/items/{item_id}/topics` — 这条知识被哪些选题引用

反查连接层：给定原子，回答「它支撑谁、被谁否掉」。

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `item_id` | path | string | 是 | — | 格式：uuid |
| `limit` | query | integer | 否 | `50` | 取值：1–200 |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [ItemTopicRef](#schema-ItemTopicRef)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-222"></a>
#### 222. `PATCH /api/v1/workspaces/{workspace_id}/knowledge/items/{item_id}` — 校订知识条目

确认、改类型、改可见性。确认只能由人发起，且不可撤回。

**认证** 需要登录 · 权限 `knowledge:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `item_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [ItemUpdate](#schema-ItemUpdate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `kind` | string \| null | 否 | — | — |
| `title` | string \| null | 否 | — | — |
| `body` | string \| null | 否 | — | — |
| `visibility` | string \| null | 否 | — | — |
| `library` | string \| null | 否 | — | — |
| `pillar_id` | string \| null | 否 | — | — |
| `granularity` | string \| null | 否 | — | — |
| `source_grade` | string \| null | 否 | — | — |
| `rights` | string \| null | 否 | — | — |
| `confirmed` | boolean \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [ItemOut](#schema-ItemOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-223"></a>
#### 223. `GET /api/v1/workspaces/{workspace_id}/memories` — 记忆列表

**认证** 需要登录 · 权限 `memory:read`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `scope` | query | string \| null | 否 | — | — |
| `kind` | query | string \| null | 否 | — | — |
| `status` | query | string \| null | 否 | — | — |
| `limit` | query | integer | 否 | `100` | 取值：1–200 |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [MemoryOut](#schema-MemoryOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-224"></a>
#### 224. `POST /api/v1/workspaces/{workspace_id}/memories` — 记住一条事实

**认证** 需要登录 · 权限 `memory:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [MemoryCreate](#schema-MemoryCreate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `scope` | string | 否 | `"USER"` | 枚举：`USER` / `WORKSPACE` |
| `kind` | string | 否 | `"FACT"` | 枚举：`FACT` / `PREFERENCE` / `DECISION` / `GOAL` / `ENTITY` / `RELATION` |
| `title` | string | 是 | — | 长度：1–200 |
| `content` | string | 是 | — | 长度：1–8000 |
| `entities` | any[] | 否 | — | — |
| `importance` | integer | 否 | `3` | 取值：1.0–5.0 |
| `confidence` | number | 否 | `0.8` | 取值：0.0–1.0 |
| `source_event_ids` | string[] | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 201 | [MemoryOut](#schema-MemoryOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-225"></a>
#### 225. `GET /api/v1/workspaces/{workspace_id}/memories/graph` — 记忆图谱（节点/边）

**认证** 需要登录 · 权限 `memory:read`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | object |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-226"></a>
#### 226. `POST /api/v1/workspaces/{workspace_id}/memories/search` — 记忆混合检索

**认证** 需要登录 · 权限 `memory:read`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [MemorySearchIn](#schema-MemorySearchIn)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `query` | string | 是 | — | 长度：1–500 |
| `kinds` | string[] | 否 | — | — |
| `scope` | string \| null | 否 | — | — |
| `limit` | integer | 否 | `8` | 取值：1.0–30.0 |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [MemoryHit](#schema-MemoryHit)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-227"></a>
#### 227. `PATCH /api/v1/workspaces/{workspace_id}/memories/{memory_id}` — 修改记忆（产生新版本）

**认证** 需要登录 · 权限 `memory:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `memory_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [MemoryUpdate](#schema-MemoryUpdate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `title` | string \| null | 否 | — | — |
| `content` | string \| null | 否 | — | — |
| `importance` | integer \| null | 否 | — | — |
| `confidence` | number \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [MemoryOut](#schema-MemoryOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-228"></a>
#### 228. `DELETE /api/v1/workspaces/{workspace_id}/memories/{memory_id}` — 删除记忆（软删除）

**认证** 需要登录 · 权限 `memory:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `memory_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 204 | 无响应体 |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-229"></a>
#### 229. `POST /api/v1/workspaces/{workspace_id}/memories/{memory_id}/feedback` — 记忆反馈

**认证** 需要登录 · 权限 `memory:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `memory_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [MemoryFeedbackIn](#schema-MemoryFeedbackIn)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `useful` | boolean | 是 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [MemoryOut](#schema-MemoryOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

---

<a id="domain-signal"></a>
### 2.13 情报采集（22 个操作）

线索接口输出判定与简报；RSS 接口管理采集源、条目与运行记录；摘要接口生成日报/周报。

**本域错误码**

| HTTP | code | 说明 |
|---|---|---|
| 404 | `ASSET_NOT_FOUND` | 资产不存在 |
| 404 | `ASSET_VERSION_NOT_FOUND` | 资产还没有正文版本 |
| 404 | `COLLECTION_NOT_FOUND` | 集合不存在或已归档 / 集合不存在 |
| 404 | `CONTENT_NOT_FOUND` | 内容不存在 |
| 404 | `EVENT_NOT_FOUND` | 事件不存在 |
| 404 | `PARENT_ASSET_NOT_FOUND` | 父资产不存在 |
| 404 | `RESOURCE_NOT_FOUND` | 资源不存在或无权访问 |
| 404 | `RSS_ITEM_NOT_FOUND` | 这条内容不存在或不属于 RSS 采集 |
| 404 | `RSS_SOURCE_NOT_FOUND` | RSS 源不存在 |
| 404 | `TASK_NOT_FOUND` | 任务不存在 |
| 404 | `VERDICT_NOT_FOUND` | 线索判定不存在 |
| 404 | `VOICE_FEEDBACK_NOT_FOUND` | 反馈事件不存在 |
| 409 | `ASSET_ARCHIVED` | 已归档的资产不能修改 |
| 409 | `ASSET_EMPTY` | 资产还没有正文版本，不能标记 READY / 母资产还没有正文版本，不能生成变体 |
| 409 | `ASSET_NOT_ARCHIVED` | 资产未归档 |
| 409 | `NOT_A_BRIEF` | 这不是一份可编辑的 Brief 资产 |
| 409 | `RSSHUB_NOT_CONFIGURED` | 尚未配置 RSSHub 实例。请设置 XING_RSSHUB_BASE 后重试。 |
| 409 | `RSS_SOURCE_COOLDOWN` | 刚抓取过，请稍后再试 |
| 409 | `RSS_SOURCE_EXISTS` | 这个 RSS 地址已经添加过了 |
| 409 | `TASK_NOT_CANCELLABLE` | 任务已结束，无法取消 |
| 409 | `TASK_NOT_RETRYABLE` | 只有失败或已取消的任务可以重试；成功任务请新建任务 |
| 422 | `ACL_DUPLICATE_GRANT` | 同一主体和权限不能重复授权 |
| 422 | `ACL_GRANTS_REQUIRED` | 共享资源至少需要一条授权 / 共享集合至少需要一条授权 |
| 422 | `ACL_SUBJECT_INVALID` | USER 授权必须且只能提供 user_id / ROLE 授权必须且只能提供 role |
| 422 | `ACL_SUBJECT_NOT_MEMBER` | 只能授权给工作区成员 |
| 422 | `BAD_FEEDBACK_ACTION` | action 只能是 CONSUME 或 REJECT |
| 422 | `EMPTY_TEXT` | 文本为空，无法建立索引 |
| 422 | `VOICE_NO_SAMPLES` | 还没有可用来学习风格的正文（导入或定稿后会自动学习） |

**端点索引**

| # | 方法 | 路径 | 说明 | 认证 | 权限 |
|---|---|---|---|---|---|
| 230 | GET | [`/api/v1/workspaces/{workspace_id}/leads`](#op-230) | 线索列表 | 登录 | 成员 |
| 231 | GET | [`/api/v1/workspaces/{workspace_id}/leads/brief`](#op-231) | 当前判据 | 登录 | 成员 |
| 232 | PATCH | [`/api/v1/workspaces/{workspace_id}/leads/verdicts/{verdict_id}/status`](#op-232) | 更新线索状态 | 登录 | `topic:write` |
| 233 | POST | [`/api/v1/workspaces/{workspace_id}/leads/judge`](#op-233) | 重新判定 | 登录 | `topic:write` |
| 234 | GET | [`/api/v1/workspaces/{workspace_id}/rss/sources`](#op-234) | RSS 源列表 | 登录 | 成员 |
| 235 | POST | [`/api/v1/workspaces/{workspace_id}/rss/sources`](#op-235) | 添加 RSS 源 | 登录 | `event:write` |
| 236 | GET | [`/api/v1/workspaces/{workspace_id}/rss/sources/{source_id}`](#op-236) | RSS 源详情 | 登录 | 成员 |
| 237 | PATCH | [`/api/v1/workspaces/{workspace_id}/rss/sources/{source_id}`](#op-237) | 更新 RSS 源 | 登录 | `event:write` |
| 238 | DELETE | [`/api/v1/workspaces/{workspace_id}/rss/sources/{source_id}`](#op-238) | 删除 RSS 源 | 登录 | `event:write` |
| 239 | POST | [`/api/v1/workspaces/{workspace_id}/rss/sources/{source_id}/collect`](#op-239) | 立即采集一个源（入队） | 登录 | `event:write` |
| 240 | POST | [`/api/v1/workspaces/{workspace_id}/rss/collect-due`](#op-240) | 把到期的源排入采集队列（外部 cron 也可调用） | 登录 | `event:write` |
| 241 | GET | [`/api/v1/workspaces/{workspace_id}/rss/items`](#op-241) | 已采集的内容 | 登录 | 成员 |
| 242 | POST | [`/api/v1/workspaces/{workspace_id}/rss/items/{item_id}/import`](#op-242) | 把采集内容导入资产库 | 登录 | `event:write` |
| 243 | GET | [`/api/v1/workspaces/{workspace_id}/rss/runs`](#op-243) | 采集运行记录 | 登录 | 成员 |
| 244 | GET | [`/api/v1/workspaces/{workspace_id}/rss/sources/{source_id}/runs`](#op-244) | 单个源的采集运行记录 | 登录 | 成员 |
| 245 | GET | [`/api/v1/workspaces/{workspace_id}/rss/stats`](#op-245) | 新闻源监控摘要 | 登录 | 成员 |
| 246 | GET | [`/api/v1/workspaces/{workspace_id}/rss/hot-sources`](#op-246) | 知乎 / 微博热榜源健康检查 | 公开 | — |
| 247 | POST | [`/api/v1/workspaces/{workspace_id}/rss/hot-sources/provision`](#op-247) | 一键创建知乎 / 微博热榜源 | 登录 | `event:write` |
| 248 | GET | [`/api/v1/workspaces/{workspace_id}/digests`](#op-248) | 摘要列表 | 登录 | `digest:read` |
| 249 | POST | [`/api/v1/workspaces/{workspace_id}/digests/weekly`](#op-249) | 生成周复盘 | 登录 | `digest:read` |
| 250 | GET | [`/api/v1/workspaces/{workspace_id}/digests/{day}`](#op-250) | 单日摘要 | 登录 | `digest:read` |
| 251 | POST | [`/api/v1/workspaces/{workspace_id}/digests/rebuild`](#op-251) | 重建摘要 | 登录 | `digest:read` |

<a id="op-230"></a>
#### 230. `GET /api/v1/workspaces/{workspace_id}/leads` — 线索列表

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `kind` | query | string | 否 | `"hot"` | 枚举：`hot` / `match` |
| `limit` | query | integer | 否 | `20` | 取值：1–60 |
| `hours` | query | integer | 否 | `48` | 取值：6–168 |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [LeadOut](#schema-LeadOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-231"></a>
#### 231. `GET /api/v1/workspaces/{workspace_id}/leads/brief` — 当前判据

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [BriefOut](#schema-BriefOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-232"></a>
#### 232. `PATCH /api/v1/workspaces/{workspace_id}/leads/verdicts/{verdict_id}/status` — 更新线索状态

**认证** 需要登录 · 权限 `topic:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `verdict_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [LeadVerdictStatusUpdate](#schema-LeadVerdictStatusUpdate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `status` | string | 是 | — | 枚举：`NEW` / `SAVED` / `RESEARCHING` / `TOPIC` / `IGNORED` |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [LeadVerdictOut](#schema-LeadVerdictOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-233"></a>
#### 233. `POST /api/v1/workspaces/{workspace_id}/leads/judge` — 重新判定

**认证** 需要登录 · 权限 `topic:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `kind` | query | string | 否 | `"hot"` | 枚举：`hot` / `match` |
| `limit` | query | integer | 否 | `20` | 取值：1–60 |
| `hours` | query | integer | 否 | `48` | 取值：6–168 |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [JudgeResult](#schema-JudgeResult) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-234"></a>
#### 234. `GET /api/v1/workspaces/{workspace_id}/rss/sources` — RSS 源列表

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `status` | query | string \| null | 否 | — | — |
| `q` | query | string \| null | 否 | — | — |
| `limit` | query | integer | 否 | `500` | 取值：1–1000 |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [RssSourceOut](#schema-RssSourceOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-235"></a>
#### 235. `POST /api/v1/workspaces/{workspace_id}/rss/sources` — 添加 RSS 源

**认证** 需要登录 · 权限 `event:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [RssSourceCreate](#schema-RssSourceCreate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `name` | string | 是 | — | 长度：1–120 |
| `url` | string | 是 | — | 长度：1–2000 |
| `site_url` | string \| null | 否 | — | — |
| `category` | string \| null | 否 | — | — |
| `source_platform` | string | 否 | `"RSS"` | 长度：1–30 |
| `feed_kind` | string | 否 | `"ARTICLE"` | 枚举：`ARTICLE` / `HOT_LIST` |
| `status` | string | 否 | `"ACTIVE"` | 枚举：`ACTIVE` / `PAUSED` |
| `fetch_interval_minutes` | integer | 否 | `60` | 取值：10.0–1440.0 |
| `include_keywords` | string[] | 否 | — | — |
| `exclude_keywords` | string[] | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 201 | [RssSourceOut](#schema-RssSourceOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-236"></a>
#### 236. `GET /api/v1/workspaces/{workspace_id}/rss/sources/{source_id}` — RSS 源详情

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `source_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [RssSourceOut](#schema-RssSourceOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-237"></a>
#### 237. `PATCH /api/v1/workspaces/{workspace_id}/rss/sources/{source_id}` — 更新 RSS 源

**认证** 需要登录 · 权限 `event:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `source_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [RssSourceUpdate](#schema-RssSourceUpdate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `name` | string \| null | 否 | — | — |
| `url` | string \| null | 否 | — | — |
| `site_url` | string \| null | 否 | — | — |
| `category` | string \| null | 否 | — | — |
| `source_platform` | string \| null | 否 | — | — |
| `feed_kind` | string \| null | 否 | — | — |
| `status` | string \| null | 否 | — | — |
| `fetch_interval_minutes` | integer \| null | 否 | — | — |
| `include_keywords` | string[] \| null | 否 | — | — |
| `exclude_keywords` | string[] \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [RssSourceOut](#schema-RssSourceOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-238"></a>
#### 238. `DELETE /api/v1/workspaces/{workspace_id}/rss/sources/{source_id}` — 删除 RSS 源

**认证** 需要登录 · 权限 `event:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `source_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 204 | 无响应体 |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-239"></a>
#### 239. `POST /api/v1/workspaces/{workspace_id}/rss/sources/{source_id}/collect` — 立即采集一个源（入队）

**认证** 需要登录 · 权限 `event:write` · **异步** 202 + `TaskRef`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `source_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 202 | [TaskOut](#schema-TaskOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-240"></a>
#### 240. `POST /api/v1/workspaces/{workspace_id}/rss/collect-due` — 把到期的源排入采集队列（外部 cron 也可调用）

**认证** 需要登录 · 权限 `event:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [RssCollectDueOut](#schema-RssCollectDueOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-241"></a>
#### 241. `GET /api/v1/workspaces/{workspace_id}/rss/items` — 已采集的内容

看采集到了什么。

「订阅」若只能看到源列表和抓取成败，用户就没法判断这个源值不值得留。
这个接口是订阅功能的阅读侧：按源筛选、按时间倒序、可只看未导入的。

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `source_id` | query | string \| null | 否 | — | — |
| `q` | query | string \| null | 否 | — | — |
| `only_unimported` | query | boolean | 否 | `false` | — |
| `limit` | query | integer | 否 | `50` | 取值：1–200 |
| `offset` | query | integer | 否 | `0` | 取值：0–+∞ |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [RssItemPage](#schema-RssItemPage) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-242"></a>
#### 242. `POST /api/v1/workspaces/{workspace_id}/rss/items/{item_id}/import` — 把采集内容导入资产库

**认证** 需要登录 · 权限 `event:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `item_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [AssetImportOut](#schema-AssetImportOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-243"></a>
#### 243. `GET /api/v1/workspaces/{workspace_id}/rss/runs` — 采集运行记录

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `source_id` | query | string \| null | 否 | — | — |
| `status` | query | string \| null | 否 | — | — |
| `limit` | query | integer | 否 | `50` | 取值：1–100 |
| `cursor` | query | string \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [Page_RssRunOut_](#schema-Page_RssRunOut_) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-244"></a>
#### 244. `GET /api/v1/workspaces/{workspace_id}/rss/sources/{source_id}/runs` — 单个源的采集运行记录

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `source_id` | path | string | 是 | — | 格式：uuid |
| `limit` | query | integer | 否 | `50` | 取值：1–100 |
| `cursor` | query | string \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [Page_RssRunOut_](#schema-Page_RssRunOut_) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-245"></a>
#### 245. `GET /api/v1/workspaces/{workspace_id}/rss/stats` — 新闻源监控摘要

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [RssStatsOut](#schema-RssStatsOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-246"></a>
#### 246. `GET /api/v1/workspaces/{workspace_id}/rss/hot-sources` — 知乎 / 微博热榜源健康检查

**认证** 公开

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [HotSourceHealthOut](#schema-HotSourceHealthOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-247"></a>
#### 247. `POST /api/v1/workspaces/{workspace_id}/rss/hot-sources/provision` — 一键创建知乎 / 微博热榜源

**认证** 需要登录 · 权限 `event:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 201 | [HotSourceProvisionOut](#schema-HotSourceProvisionOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-248"></a>
#### 248. `GET /api/v1/workspaces/{workspace_id}/digests` — 摘要列表

**认证** 需要登录 · 权限 `digest:read`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `limit` | query | integer | 否 | `30` | 取值：1–100 |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [DigestOut](#schema-DigestOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-249"></a>
#### 249. `POST /api/v1/workspaces/{workspace_id}/digests/weekly` — 生成周复盘

四段：本周表现 / 未闭环 / 可复用段落候选 / 一条建议。候选原子只进 INBOX，origin=RETRO，等人确认。

**认证** 需要登录 · 权限 `digest:read`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [DigestRebuildIn](#schema-DigestRebuildIn)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `day` | string(date) \| null | 否 | — | — |
| `timezone` | string | 否 | `"Asia/Shanghai"` | 长度：0–64 |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [DigestOut](#schema-DigestOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-250"></a>
#### 250. `GET /api/v1/workspaces/{workspace_id}/digests/{day}` — 单日摘要

**认证** 需要登录 · 权限 `digest:read`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `day` | path | string(date) | 是 | — | 格式：date |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [DigestOut](#schema-DigestOut) | null |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-251"></a>
#### 251. `POST /api/v1/workspaces/{workspace_id}/digests/rebuild` — 重建摘要

**认证** 需要登录 · 权限 `digest:read`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [DigestRebuildIn](#schema-DigestRebuildIn)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `day` | string(date) \| null | 否 | — | — |
| `timezone` | string | 否 | `"Asia/Shanghai"` | 长度：0–64 |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [DigestOut](#schema-DigestOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

---

<a id="domain-agent"></a>
### 2.14 智能体与能力（14 个操作）

智能体对话支持同步执行与 SSE 流式进度；run notes 保存工作记忆并接受人工插话；技能与工具接口暴露只读注册表和运行审计。

**本域错误码**

| HTTP | code | 说明 |
|---|---|---|
| 404 | `AGENT_RUN_NOT_FOUND` | 执行记录不存在 |
| 404 | `CONTENT_NOT_FOUND` | 内容不存在 |
| 404 | `CONVERSATION_NOT_FOUND` | Agent 对话不存在 |
| 404 | `ITEM_NOT_FOUND` | 没有这条知识 |
| 404 | `LINK_NOT_FOUND` | 这条知识没有挂在这个选题上 |
| 404 | `SKILL_NOT_FOUND` | Skill 不存在或不可用 |
| 404 | `SKILL_RUN_NOT_FOUND` | Skill 执行记录不存在 |
| 404 | `TASK_NOT_FOUND` | 任务不存在 |
| 404 | `TOPIC_NOT_FOUND` | 没有这个选题 |
| 404 | `VOICE_FEEDBACK_NOT_FOUND` | 反馈事件不存在 |
| 409 | `TASK_NOT_CANCELLABLE` | 任务已结束，无法取消 |
| 409 | `TASK_NOT_RETRYABLE` | 只有失败或已取消的任务可以重试；成功任务请新建任务 |
| 422 | `BAD_FEEDBACK_ACTION` | action 只能是 CONSUME 或 REJECT |
| 422 | `EMPTY_NOTE` | 笔记内容不能为空 |
| 422 | `INVALID_PERIOD` | 开始日期不能晚于结束日期 |
| 422 | `VOICE_NO_SAMPLES` | 还没有可用来学习风格的正文（导入或定稿后会自动学习） |

**端点索引**

| # | 方法 | 路径 | 说明 | 认证 | 权限 |
|---|---|---|---|---|---|
| 252 | GET | [`/api/v1/workspaces/{workspace_id}/agent/conversations`](#op-252) | Agent 对话列表 | 登录 | `agent:use` |
| 253 | GET | [`/api/v1/workspaces/{workspace_id}/agent/conversations/{conversation_id}`](#op-253) | Agent 对话详情 | 登录 | `agent:use` |
| 254 | POST | [`/api/v1/workspaces/{workspace_id}/agent/conversations`](#op-254) | 创建 Agent 对话 | 登录 | `agent:use` |
| 255 | POST | [`/api/v1/workspaces/{workspace_id}/agent/conversations/{conversation_id}/messages`](#op-255) | 发送消息并执行 Agent 循环 | 登录 | `agent:use` |
| 256 | POST | [`/api/v1/workspaces/{workspace_id}/agent/conversations/{conversation_id}/messages/stream`](#op-256) | 发送消息并以 SSE 返回执行进度 | 登录 | `agent:use` |
| 257 | GET | [`/api/v1/workspaces/{workspace_id}/agent/runs/{run_id}/notes`](#op-257) | 查看 run 工作记忆 | 登录 | `agent:use` |
| 258 | POST | [`/api/v1/workspaces/{workspace_id}/agent/runs/{run_id}/notes`](#op-258) | 写一条 run 工作记忆 | 登录 | `agent:use` |
| 259 | POST | [`/api/v1/workspaces/{workspace_id}/agent/runs/{run_id}/interrupt`](#op-259) | 中途插一句话 | 登录 | `agent:use` |
| 260 | GET | [`/api/v1/workspaces/{workspace_id}/agent/runs/{run_id}`](#op-260) | 查看执行详情 | 登录 | `agent:use` |
| 261 | GET | [`/api/v1/workspaces/{workspace_id}/skills`](#op-261) | 可用 Skill 列表 | 登录 | 成员 |
| 262 | GET | [`/api/v1/workspaces/{workspace_id}/skills/{key}`](#op-262) | Skill 详情 | 登录 | 成员 |
| 263 | POST | [`/api/v1/workspaces/{workspace_id}/skills/{key}/runs`](#op-263) | 执行 Skill | 登录 | `content:write` |
| 264 | GET | [`/api/v1/workspaces/{workspace_id}/tools`](#op-264) | 可用 Tool 列表 | 登录 | 成员 |
| 265 | GET | [`/api/v1/workspaces/{workspace_id}/skill-runs/{skill_run_id}`](#op-265) | Skill 执行详情 | 登录 | 成员 |

<a id="op-252"></a>
#### 252. `GET /api/v1/workspaces/{workspace_id}/agent/conversations` — Agent 对话列表

**认证** 需要登录 · 权限 `agent:use`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `limit` | query | integer | 否 | `50` | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [ConversationOut](#schema-ConversationOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-253"></a>
#### 253. `GET /api/v1/workspaces/{workspace_id}/agent/conversations/{conversation_id}` — Agent 对话详情

**认证** 需要登录 · 权限 `agent:use`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `conversation_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [ConversationDetail](#schema-ConversationDetail) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-254"></a>
#### 254. `POST /api/v1/workspaces/{workspace_id}/agent/conversations` — 创建 Agent 对话

**认证** 需要登录 · 权限 `agent:use`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [AgentConversationCreate](#schema-AgentConversationCreate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `title` | string \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 201 | [ConversationOut](#schema-ConversationOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-255"></a>
#### 255. `POST /api/v1/workspaces/{workspace_id}/agent/conversations/{conversation_id}/messages` — 发送消息并执行 Agent 循环

**认证** 需要登录 · 权限 `agent:use`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `conversation_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [AgentMessageCreate](#schema-AgentMessageCreate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `content` | string | 是 | — | 长度：1–8000 |
| `mode` | string | 否 | `"read"` | 枚举：`read` / `act` |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [AgentSendOut](#schema-AgentSendOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-256"></a>
#### 256. `POST /api/v1/workspaces/{workspace_id}/agent/conversations/{conversation_id}/messages/stream` — 发送消息并以 SSE 返回执行进度

**认证** 需要登录 · 权限 `agent:use` · **流式** SSE

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `conversation_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [AgentMessageCreate](#schema-AgentMessageCreate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `content` | string | 是 | — | 长度：1–8000 |
| `mode` | string | 否 | `"read"` | 枚举：`read` / `act` |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | `text/event-stream`，`data: {json}` 帧 |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-257"></a>
#### 257. `GET /api/v1/workspaces/{workspace_id}/agent/runs/{run_id}/notes` — 查看 run 工作记忆

按 pinned、时间倒序返回。GAP / REJECTED / INSTRUCTION 是回喂模型的底稿。

**认证** 需要登录 · 权限 `agent:use`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `run_id` | path | string | 是 | — | 格式：uuid |
| `limit` | query | integer | 否 | `50` | 取值：1–200 |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [AgentRunNoteOut](#schema-AgentRunNoteOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-258"></a>
#### 258. `POST /api/v1/workspaces/{workspace_id}/agent/runs/{run_id}/notes` — 写一条 run 工作记忆

人可写 INSTRUCTION / REJECTED；工具自动写 GAP / DECISION。

**认证** 需要登录 · 权限 `agent:use`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `run_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [AgentRunNoteCreate](#schema-AgentRunNoteCreate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `kind` | string | 是 | — | 枚举：`FACT` / `DECISION` / `REJECTED` / `GAP` / `INSTRUCTION` |
| `content` | string | 是 | — | 长度：1–4000 |
| `ref_id` | string \| null | 否 | — | — |
| `pinned` | boolean | 否 | `false` | — |

**响应**

| 状态 | 内容 |
|---|---|
| 201 | [AgentRunNoteOut](#schema-AgentRunNoteOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-259"></a>
#### 259. `POST /api/v1/workspaces/{workspace_id}/agent/runs/{run_id}/interrupt` — 中途插一句话

落成 pinned INSTRUCTION；运行中的下一次决策会读到它。

**认证** 需要登录 · 权限 `agent:use`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `run_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [AgentInterruptCreate](#schema-AgentInterruptCreate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `instruction` | string | 是 | — | 长度：1–4000 |

**响应**

| 状态 | 内容 |
|---|---|
| 201 | [AgentRunNoteOut](#schema-AgentRunNoteOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-260"></a>
#### 260. `GET /api/v1/workspaces/{workspace_id}/agent/runs/{run_id}` — 查看执行详情

**认证** 需要登录 · 权限 `agent:use`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `run_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [AgentRunOut](#schema-AgentRunOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-261"></a>
#### 261. `GET /api/v1/workspaces/{workspace_id}/skills` — 可用 Skill 列表

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [SkillOut](#schema-SkillOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-262"></a>
#### 262. `GET /api/v1/workspaces/{workspace_id}/skills/{key}` — Skill 详情

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `key` | path | string | 是 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [SkillOut](#schema-SkillOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-263"></a>
#### 263. `POST /api/v1/workspaces/{workspace_id}/skills/{key}/runs` — 执行 Skill

**认证** 需要登录 · 权限 `content:write` · **异步** 202 + `TaskRef`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `key` | path | string | 是 | — | — |

**请求体** · `application/json` · [SkillRunCreate](#schema-SkillRunCreate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `input` | object | 否 | — | — |
| `version` | integer \| null | 否 | — | — |
| `goal` | string \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 202 | [TaskRef](#schema-TaskRef) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-264"></a>
#### 264. `GET /api/v1/workspaces/{workspace_id}/tools` — 可用 Tool 列表

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [ToolOut](#schema-ToolOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-265"></a>
#### 265. `GET /api/v1/workspaces/{workspace_id}/skill-runs/{skill_run_id}` — Skill 执行详情

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `skill_run_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [SkillRunOut](#schema-SkillRunOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

---

<a id="domain-ops"></a>
### 2.15 任务与看板（12 个操作）

异步任务统一走队列与重试；分析与活动接口提供质量、成本和时间线视图。

**本域错误码**

| HTTP | code | 说明 |
|---|---|---|
| 404 | `TASK_NOT_FOUND` | 任务不存在 |
| 409 | `TASK_NOT_CANCELLABLE` | 任务已结束，无法取消 |
| 409 | `TASK_NOT_RETRYABLE` | 只有失败或已取消的任务可以重试；成功任务请新建任务 |
| 422 | `INVALID_PERIOD` | 开始日期不能晚于结束日期 |

**端点索引**

| # | 方法 | 路径 | 说明 | 认证 | 权限 |
|---|---|---|---|---|---|
| 266 | POST | [`/api/v1/workspaces/{workspace_id}/tasks`](#op-266) | 创建任务 | 登录 | `content:write` |
| 267 | GET | [`/api/v1/workspaces/{workspace_id}/tasks`](#op-267) | 任务列表 | 登录 | 成员 |
| 268 | GET | [`/api/v1/workspaces/{workspace_id}/tasks/{task_id}`](#op-268) | 任务详情（轮询用） | 登录 | 成员 |
| 269 | GET | [`/api/v1/workspaces/{workspace_id}/tasks/{task_id}/trail`](#op-269) | 取证轨迹（检索/思考/立场） | 登录 | 成员 |
| 270 | POST | [`/api/v1/workspaces/{workspace_id}/tasks/{task_id}/cancel`](#op-270) | 取消任务 | 登录 | `content:write` |
| 271 | POST | [`/api/v1/workspaces/{workspace_id}/tasks/{task_id}/retry`](#op-271) | 原地重试任务 | 登录 | `content:write` |
| 272 | GET | [`/api/v1/workspaces/{workspace_id}/tasks/{task_id}/retries`](#op-272) | 任务重试历史 | 登录 | 成员 |
| 273 | GET | [`/api/v1/workspaces/{workspace_id}/queue/status`](#op-273) | 队列状态（谁在消费、堆了多少） | 登录 | 成员 |
| 274 | GET | [`/api/v1/workspaces/{workspace_id}/analytics/quality`](#op-274) | 质量看板 | 登录 | `analytics:read` |
| 275 | GET | [`/api/v1/workspaces/{workspace_id}/analytics/cost`](#op-275) | 成本看板 | 登录 | `analytics:cost` |
| 276 | GET | [`/api/v1/workspaces/{workspace_id}/activity`](#op-276) | 活动时间线 | 登录 | `activity:read` |
| 277 | GET | [`/api/v1/workspaces/{workspace_id}/activity/today`](#op-277) | 今日活动聚合 | 登录 | `activity:read` |

<a id="op-266"></a>
#### 266. `POST /api/v1/workspaces/{workspace_id}/tasks` — 创建任务

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [TaskCreate](#schema-TaskCreate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `task_type` | string | 是 | — | 长度：1–50 |
| `priority` | integer | 否 | `0` | 取值：-100.0–100.0 |
| `input` | object | 否 | — | — |
| `depends_on` | string[] | 否 | — | — |
| `assigned_agent` | string \| null | 否 | — | — |
| `dedup_key` | string \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 201 | [TaskOut](#schema-TaskOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-267"></a>
#### 267. `GET /api/v1/workspaces/{workspace_id}/tasks` — 任务列表

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `status` | query | string \| null | 否 | — | — |
| `task_type` | query | string \| null | 否 | — | — |
| `limit` | query | integer | 否 | `20` | 取值：1–100 |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [TaskOut](#schema-TaskOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-268"></a>
#### 268. `GET /api/v1/workspaces/{workspace_id}/tasks/{task_id}` — 任务详情（轮询用）

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `task_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [TaskOut](#schema-TaskOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-269"></a>
#### 269. `GET /api/v1/workspaces/{workspace_id}/tasks/{task_id}/trail` — 取证轨迹（检索/思考/立场）

一个任务到底怎么做的：检索参数、回来的材料、模型每一步的输入输出。

单独一条端点而不是塞进 ``/tasks/{id}``：任务详情是 4 秒轮询的高频路径，
轨迹是排查时按需拉取的大载荷（含完整 prompt），两者不该共用一个响应。

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `task_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [TaskTrace](#schema-TaskTrace) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-270"></a>
#### 270. `POST /api/v1/workspaces/{workspace_id}/tasks/{task_id}/cancel` — 取消任务

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `task_id` | path | string | 是 | — | 格式：uuid |
| `reason` | query | string \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [TaskOut](#schema-TaskOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-271"></a>
#### 271. `POST /api/v1/workspaces/{workspace_id}/tasks/{task_id}/retry` — 原地重试任务

**认证** 需要登录 · 权限 `content:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `task_id` | path | string | 是 | — | 格式：uuid |
| `reason` | query | string \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [TaskOut](#schema-TaskOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-272"></a>
#### 272. `GET /api/v1/workspaces/{workspace_id}/tasks/{task_id}/retries` — 任务重试历史

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `task_id` | path | string | 是 | — | 格式：uuid |
| `limit` | query | integer | 否 | `20` | 取值：1–100 |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [TaskRetryOut](#schema-TaskRetryOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-273"></a>
#### 273. `GET /api/v1/workspaces/{workspace_id}/queue/status` — 队列状态（谁在消费、堆了多少）

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [QueueStatus](#schema-QueueStatus) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-274"></a>
#### 274. `GET /api/v1/workspaces/{workspace_id}/analytics/quality` — 质量看板

**认证** 需要登录 · 权限 `analytics:read`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `from` | query | string(date) \| null | 否 | — | — |
| `to` | query | string(date) \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [QualityStatsOut](#schema-QualityStatsOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-275"></a>
#### 275. `GET /api/v1/workspaces/{workspace_id}/analytics/cost` — 成本看板

**认证** 需要登录 · 权限 `analytics:cost`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `from` | query | string(date) \| null | 否 | — | — |
| `to` | query | string(date) \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [CostStatsOut](#schema-CostStatsOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-276"></a>
#### 276. `GET /api/v1/workspaces/{workspace_id}/activity` — 活动时间线

**认证** 需要登录 · 权限 `activity:read`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `from` | query | string \| null | 否 | — | — |
| `to` | query | string \| null | 否 | — | — |
| `source` | query | string[] \| null | 否 | — | — |
| `min_importance` | query | integer | 否 | `1` | 取值：1–5 |
| `limit` | query | integer | 否 | `100` | 取值：1–200 |
| `mine` | query | boolean | 否 | `true` | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [ActivityOut](#schema-ActivityOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-277"></a>
#### 277. `GET /api/v1/workspaces/{workspace_id}/activity/today` — 今日活动聚合

**认证** 需要登录 · 权限 `activity:read`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `day` | query | string(date) \| null | 否 | — | — |
| `timezone` | query | string | 否 | `"Asia/Shanghai"` | 长度：0–64 |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [TodayOut](#schema-TodayOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

---

<a id="domain-dev"></a>
### 2.16 开发辅助（2 个操作）

仅在 `APP_ENV=development` 下可用，用于造测试用户和读取开发期邮件。生产环境访问返回 404。

**本域错误码**

| HTTP | code | 说明 |
|---|---|---|
| 404 | `NOT_FOUND` | 接口不存在 |
| 422 | `INVALID_EMAIL` | 邮箱格式不正确 |
| 502 | `MAIL_DELIVERY_FAILED` | 邮件发送失败，请稍后重试 |

**端点索引**

| # | 方法 | 路径 | 说明 | 认证 | 权限 |
|---|---|---|---|---|---|
| 278 | POST | [`/api/v1/dev/users`](#op-278) | 创建测试用户（仅开发） | 公开 | — |
| 279 | GET | [`/api/v1/dev/mailbox`](#op-279) | 查看开发期发出的邮件 | 公开 | — |

<a id="op-278"></a>
#### 278. `POST /api/v1/dev/users` — 创建测试用户（仅开发）

**认证** 公开

**请求体** · `application/json` · [DevUserCreate](#schema-DevUserCreate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `email` | string | 是 | — | 长度：3–255 |
| `display_name` | string | 是 | — | 长度：1–100 |

**响应**

| 状态 | 内容 |
|---|---|
| 201 | [DevUserOut](#schema-DevUserOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-279"></a>
#### 279. `GET /api/v1/dev/mailbox` — 查看开发期发出的邮件

``mail_provider=console`` 时，邮件正文（含验证/重置链接）在这里可查。

存在的理由：本地没有 SMTP，但「注册 → 点链接 → 验证成功」这条链路必须能
完整跑通，否则认证只能靠单元测试验证，真机问题要到生产才暴露。

**认证** 公开

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `limit` | query | integer | 否 | `20` | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [DevMailOut](#schema-DevMailOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

---

<a id="domain-other"></a>
### 2.17 其他（18 个操作）

未归入既有业务域的新接口。

**本域错误码**

| HTTP | code | 说明 |
|---|---|---|
| 404 | `EVENT_NOT_FOUND` | 事件不存在 |
| 404 | `HOTLIST_ITEM_NOT_FOUND` | 热榜条目不存在，可能已被新一轮榜单替换 |
| 404 | `HOTLIST_PLATFORM_NOT_FOUND` | 热榜平台不存在 |
| 404 | `MODEL_CONNECTION_NOT_FOUND` | 模型连接不存在 |
| 404 | `TASK_NOT_FOUND` | 任务不存在 |
| 409 | `MODEL_CONNECTION_NAME_TAKEN` | 同名模型连接已存在 |
| 409 | `TASK_NOT_CANCELLABLE` | 任务已结束，无法取消 |
| 409 | `TASK_NOT_RETRYABLE` | 只有失败或已取消的任务可以重试；成功任务请新建任务 |
| 422 | `BASE_URL_NOT_ALLOWED` | 非本机地址必须使用 https:// / Base URL 不能指向内网或保留地址 / Base URL 缺少主机名 / Base URL 不能包含用户名或密码 / Base URL 必须以 https:// 或 http:// 开头 |
| 422 | `BASE_URL_REQUIRED` | 自定义厂商必须填写 Base URL |
| 422 | `CAPABILITY_REQUIRED` | 至少选择一种能力 |
| 422 | `CHAT_MODEL_REQUIRED` | 只有 Chat 连接才能设置 fast/smart 模型 / Chat 连接必须填写模型名 |
| 422 | `DUPLICATE_CAPABILITY` | 能力不能重复 |
| 422 | `EMBEDDING_DIM_UNSUPPORTED` | 当前向量列与 HNSW 索引固定为 1024 维，Embedding 维度必须是 1024 |
| 422 | `EMBEDDING_MODEL_MISMATCH` | 模型名与连接配置不一致 |
| 422 | `EMBEDDING_MODEL_REQUIRED` | Embedding 连接必须填写模型名 |
| 422 | `EMBEDDING_NOT_SUPPORTED` | 该连接没有 Embedding 能力 |
| 422 | `INVALID_NAME` | 连接名称不能为空 |
| 422 | `MODEL_CONNECTION_DISABLED` | 该连接当前不可用 |

**端点索引**

| # | 方法 | 路径 | 说明 | 认证 | 权限 |
|---|---|---|---|---|---|
| 280 | GET | [`/api/v1/hotlist/platforms`](#op-280) | 热榜平台列表 | 登录 | — |
| 281 | GET | [`/api/v1/hotlist/items`](#op-281) | 某个平台的当前榜单 | 登录 | — |
| 282 | POST | [`/api/v1/workspaces/{workspace_id}/hotlist/{item_id}/research`](#op-282) | 把热榜条目推进调研 | 登录 | `topic:write` |
| 283 | GET | [`/api/v1/me/model-connections/providers`](#op-283) | 模型厂商预设 | 公开 | — |
| 284 | GET | [`/api/v1/me/model-connections`](#op-284) | 我的模型连接 | 登录 | — |
| 285 | POST | [`/api/v1/me/model-connections`](#op-285) | 新增模型连接 | 登录 | — |
| 286 | PATCH | [`/api/v1/me/model-connections/{connection_id}`](#op-286) | 修改模型连接 | 登录 | — |
| 287 | DELETE | [`/api/v1/me/model-connections/{connection_id}`](#op-287) | 删除模型连接 | 登录 | — |
| 288 | POST | [`/api/v1/me/model-connections/{connection_id}/test`](#op-288) | 测试连接 | 登录 | — |
| 289 | POST | [`/api/v1/me/model-connections/{connection_id}/default`](#op-289) | 设为默认 | 登录 | — |
| 290 | GET | [`/api/v1/workspaces/{workspace_id}/model-connections`](#op-290) | 工作区模型连接 | 登录 | 成员 |
| 291 | POST | [`/api/v1/workspaces/{workspace_id}/model-connections`](#op-291) | 新增工作区模型连接 | 登录 | `workspace:update` |
| 292 | PATCH | [`/api/v1/workspaces/{workspace_id}/model-connections/{connection_id}`](#op-292) | 修改工作区模型连接 | 登录 | `workspace:update` |
| 293 | DELETE | [`/api/v1/workspaces/{workspace_id}/model-connections/{connection_id}`](#op-293) | 删除工作区模型连接 | 登录 | `workspace:update` |
| 294 | POST | [`/api/v1/workspaces/{workspace_id}/model-connections/{connection_id}/test`](#op-294) | 测试工作区连接 | 登录 | `workspace:update` |
| 295 | POST | [`/api/v1/workspaces/{workspace_id}/model-connections/{connection_id}/default`](#op-295) | 设为工作区默认 | 登录 | `workspace:update` |
| 296 | GET | [`/api/v1/workspaces/{workspace_id}/model-settings`](#op-296) | 工作区模型设置 | 登录 | 成员 |
| 297 | PUT | [`/api/v1/workspaces/{workspace_id}/model-settings`](#op-297) | 更新工作区向量模型 | 登录 | `workspace:update` |

<a id="op-280"></a>
#### 280. `GET /api/v1/hotlist/platforms` — 热榜平台列表

**认证** 需要登录

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [HotlistPlatformOut](#schema-HotlistPlatformOut)[] |

**错误** 通用：`401 UNAUTHENTICATED`。本域专有错误见本节开头的错误表。

<a id="op-281"></a>
#### 281. `GET /api/v1/hotlist/items` — 某个平台的当前榜单

**认证** 需要登录

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `platform` | query | string | 是 | — | 长度：1–50 |
| `limit` | query | integer | 否 | `50` | 取值：1–100 |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [HotlistBoardOut](#schema-HotlistBoardOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-282"></a>
#### 282. `POST /api/v1/workspaces/{workspace_id}/hotlist/{item_id}/research` — 把热榜条目推进调研

幂等：同一条目重复点击会复用同一条外部事件与同一个调研任务。热榜默认不进线索池，只有这个动作才会写入 external_events。

**认证** 需要登录 · 权限 `topic:write`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `item_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [HotlistResearchOut](#schema-HotlistResearchOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-283"></a>
#### 283. `GET /api/v1/me/model-connections/providers` — 模型厂商预设

**认证** 公开

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [ProviderPresetOut](#schema-ProviderPresetOut)[] |

**错误** 无额外通用错误；本域专有错误见本节开头的错误表。

<a id="op-284"></a>
#### 284. `GET /api/v1/me/model-connections` — 我的模型连接

**认证** 需要登录

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [ModelConnectionOut](#schema-ModelConnectionOut)[] |

**错误** 通用：`401 UNAUTHENTICATED`。本域专有错误见本节开头的错误表。

<a id="op-285"></a>
#### 285. `POST /api/v1/me/model-connections` — 新增模型连接

**认证** 需要登录

**请求体** · `application/json` · [ModelConnectionCreate](#schema-ModelConnectionCreate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `name` | string | 是 | — | 长度：1–80 |
| `provider` | string | 是 | — | 长度：1–40 |
| `base_url` | string \| null | 否 | — | — |
| `api_key` | string | 是 | — | 长度：1–4096 |
| `capabilities` | string[] | 否 | — | — |
| `chat_model` | string \| null | 否 | — | — |
| `embedding_model` | string \| null | 否 | — | — |
| `fast_model` | string \| null | 否 | — | — |
| `smart_model` | string \| null | 否 | — | — |
| `embedding_dim` | integer \| null | 否 | `1024` | — |
| `input_price_per_1k` | number \| string | 否 | `"0"` | — |
| `output_price_per_1k` | number \| string | 否 | `"0"` | — |
| `max_output_tokens` | integer | 否 | `8192` | 取值：1.0–1000000.0 |
| `is_default` | boolean | 否 | `false` | — |

**响应**

| 状态 | 内容 |
|---|---|
| 201 | [ModelConnectionOut](#schema-ModelConnectionOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-286"></a>
#### 286. `PATCH /api/v1/me/model-connections/{connection_id}` — 修改模型连接

**认证** 需要登录

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `connection_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [ModelConnectionUpdate](#schema-ModelConnectionUpdate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `name` | string \| null | 否 | — | — |
| `provider` | string \| null | 否 | — | — |
| `base_url` | string \| null | 否 | — | — |
| `api_key` | string \| null | 否 | — | — |
| `capabilities` | string[] \| null | 否 | — | — |
| `chat_model` | string \| null | 否 | — | — |
| `embedding_model` | string \| null | 否 | — | — |
| `fast_model` | string \| null | 否 | — | — |
| `smart_model` | string \| null | 否 | — | — |
| `embedding_dim` | integer \| null | 否 | — | — |
| `input_price_per_1k` | number \| string \| null | 否 | — | — |
| `output_price_per_1k` | number \| string \| null | 否 | — | — |
| `max_output_tokens` | integer \| null | 否 | — | — |
| `is_default` | boolean \| null | 否 | — | — |
| `status` | string \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [ModelConnectionOut](#schema-ModelConnectionOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-287"></a>
#### 287. `DELETE /api/v1/me/model-connections/{connection_id}` — 删除模型连接

**认证** 需要登录

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `connection_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 204 | 无响应体 |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-288"></a>
#### 288. `POST /api/v1/me/model-connections/{connection_id}/test` — 测试连接

**认证** 需要登录

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `connection_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [ModelConnectionTestRequest](#schema-ModelConnectionTestRequest)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `capability` | string \| null | 否 | — | — |
| `model` | string \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [ModelConnectionTestOut](#schema-ModelConnectionTestOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-289"></a>
#### 289. `POST /api/v1/me/model-connections/{connection_id}/default` — 设为默认

**认证** 需要登录

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `connection_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [ModelConnectionOut](#schema-ModelConnectionOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-290"></a>
#### 290. `GET /api/v1/workspaces/{workspace_id}/model-connections` — 工作区模型连接

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [ModelConnectionOut](#schema-ModelConnectionOut)[] |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-291"></a>
#### 291. `POST /api/v1/workspaces/{workspace_id}/model-connections` — 新增工作区模型连接

**认证** 需要登录 · 权限 `workspace:update`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [ModelConnectionCreate](#schema-ModelConnectionCreate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `name` | string | 是 | — | 长度：1–80 |
| `provider` | string | 是 | — | 长度：1–40 |
| `base_url` | string \| null | 否 | — | — |
| `api_key` | string | 是 | — | 长度：1–4096 |
| `capabilities` | string[] | 否 | — | — |
| `chat_model` | string \| null | 否 | — | — |
| `embedding_model` | string \| null | 否 | — | — |
| `fast_model` | string \| null | 否 | — | — |
| `smart_model` | string \| null | 否 | — | — |
| `embedding_dim` | integer \| null | 否 | `1024` | — |
| `input_price_per_1k` | number \| string | 否 | `"0"` | — |
| `output_price_per_1k` | number \| string | 否 | `"0"` | — |
| `max_output_tokens` | integer | 否 | `8192` | 取值：1.0–1000000.0 |
| `is_default` | boolean | 否 | `false` | — |

**响应**

| 状态 | 内容 |
|---|---|
| 201 | [ModelConnectionOut](#schema-ModelConnectionOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-292"></a>
#### 292. `PATCH /api/v1/workspaces/{workspace_id}/model-connections/{connection_id}` — 修改工作区模型连接

**认证** 需要登录 · 权限 `workspace:update`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `connection_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [ModelConnectionUpdate](#schema-ModelConnectionUpdate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `name` | string \| null | 否 | — | — |
| `provider` | string \| null | 否 | — | — |
| `base_url` | string \| null | 否 | — | — |
| `api_key` | string \| null | 否 | — | — |
| `capabilities` | string[] \| null | 否 | — | — |
| `chat_model` | string \| null | 否 | — | — |
| `embedding_model` | string \| null | 否 | — | — |
| `fast_model` | string \| null | 否 | — | — |
| `smart_model` | string \| null | 否 | — | — |
| `embedding_dim` | integer \| null | 否 | — | — |
| `input_price_per_1k` | number \| string \| null | 否 | — | — |
| `output_price_per_1k` | number \| string \| null | 否 | — | — |
| `max_output_tokens` | integer \| null | 否 | — | — |
| `is_default` | boolean \| null | 否 | — | — |
| `status` | string \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [ModelConnectionOut](#schema-ModelConnectionOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-293"></a>
#### 293. `DELETE /api/v1/workspaces/{workspace_id}/model-connections/{connection_id}` — 删除工作区模型连接

**认证** 需要登录 · 权限 `workspace:update`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `connection_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 204 | 无响应体 |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-294"></a>
#### 294. `POST /api/v1/workspaces/{workspace_id}/model-connections/{connection_id}/test` — 测试工作区连接

**认证** 需要登录 · 权限 `workspace:update`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `connection_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [ModelConnectionTestRequest](#schema-ModelConnectionTestRequest)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `capability` | string \| null | 否 | — | — |
| `model` | string \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [ModelConnectionTestOut](#schema-ModelConnectionTestOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-295"></a>
#### 295. `POST /api/v1/workspaces/{workspace_id}/model-connections/{connection_id}/default` — 设为工作区默认

**认证** 需要登录 · 权限 `workspace:update`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |
| `connection_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [ModelConnectionOut](#schema-ModelConnectionOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-296"></a>
#### 296. `GET /api/v1/workspaces/{workspace_id}/model-settings` — 工作区模型设置

**认证** 需要登录 · 工作区成员

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [WorkspaceModelSettingsOut](#schema-WorkspaceModelSettingsOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

<a id="op-297"></a>
#### 297. `PUT /api/v1/workspaces/{workspace_id}/model-settings` — 更新工作区向量模型

**认证** 需要登录 · 权限 `workspace:update`

**参数**

| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `workspace_id` | path | string | 是 | — | 格式：uuid |

**请求体** · `application/json` · [WorkspaceModelSettingsUpdate](#schema-WorkspaceModelSettingsUpdate)

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `embedding_connection_id` | string \| null | 否 | — | — |
| `embedding_model` | string \| null | 否 | — | — |

**响应**

| 状态 | 内容 |
|---|---|
| 200 | [WorkspaceModelSettingsOut](#schema-WorkspaceModelSettingsOut) |
| 422 | `VALIDATION_ERROR`（problem+json） |

**错误** 通用：`401 UNAUTHENTICATED`、`404 WORKSPACE_NOT_FOUND`、`403 FORBIDDEN`、`422 VALIDATION_ERROR`。本域专有错误见本节开头的错误表。

---

<a id="sec-enums"></a>
## 3. 状态与枚举

| 对象 | 常量类 | 取值 |
|---|---|---|
| 用户 | `UserStatus` | `ACTIVE` / `SUSPENDED` / `DELETED` |
| 工作区 | `WorkspaceStatus` | `ACTIVE` / `ARCHIVED` |
| 技能运行 | `SkillRunStatus` | `RUNNING` / `SUCCEEDED` / `FAILED` / `SKIPPED` |
| 工具调用 | `ToolCallStatus` | `RUNNING` / `SUCCEEDED` / `FAILED` |
| 内容 | `ContentStatus` | `DRAFT` / `READY` / `ARCHIVED` |
| 审批 | `ApprovalStatus` | `PENDING` / `APPROVED` / `REJECTED` / `CANCELLED` |
| 创作会话 | `SessionStatus` | `DRAFT` / `MINING` / `SIGNALS_READY` / `GENERATING` / `IDEAS_READY` / `SELECTED` / `DRAFTED` / `ARCHIVED` |
| 创意 | `IdeaStatus` | `PROPOSED` / `SELECTED` / `REJECTED` / `ARCHIVED` |
| 决策 | `DecisionStatus` | `PROPOSED` / `APPROVED` / `REJECTED` / `EXECUTED` / `SUPERSEDED` |
| 编辑流程 | `EditorialRunStatus` | `RUNNING` / `WAITING_HUMAN` / `PASSED` / `FAILED` / `CANCELLED` |
| 生产 | `ProductionStatus` | `PENDING` / `RUNNING` / `SUCCEEDED` / `FAILED` / `CANCELLED` |
| 发布 | `PublicationStatus` | `PENDING` / `PUBLISHING` / `PUBLISHED` / `FAILED` / `DELETED` |
| 内容支柱 | `PillarStatus` | `ACTIVE` / `ARCHIVED` |
| Agent 运行 | `AgentRunStatus` | `RUNNING` / `SUCCEEDED` / `FAILED` / `CANCELLED` |
| 战略 | `StrategyStatus` | `DRAFT` / `ACTIVE` / `PAUSED` / `ARCHIVED` |
| 任务 | `TaskStatus` | `PENDING` / `READY` / `RUNNING` / `WAITING` / `RETRYING` / `SUCCEEDED` / `FAILED` / `CANCELLED` |
| 选题 | `TopicStatus` | `CANDIDATE` / `RECOMMENDED` / `SELECTED` / `REJECTED` / `EXPIRED` / `USED` |

**核心状态机**

```text
战略   DRAFT ──activate──> ACTIVE ──(被别的战略激活)──> PAUSED ──activate──> ACTIVE
                          └──> ARCHIVED（不能新增版本/激活）

选题   CANDIDATE / RECOMMENDED ──select──> SELECTED ──(产出后)──> USED
                              └──reject──> REJECTED
                              └──超期──> EXPIRED

决策   PROPOSED ──approve──> APPROVED ──(执行)──> EXECUTED
          └──reject──> REJECTED        （被新决策替代 → SUPERSEDED）

内容   DRAFT ──(审批通过/署名)──> READY ──(发布)──> 保持 READY + PUBLISHED 发布记录
          └──archive──> ARCHIVED        （待审由 approvals.PENDING 表达，不占内容状态）

任务   PENDING ──依赖满足──> READY ──worker 领取──> RUNNING ──> SUCCEEDED
          │                    │                     ├──> FAILED（重试耗尽）
          │                    │                     ├──> WAITING（等人工）
          │                    │                     └──> RETRYING ──退避到期──> READY
          └────────────────────┴──────────────────────> CANCELLED

编辑   RUNNING ──> PASSED / WAITING_HUMAN / FAILED / CANCELLED
```

审批记录 `approvals.status` 独立于内容状态：`PENDING → APPROVED / REJECTED`，被新结论作废时 `CANCELLED`。

---

<a id="sec-flows"></a>
## 4. 端到端示例

### 4.1 登录并确认身份

```bash
BASE=http://localhost:8000
curl -s -c cookies.txt -X POST "$BASE/api/v1/auth/login" \
  -H 'Content-Type: application/json' \
  -d '{"email":"dev@xing.dev","password":"xing-dev-2026","remember":true}'

curl -s -b cookies.txt "$BASE/api/v1/auth/me"
WS=$(curl -s -b cookies.txt "$BASE/api/v1/workspaces" | python -c "import json,sys;print(json.load(sys.stdin)[0]['id'])")
```

### 4.2 内容主链：战略 → 事件 → 选题 → 内容 → 审批

```bash
SID=$(curl -s -b cookies.txt -X POST "$BASE/api/v1/workspaces/$WS/strategies" \
  -H 'Content-Type: application/json' \
  -d '{"name":"2026 Q4","strategy_config":{"content_directions":["AI 与创作者"]}}' \
  | python -c "import json,sys;print(json.load(sys.stdin)['id'])")
curl -s -b cookies.txt -X POST "$BASE/api/v1/workspaces/$WS/strategies/$SID/activate"

curl -s -b cookies.txt -X POST "$BASE/api/v1/workspaces/$WS/events/ingest" \
  -H 'Content-Type: application/json' \
  -d '{"source_type":"NEWS","external_id":"demo-001","title":"AI 编程工具发布新版","summary":"支持跨文件重构","url":"https://example.com/1","source_published_at":"2026-12-13T00:00:00Z"}'

TID=$(curl -s -b cookies.txt -X POST "$BASE/api/v1/workspaces/$WS/topics/recommend?limit=5" \
  | python -c "import json,sys;print(json.load(sys.stdin)[0]['id'])")
curl -s -b cookies.txt -X POST "$BASE/api/v1/workspaces/$WS/topics/$TID/select" \
  -H 'Content-Type: application/json' -d '{"rationale":"时效性强，素材足够"}'

CID=$(curl -s -b cookies.txt -X POST "$BASE/api/v1/workspaces/$WS/contents" \
  -H 'Content-Type: application/json' \
  -d "{\"title\":\"实测：AI 编程工具的新版本\",\"topic_id\":\"$TID\",\"body\":\"正文初稿\"}" \
  | python -c "import json,sys;print(json.load(sys.stdin)['id'])")
curl -s -b cookies.txt -X POST "$BASE/api/v1/workspaces/$WS/contents/$CID/approve" \
  -H 'Content-Type: application/json' -d '{"comment":"可以发"}'
```

### 4.3 Agent 流式执行

```bash
CONV=$(curl -s -b cookies.txt -X POST "$BASE/api/v1/workspaces/$WS/agent/conversations" \
  -H 'Content-Type: application/json' -d '{"title":"写一篇实时热点"}' \
  | python -c "import json,sys;print(json.load(sys.stdin)['id'])")

curl -N -b cookies.txt -X POST "$BASE/api/v1/workspaces/$WS/agent/conversations/$CONV/messages/stream" \
  -H 'Content-Type: application/json' \
  -d '{"content":"写一篇关于今天 AI 热点的高质量文章","mode":"act"}'
```

### 4.4 两段式上传

```text
POST /workspaces/{ws}/media/upload/presign   -> {media_id, upload_url, ...}
PUT  <upload_url>                            -> 文件字节
POST /workspaces/{ws}/media/upload/{media_id}/commit
```

---

<a id="sec-schemas"></a>
## 附录 A：数据模型

共 266 个 Schema，按名称排序。字段类型中的链接会跳到对应 Schema；`| null` 表示可空，`[]` 表示数组，`map<string, T>` 表示动态键对象。

<a id="schema-ActivityOut"></a>
### ActivityOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `source` | string | 是 | — | — |
| `event_type` | string | 是 | — | — |
| `importance` | integer | 是 | — | — |
| `occurred_at` | string | 是 | — | 格式：date-time |
| `actor_id` | string \| null | 否 | — | — |
| `entity_type` | string \| null | 否 | — | — |
| `entity_id` | string \| null | 否 | — | — |
| `task_id` | string \| null | 否 | — | — |
| `agent_run_id` | string \| null | 否 | — | — |
| `payload` | object | 否 | — | — |

<a id="schema-AgentConversationCreate"></a>
### AgentConversationCreate

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `title` | string \| null | 否 | — | — |

<a id="schema-AgentInterruptCreate"></a>
### AgentInterruptCreate

中途插一句话。它落成 pinned INSTRUCTION，下一次决策就会读到。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `instruction` | string | 是 | — | 长度：1–4000 |

<a id="schema-AgentMessageCreate"></a>
### AgentMessageCreate

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `content` | string | 是 | — | 长度：1–8000 |
| `mode` | string | 否 | `"read"` | 枚举：`read` / `act` |

<a id="schema-AgentRunNoteCreate"></a>
### AgentRunNoteCreate

人写一条 run 底稿。``GAP`` 也可以由工具自动写，但接口不禁止人补。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `kind` | string | 是 | — | 枚举：`FACT` / `DECISION` / `REJECTED` / `GAP` / `INSTRUCTION` |
| `content` | string | 是 | — | 长度：1–4000 |
| `ref_id` | string \| null | 否 | — | — |
| `pinned` | boolean | 否 | `false` | — |

<a id="schema-AgentRunNoteOut"></a>
### AgentRunNoteOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `run_id` | string | 是 | — | 格式：uuid |
| `kind` | string | 是 | — | 枚举：`FACT` / `DECISION` / `REJECTED` / `GAP` / `INSTRUCTION` |
| `content` | string | 是 | — | — |
| `ref_id` | string \| null | 否 | — | — |
| `pinned` | boolean | 是 | — | — |
| `created_by` | string \| null | 否 | — | — |
| `created_at` | string | 是 | — | 格式：date-time |

<a id="schema-AgentRunOut"></a>
### AgentRunOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `status` | string | 是 | — | — |
| `goal` | string | 是 | — | — |
| `plan` | object \| null | 否 | — | — |
| `output` | object \| null | 否 | — | — |
| `step_count` | integer | 是 | — | — |
| `max_steps` | integer | 是 | — | — |
| `total_cost` | number | 是 | — | — |
| `started_at` | string | 是 | — | 格式：date-time |
| `completed_at` | string \| null | 否 | — | — |

<a id="schema-AgentSendOut"></a>
### AgentSendOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `user_message` | [MessageOut](#schema-MessageOut) | 是 | — | — |
| `assistant_message` | [MessageOut](#schema-MessageOut) | 是 | — | — |
| `run_id` | string \| null | 否 | — | — |
| `intent` | string | 是 | — | — |
| `steps` | integer | 是 | — | — |
| `citations` | map<string, string>[] | 否 | — | — |

<a id="schema-ApprovalOut"></a>
### ApprovalOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `content_id` | string | 是 | — | 格式：uuid |
| `stage` | string | 是 | — | — |
| `status` | string | 是 | — | — |
| `reviewer_id` | string \| null | 是 | — | — |
| `comment` | string \| null | 是 | — | — |
| `decided_at` | string \| null | 是 | — | — |
| `created_at` | string | 是 | — | 格式：date-time |

<a id="schema-ArticleBriefCreate"></a>
### ArticleBriefCreate

Request a source-grounded article brief.

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `topic` | string | 是 | — | 长度：1–500 |
| `objective` | string | 是 | — | 长度：1–300 |
| `audience` | string | 是 | — | 长度：1–300 |
| `source_asset_ids` | string[] | 是 | — | — |
| `channel` | string \| null | 否 | — | — |
| `instruction` | string \| null | 否 | — | — |

<a id="schema-ArticleDraftCreate"></a>
### ArticleDraftCreate

Request an article draft from an existing BRIEF asset.

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `brief_asset_id` | string | 是 | — | 格式：uuid |
| `instruction` | string \| null | 否 | — | — |
| `target_chars` | integer \| null | 否 | — | — |

<a id="schema-AskConversationCreate"></a>
### AskConversationCreate

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `title` | string \| null | 否 | — | — |
| `scope_type` | string | 否 | `"WORKSPACE"` | 枚举：`WORKSPACE` / `ASSET` |
| `scope_id` | string \| null | 否 | — | — |

<a id="schema-AskMessageCreate"></a>
### AskMessageCreate

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `content` | string | 是 | — | 长度：1–4000 |

<a id="schema-AskSendOut"></a>
### AskSendOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `user_message` | [MessageOut](#schema-MessageOut) | 是 | — | — |
| `assistant_message` | [MessageOut](#schema-MessageOut) | 是 | — | — |

<a id="schema-AssetBriefUpdate"></a>
### AssetBriefUpdate

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `brief` | [BriefDoc](#schema-BriefDoc) | 是 | — | — |
| `change_summary` | string | 是 | — | 长度：1–300 |

<a id="schema-AssetCandidateOut"></a>
### AssetCandidateOut

资产派生候选：从信号/创意聚合出来，不直接暴露原始模型输出。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `session_id` | string | 是 | — | 格式：uuid |
| `title` | string | 是 | — | — |
| `one_liner` | string | 是 | — | — |
| `thesis` | string | 是 | — | — |
| `angle` | string | 是 | — | — |
| `why_now` | string | 是 | — | — |
| `audience` | string | 是 | — | — |
| `fit_score` | integer | 是 | — | — |
| `novelty_score` | integer | 是 | — | — |
| `risk_score` | integer | 是 | — | — |
| `effort_score` | integer | 是 | — | — |
| `score` | number | 是 | — | — |
| `signal_types` | string[] | 否 | — | — |
| `evidence_count` | integer | 否 | `0` | — |
| `source_assets` | map<string, string>[] | 否 | — | — |
| `status` | string | 是 | — | — |
| `promoted_topic_id` | string \| null | 否 | — | — |

<a id="schema-AssetCommitOut"></a>
### AssetCommitOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `asset` | [xing__schemas__knowledge__AssetOut](#schema-xing__schemas__knowledge__AssetOut) | 是 | — | — |
| `duplicate` | boolean | 是 | — | — |

<a id="schema-AssetCreate"></a>
### AssetCreate

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `title` | string | 是 | — | 长度：1–300 |
| `body` | string \| null | 否 | — | — |
| `asset_type` | string | 否 | `"ARTICLE"` | 枚举：`ARTICLE` / `POST` / `SCRIPT` / `AUDIO` / `NOTE` / `SUMMARY` / `BRIEF` / `TEMPLATE` / `FAQ` / `VARIANT` |
| `asset_kind` | string | 否 | `"COMPOSED"` | 枚举：`SOURCE` / `DERIVED` / `COMPOSED` |
| `summary` | string \| null | 否 | — | — |
| `source_type` | string | 否 | `"GENERATED"` | 枚举：`UPLOAD` / `URL` / `PASTE` / `GENERATED` / `CHAT` / `IMPORT` |
| `source_ref` | string \| null | 否 | — | — |
| `parent_asset_id` | string \| null | 否 | — | — |
| `collection_id` | string \| null | 否 | — | — |
| `visibility` | string | 否 | `"WORKSPACE"` | 枚举：`PRIVATE` / `WORKSPACE` / `SHARED` |
| `language` | string | 否 | `"zh"` | 长度：2–16 |

<a id="schema-AssetImport"></a>
### AssetImport

文本导入。P0 先支持粘贴文本；文件/URL 复用同一服务后再接。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `title` | string | 是 | — | 长度：1–300 |
| `text` | string | 是 | — | 长度：1–2000000 |
| `asset_type` | string | 否 | `"NOTE"` | 枚举：`ARTICLE` / `POST` / `SCRIPT` / `AUDIO` / `NOTE` / `SUMMARY` / `BRIEF` / `TEMPLATE` / `FAQ` / `VARIANT` |
| `asset_kind` | string | 否 | `"SOURCE"` | 枚举：`SOURCE` / `DERIVED` / `COMPOSED` |
| `summary` | string \| null | 否 | — | — |
| `source_type` | string | 否 | `"PASTE"` | 枚举：`UPLOAD` / `URL` / `PASTE` / `GENERATED` / `CHAT` / `IMPORT` |
| `source_ref` | string \| null | 否 | — | — |
| `parent_asset_id` | string \| null | 否 | — | — |
| `collection_id` | string \| null | 否 | — | — |
| `visibility` | string | 否 | `"WORKSPACE"` | 枚举：`PRIVATE` / `WORKSPACE` / `SHARED` |
| `language` | string | 否 | `"zh"` | 长度：2–16 |

<a id="schema-AssetImportOut"></a>
### AssetImportOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `asset` | [xing__schemas__asset__AssetOut](#schema-xing__schemas__asset__AssetOut) | 是 | — | — |
| `chunks` | integer | 是 | — | — |

<a id="schema-AssetPipelineOut"></a>
### AssetPipelineOut

资产派生链路体检：让用户看见卡在哪一层，而不是只看到「0 条候选」。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `assets_total` | integer | 是 | — | — |
| `assets_with_body` | integer | 是 | — | — |
| `assets_with_atoms` | integer | 是 | — | — |
| `atoms_total` | integer | 是 | — | — |
| `missing_atom_count` | integer | 是 | — | — |
| `missing_atom_asset_ids` | string[] | 否 | — | — |
| `asset_sessions` | integer | 否 | `0` | — |
| `asset_signals` | integer | 否 | `0` | — |
| `asset_ideas` | integer | 否 | `0` | — |
| `latest_session_id` | string \| null | 否 | — | — |
| `latest_session_status` | string \| null | 否 | — | — |
| `default_audience` | string \| null | 否 | — | — |
| `default_goal` | string \| null | 否 | — | — |

<a id="schema-AssetPresign"></a>
### AssetPresign

申请一个上传位。 ``size_bytes`` 必填：预签名 URL 不能限制大小（S3 的 POST policy 才行）， 所以大小在 commit 阶段核对，这里先记下「用户说多大」。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `filename` | string | 是 | — | 长度：1–255 |
| `size_bytes` | integer | 是 | — | 取值：−∞–52428800.0 |
| `mime` | string | 否 | `""` | 长度：0–120 |

<a id="schema-AssetPresignOut"></a>
### AssetPresignOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `asset_id` | string | 是 | — | 格式：uuid |
| `upload_url` | string | 是 | — | — |
| `headers` | map<string, string> | 是 | — | — |
| `expires_in` | integer | 是 | — | — |
| `storage_key` | string | 是 | — | — |

<a id="schema-AssetReady"></a>
### AssetReady

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `note` | string \| null | 否 | — | — |

<a id="schema-AssetTagOut"></a>
### AssetTagOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `dimension` | string | 是 | — | — |
| `name` | string | 是 | — | — |
| `description` | string \| null | 是 | — | — |
| `confidence` | number | 是 | — | — |
| `source` | string | 是 | — | — |

<a id="schema-AssetTagsSet"></a>
### AssetTagsSet

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `tag_ids` | string[] | 否 | — | — |

<a id="schema-AssetUpdate"></a>
### AssetUpdate

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `title` | string \| null | 否 | — | — |
| `summary` | string \| null | 否 | — | — |
| `asset_type` | string \| null | 否 | — | — |
| `asset_kind` | string \| null | 否 | — | — |
| `source_type` | string \| null | 否 | — | — |
| `source_ref` | string \| null | 否 | — | — |
| `collection_id` | string \| null | 否 | — | — |
| `visibility` | string \| null | 否 | — | — |
| `language` | string \| null | 否 | — | — |

<a id="schema-AssetUrlImport"></a>
### AssetUrlImport

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `url` | string | 是 | — | 长度：8–2048 |

<a id="schema-AssetVariantCreate"></a>
### AssetVariantCreate

从母资产派生一个变体。body 为空时复制母资产当前版本。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `title` | string \| null | 否 | — | — |
| `asset_type` | string | 否 | `"POST"` | 枚举：`ARTICLE` / `POST` / `SCRIPT` / `AUDIO` / `NOTE` / `SUMMARY` / `BRIEF` / `TEMPLATE` / `FAQ` / `VARIANT` |
| `body` | string \| null | 否 | — | — |
| `collection_id` | string \| null | 否 | — | — |

<a id="schema-AuthProvidersOut"></a>
### AuthProvidersOut

登录页据此决定显示哪些入口。没配 client_id 就不显示 GitHub 按钮。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `password` | boolean | 否 | `true` | — |
| `github` | boolean | 否 | `false` | — |

<a id="schema-Body_import_file_api_v1_workspaces__workspace_id__assets_import_file_post"></a>
### Body_import_file_api_v1_workspaces__workspace_id__assets_import_file_post

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `file` | string | 是 | — | — |

<a id="schema-BriefDoc"></a>
### BriefDoc

一份完整的文章简报。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `working_title` | string | 是 | — | 长度：1–120 |
| `goal` | string | 是 | — | 长度：1–300 |
| `audience` | string | 是 | — | 长度：1–300 |
| `audience_state` | string | 是 | — | 长度：1–600 |
| `angle` | string | 是 | — | 长度：1–300 |
| `thesis` | string | 是 | — | 长度：1–400 |
| `keywords` | string[] | 否 | — | — |
| `title_options` | string[] | 是 | — | — |
| `hook` | string | 是 | — | 长度：1–600 |
| `outline` | [BriefSection](#schema-BriefSection)[] | 是 | — | — |
| `story_beats` | string[] | 否 | — | — |
| `style` | string | 是 | — | 长度：1–300 |
| `cta` | string | 是 | — | 长度：1–300 |
| `risks` | string[] | 否 | — | — |
| `evidence_gaps` | string[] | 否 | — | — |

<a id="schema-BriefEdit"></a>
### BriefEdit

改简报：给完整的一份，服务端插新消息并移动指针。 不给字段级 patch：简报是一份要整体成立的文件，逐字段改会让 「把第三节删了但 evidence_refs 还指着它」这类不一致留在库里。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `brief` | [BriefDoc](#schema-BriefDoc) | 是 | — | — |
| `change_summary` | string \| null | 否 | — | — |

<a id="schema-BriefGenerate"></a>
### BriefGenerate

请求生成简报。 ``instruction`` 是这一轮的额外要求（「写给我那些还没开始做内容的同行」）。 与 ``goal`` 分开：goal 是这次会话的总目标（存在会话首条用户消息里）， instruction 是「这一版简报要额外注意什么」。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `instruction` | string \| null | 否 | — | — |
| `content_type` | string | 否 | `"ARTICLE"` | — |

<a id="schema-BriefOut"></a>
### BriefOut

判据本身也对外：用户要能看见「机器拿什么尺子量我」。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `version` | string | 是 | — | — |
| `identity` | string | 是 | — | — |
| `pillars` | [BriefPillarOut](#schema-BriefPillarOut)[] | 是 | — | — |
| `guards` | string[] | 是 | — | — |
| `title_rules` | object | 是 | — | — |
| `compiled_by` | string | 是 | — | — |
| `created_at` | string | 是 | — | 格式：date-time |

<a id="schema-BriefPillarOut"></a>
### BriefPillarOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | — |
| `name` | string | 是 | — | — |
| `share` | number | 是 | — | — |
| `must_have` | string[] | 是 | — | — |
| `must_not` | string[] | 是 | — | — |
| `example_angles` | string[] | 是 | — | — |

<a id="schema-BriefSection"></a>
### BriefSection

正文的一节。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `heading` | string | 是 | — | 长度：1–80 |
| `purpose` | string | 是 | — | 长度：1–300 |
| `key_points` | string[] | 是 | — | — |
| `evidence_refs` | integer[] | 否 | — | — |
| `est_chars` | integer | 否 | `300` | 取值：0.0–+∞ |

<a id="schema-ChainRetry"></a>
### ChainRetry

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `step` | string | 是 | — | 枚举：`deepen` / `write` / `review` |

<a id="schema-ChainReview"></a>
### ChainReview

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `verdict` | string | 是 | — | 枚举：`PASS` / `FAIL` |
| `score` | number | 是 | — | — |
| `issues` | string[] | 否 | — | — |

<a id="schema-ChainStatus"></a>
### ChainStatus

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `topic_id` | string | 是 | — | 格式：uuid |
| `seed_task_id` | string \| null | 是 | — | — |
| `phase` | string | 是 | — | 枚举：`EXPANDING` / `CHECKING` / `SCORING` / `AWAITING_SELECTION` / `DEEPENING` / `WRITING` / `REVIEWING` / `DONE` / `FAILED` / `REJECTED` |
| `steps` | [ChainStep](#schema-ChainStep)[] | 是 | — | — |
| `content_id` | string \| null | 否 | — | — |
| `review` | [ChainReview](#schema-ChainReview) \| null | 否 | — | — |
| `can_select` | boolean | 否 | `false` | — |
| `select_blocked_reason` | string \| null | 否 | — | — |
| `select_blocked_detail` | string \| null | 否 | — | — |
| `select_gaps` | string[] | 否 | — | — |
| `select_gap_details` | string[] | 否 | — | — |
| `failed_step` | string \| null | 否 | — | — |
| `workers_online` | integer \| null | 否 | — | — |

<a id="schema-ChainStep"></a>
### ChainStep

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `key` | string | 是 | — | — |
| `label` | string | 是 | — | — |
| `status` | string | 是 | — | 枚举：`PENDING` / `WAITING` / `QUEUED` / `RUNNING` / `RETRYING` / `DONE` / `FAILED` / `CANCELLED` / `SKIPPED` |
| `task_id` | string \| null | 否 | — | — |
| `error` | object \| null | 否 | — | — |
| `retryable` | boolean | 否 | `false` | — |
| `waiting_s` | integer \| null | 否 | — | — |

<a id="schema-ChangePasswordRequest"></a>
### ChangePasswordRequest

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `current_password` | string \| null | 否 | — | — |
| `new_password` | string | 是 | — | 长度：1–200 |

<a id="schema-CollectionCreate"></a>
### CollectionCreate

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `name` | string | 是 | — | 长度：1–120 |
| `description` | string \| null | 否 | — | — |
| `kind` | string | 否 | `"SERIES"` | 枚举：`SERIES` / `PROJECT` / `CLIENT` / `TOPIC` |
| `visibility` | string | 否 | `"WORKSPACE"` | 枚举：`PRIVATE` / `WORKSPACE` / `SHARED` |

<a id="schema-CollectionOut"></a>
### CollectionOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `name` | string | 是 | — | — |
| `description` | string \| null | 是 | — | — |
| `kind` | string | 是 | — | — |
| `status` | string | 是 | — | — |
| `visibility` | string | 是 | — | — |
| `created_by` | string | 是 | — | 格式：uuid |
| `created_at` | string | 是 | — | 格式：date-time |
| `updated_at` | string | 是 | — | 格式：date-time |

<a id="schema-CollectionUpdate"></a>
### CollectionUpdate

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `name` | string \| null | 否 | — | — |
| `description` | string \| null | 否 | — | — |
| `kind` | string \| null | 否 | — | — |
| `visibility` | string \| null | 否 | — | — |

<a id="schema-ContentCreate"></a>
### ContentCreate

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `title` | string | 是 | — | 长度：1–∞ |
| `content_type` | string | 否 | `"VIDEO_SCRIPT"` | 枚举：`VIDEO_SCRIPT` / `ARTICLE` / `POST` / `AUDIO` / `OTHER` |
| `topic_id` | string \| null | 否 | — | — |
| `decision_id` | string \| null | 否 | — | — |
| `body` | string \| null | 否 | — | — |

<a id="schema-ContentOut"></a>
### ContentOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `topic_id` | string \| null | 是 | — | — |
| `decision_id` | string \| null | 是 | — | — |
| `source_task_id` | string \| null | 否 | — | — |
| `title` | string | 是 | — | — |
| `summary` | string \| null | 否 | — | — |
| `content_type` | string | 是 | — | — |
| `status` | string | 是 | — | — |
| `current_version_number` | integer | 是 | — | — |
| `lock_version` | integer | 是 | — | — |
| `created_at` | string | 是 | — | 格式：date-time |
| `updated_at` | string | 是 | — | 格式：date-time |
| `pending_approval` | boolean | 否 | `false` | — |
| `current_version` | [ContentVersionOut](#schema-ContentVersionOut) \| null | 否 | — | — |

<a id="schema-ContentReview"></a>
### ContentReview

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `comment` | string \| null | 否 | — | — |

<a id="schema-ContentRevise"></a>
### ContentRevise

整篇改写。 ``base_version`` 由客户端带上「我看着哪一版点的」：不给就按当前版。 给了但版号已经落后，服务端不会悄悄改最新版 —— 那等于让用户的要求 作用在一篇他没看过的稿子上。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `instruction` | string | 是 | — | 长度：1–2000 |
| `base_version` | integer \| null | 否 | — | — |

<a id="schema-ContentVersionCreate"></a>
### ContentVersionCreate

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `body` | string | 是 | — | 长度：1–∞ |
| `title` | string \| null | 否 | — | — |
| `change_summary` | string \| null | 否 | — | — |
| `source` | string \| null | 否 | — | — |

<a id="schema-ContentVersionOut"></a>
### ContentVersionOut

内容版本响应。 ``metadata`` 这个字段名撞上了 SQLAlchemy Declarative 的保留属性 （``Base.metadata``），所以 ORM 侧的属性叫 ``extra_metadata``、列名仍是 ``metadata``。这里用 validation_alias 把两者接起来： 从 ORM 对象读 ``extra_metadata``，序列化出去仍然是 ``metadata``，API 契约不变。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `version_number` | integer | 是 | — | — |
| `title` | string | 是 | — | — |
| `body` | string | 是 | — | — |
| `metadata` | object | 是 | — | — |
| `change_summary` | string \| null | 是 | — | — |
| `created_by` | string \| null | 是 | — | — |
| `created_at` | string | 是 | — | 格式：date-time |

<a id="schema-ConversationCreate"></a>
### ConversationCreate

建会话。 ``content_id`` 有值 = 对已有文章继续改（``kind`` 默认应为 REVISE）； 没有值 = 从零聊一篇。两者共用同一个面板，所以不给两个端点。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `title` | string \| null | 否 | — | — |
| `content_id` | string \| null | 否 | — | — |
| `topic_id` | string \| null | 否 | — | — |
| `kind` | string | 否 | `"DRAFT"` | 枚举：`DRAFT` / `REVISE` |

<a id="schema-ConversationDetail"></a>
### ConversationDetail

会话详情 + 一段消息。 ``messages`` 按时间**升序**返回（渲染顺序），但分页游标向过去翻 —— ``before=<message_id>``。倒序查、正序给，是聊天列表的常规做法： 游标要新，渲染要旧到新。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `conversation` | [ConversationOut](#schema-ConversationOut) | 是 | — | — |
| `messages` | [MessageOut](#schema-MessageOut)[] | 是 | — | — |
| `has_more` | boolean | 否 | `false` | — |
| `current_brief` | [BriefDoc](#schema-BriefDoc) \| null | 否 | — | — |

<a id="schema-ConversationOut"></a>
### ConversationOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `content_id` | string \| null | 是 | — | — |
| `topic_id` | string \| null | 是 | — | — |
| `kind` | string | 是 | — | — |
| `scope_type` | string \| null | 否 | — | — |
| `scope_id` | string \| null | 否 | — | — |
| `title` | string \| null | 是 | — | — |
| `status` | string | 是 | — | — |
| `current_brief_message_id` | string \| null | 是 | — | — |
| `created_at` | string | 是 | — | 格式：date-time |
| `updated_at` | string | 是 | — | 格式：date-time |

<a id="schema-ConversationUpdate"></a>
### ConversationUpdate

改会话本身（标题 / 归档）。 与消息不同，会话行是可改的 —— 它只有「叫什么」「还开不开着」两件事， 改它们不需要留历史。消息一条都改不了（append-only），所以这里也没有 「改某条消息」的入口。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `title` | string \| null | 否 | — | — |
| `status` | string \| null | 否 | — | — |

<a id="schema-CostBucketOut"></a>
### CostBucketOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `key` | string | 是 | — | — |
| `label` | string | 是 | — | — |
| `calls` | integer | 是 | — | — |
| `input_tokens` | integer | 是 | — | — |
| `output_tokens` | integer | 是 | — | — |
| `total_tokens` | integer | 是 | — | — |
| `cost` | number | 是 | — | — |

<a id="schema-CostDailyOut"></a>
### CostDailyOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `day` | string(date) | 是 | — | 格式：date |
| `calls` | integer | 是 | — | — |
| `total_tokens` | integer | 是 | — | — |
| `cost` | number | 是 | — | — |

<a id="schema-CostStatsOut"></a>
### CostStatsOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `period_start` | string | 是 | — | 格式：date-time |
| `period_end` | string | 是 | — | 格式：date-time |
| `currency` | string | 否 | `"USD"` | — |
| `calls` | integer | 是 | — | — |
| `input_tokens` | integer | 是 | — | — |
| `output_tokens` | integer | 是 | — | — |
| `total_tokens` | integer | 是 | — | — |
| `total_cost` | number | 是 | — | — |
| `avg_cost_per_call` | number | 是 | — | — |
| `by_day` | [CostDailyOut](#schema-CostDailyOut)[] | 否 | — | — |
| `by_model` | [CostBucketOut](#schema-CostBucketOut)[] | 否 | — | — |
| `by_purpose` | [CostBucketOut](#schema-CostBucketOut)[] | 否 | — | — |
| `by_task_type` | [CostBucketOut](#schema-CostBucketOut)[] | 否 | — | — |
| `by_agent` | [CostBucketOut](#schema-CostBucketOut)[] | 否 | — | — |

<a id="schema-CreativeBriefOut"></a>
### CreativeBriefOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `idea_id` | string | 是 | — | 格式：uuid |
| `content_id` | string \| null | 是 | — | — |
| `conversation_id` | string \| null | 是 | — | — |
| `brief_message_id` | string \| null | 是 | — | — |
| `brief` | [BriefDoc](#schema-BriefDoc) | 是 | — | — |
| `status` | string | 是 | — | — |
| `created_at` | string | 是 | — | 格式：date-time |
| `updated_at` | string | 是 | — | 格式：date-time |
| `version` | integer | 否 | `1` | — |
| `draft_is_stale` | boolean | 否 | `false` | — |

<a id="schema-CreativeBriefUpdate"></a>
### CreativeBriefUpdate

人工改简报。所有字段可选，只提交动过的那几个。 合并之后仍然要按 ``BriefDoc`` 整体校验：``outline`` 只剩两节、 ``title_options`` 只剩 3 条这类「改坏了」的提交必须在写库前挡住 —— 简报是初稿唯一的输入，它一旦不完整，下游写作者就会拿一份残缺的指令 去编内容，而那种错在成稿里是看不出来的。 ``change_summary`` 不参与校验，只写进消息的 ``metadata``，用来回答 「这一版是谁、为什么改的」。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `working_title` | string \| null | 否 | — | — |
| `goal` | string \| null | 否 | — | — |
| `audience` | string \| null | 否 | — | — |
| `audience_state` | string \| null | 否 | — | — |
| `angle` | string \| null | 否 | — | — |
| `thesis` | string \| null | 否 | — | — |
| `keywords` | string[] \| null | 否 | — | — |
| `title_options` | string[] \| null | 否 | — | — |
| `hook` | string \| null | 否 | — | — |
| `outline` | [BriefSection](#schema-BriefSection)[] \| null | 否 | — | — |
| `story_beats` | string[] \| null | 否 | — | — |
| `style` | string \| null | 否 | — | — |
| `cta` | string \| null | 否 | — | — |
| `risks` | string[] \| null | 否 | — | — |
| `evidence_gaps` | string[] \| null | 否 | — | — |
| `change_summary` | string \| null | 否 | — | — |

<a id="schema-CreativeFeedbackOut"></a>
### CreativeFeedbackOut

一次采纳 / 拒绝 / 编辑的留痕。历史只追加，不覆盖。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `idea_id` | string | 是 | — | 格式：uuid |
| `action` | string | 是 | — | — |
| `reason_code` | string \| null | 是 | — | — |
| `reason_text` | string \| null | 是 | — | — |
| `edited_fields` | object | 是 | — | — |
| `created_by` | string \| null | 是 | — | — |
| `created_at` | string | 是 | — | 格式：date-time |

<a id="schema-DecisionCreate"></a>
### DecisionCreate

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `decision_type` | string | 是 | — | 枚举：`TOPIC_SELECTION` / `ANGLE_SELECTION` / `CONTENT_DIRECTION` / `PUBLISHING` / `STRATEGY` |
| `topic_id` | string \| null | 否 | — | — |
| `selected_option` | string \| null | 否 | — | — |
| `rationale` | string \| null | 否 | — | — |
| `score` | number \| null | 否 | — | — |
| `traces` | [DecisionTraceIn](#schema-DecisionTraceIn)[] | 否 | — | — |

<a id="schema-DecisionOut"></a>
### DecisionOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `strategy_version_id` | string | 是 | — | 格式：uuid |
| `topic_id` | string \| null | 是 | — | — |
| `decision_type` | string | 是 | — | — |
| `status` | string | 是 | — | — |
| `selected_option` | string \| null | 是 | — | — |
| `rationale` | string \| null | 是 | — | — |
| `score` | number \| null | 是 | — | — |
| `decided_by` | string \| null | 是 | — | — |
| `decided_at` | string \| null | 是 | — | — |
| `created_at` | string | 是 | — | 格式：date-time |
| `traces` | object[] | 否 | — | — |

<a id="schema-DecisionReview"></a>
### DecisionReview

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `comment` | string \| null | 否 | — | — |

<a id="schema-DecisionTraceIn"></a>
### DecisionTraceIn

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `trace_type` | string | 是 | — | 枚举：`EVIDENCE` / `SCORE` / `RULE` / `ALTERNATIVE` / `CONSTRAINT` |
| `source_type` | string \| null | 否 | — | — |
| `source_id` | string \| null | 否 | — | — |
| `data` | object | 否 | — | — |

<a id="schema-DevMailOut"></a>
### DevMailOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `to` | string | 是 | — | — |
| `subject` | string | 是 | — | — |
| `text` | string | 是 | — | — |
| `provider` | string | 是 | — | — |

<a id="schema-DevUserCreate"></a>
### DevUserCreate

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `email` | string | 是 | — | 长度：3–255 |
| `display_name` | string | 是 | — | 长度：1–100 |

<a id="schema-DevUserOut"></a>
### DevUserOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | — |
| `email` | string | 是 | — | — |
| `display_name` | string | 是 | — | — |

<a id="schema-DigestHighlightOut"></a>
### DigestHighlightOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `event_id` | string \| null | 否 | — | — |
| `source` | string | 是 | — | — |
| `importance` | integer | 是 | — | — |
| `text` | string | 是 | — | — |

<a id="schema-DigestOut"></a>
### DigestOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `digest_date` | string(date) | 是 | — | 格式：date |
| `period` | string | 否 | `"DAY"` | — |
| `timezone` | string | 是 | — | — |
| `summary_md` | string | 是 | — | — |
| `highlights` | [DigestHighlightOut](#schema-DigestHighlightOut)[] | 否 | — | — |
| `open_loops` | string[] | 否 | — | — |
| `event_count` | integer | 是 | — | — |
| `status` | string | 是 | — | — |
| `model` | string \| null | 否 | — | — |
| `cost` | number | 否 | `0.0` | — |
| `created_at` | string | 是 | — | 格式：date-time |

<a id="schema-DigestRebuildIn"></a>
### DigestRebuildIn

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `day` | string(date) \| null | 否 | — | — |
| `timezone` | string | 否 | `"Asia/Shanghai"` | 长度：0–64 |

<a id="schema-DraftRequest"></a>
### DraftRequest

按某份简报写正文。 ``brief_message_id`` 缺省时用会话的 ``current_brief_message_id``。 它同时是幂等键的一部分：同一份简报重复点「写正文」只产一版。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `brief_message_id` | string \| null | 否 | — | — |
| `content_type` | string | 否 | `"ARTICLE"` | — |
| `title` | string \| null | 否 | — | — |

<a id="schema-EditorialAdvanceOut"></a>
### EditorialAdvanceOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `run` | [EditorialRunOut](#schema-EditorialRunOut) | 是 | — | — |
| `action` | string | 是 | — | — |
| `task_id` | string \| null | 否 | — | — |

<a id="schema-EditorialRunCreate"></a>
### EditorialRunCreate

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `topic_id` | string \| null | 否 | — | — |
| `content_id` | string \| null | 否 | — | — |
| `max_chars` | integer \| null | 否 | — | — |

<a id="schema-EditorialRunOut"></a>
### EditorialRunOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `origin` | string | 是 | — | — |
| `stage` | string | 是 | — | — |
| `stage_label` | string | 是 | — | — |
| `status` | string | 是 | — | — |
| `attempt` | integer | 是 | — | — |
| `max_rounds` | integer | 是 | — | — |
| `max_chars` | integer \| null | 否 | — | — |
| `topic_id` | string \| null | 否 | — | — |
| `content_id` | string \| null | 否 | — | — |
| `next_action` | string | 是 | — | — |
| `next_action_label` | string | 是 | — | — |
| `reason` | string | 是 | — | — |
| `gate` | [GateOut](#schema-GateOut) \| null | 否 | — | — |
| `tasks` | [RunTaskOut](#schema-RunTaskOut)[] | 否 | — | — |
| `cost_total` | number | 是 | — | — |
| `updated_at` | string | 是 | — | 格式：date-time |

<a id="schema-EventCluesOut"></a>
### EventCluesOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `event_id` | string | 是 | — | 格式：uuid |
| `clues` | [LeadVerdictOut](#schema-LeadVerdictOut)[] | 否 | — | — |

<a id="schema-EventFetchOut"></a>
### EventFetchOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `event_id` | string | 是 | — | 格式：uuid |
| `status` | string | 是 | — | — |
| `fetch_status` | string | 是 | — | — |
| `chars` | integer | 否 | `0` | — |
| `skipped` | boolean | 否 | `false` | — |
| `reason` | string \| null | 否 | — | — |

<a id="schema-EventIngest"></a>
### EventIngest

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `source_type` | string | 是 | — | 枚举：`NEWS` / `SEARCH` / `SOCIAL` / `RSS` / `API` / `MANUAL` / `OTHER` |
| `external_id` | string | 是 | — | 长度：1–255 |
| `title` | string | 是 | — | 长度：1–∞ |
| `summary` | string \| null | 否 | — | — |
| `url` | string \| null | 否 | — | — |
| `source_published_at` | string \| null | 否 | — | — |
| `raw_payload` | object \| null | 否 | — | — |
| `source_platform` | string \| null | 否 | — | — |
| `source_kind` | string \| null | 否 | — | — |
| `feed_kind` | string \| null | 否 | — | — |

<a id="schema-EventIngestResult"></a>
### EventIngestResult

created=false 表示命中幂等键，更新了已有记录而不是新建。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `created` | boolean | 是 | — | — |
| `event` | [EventOut](#schema-EventOut) | 是 | — | — |

<a id="schema-EventOut"></a>
### EventOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `source_type` | string | 是 | — | — |
| `external_id` | string | 是 | — | — |
| `title` | string | 是 | — | — |
| `summary` | string \| null | 是 | — | — |
| `url` | string \| null | 是 | — | — |
| `source_published_at` | string \| null | 是 | — | — |
| `discovered_at` | string | 是 | — | 格式：date-time |
| `rss_source_id` | string \| null | 否 | — | — |
| `source_platform` | string \| null | 否 | — | — |
| `source_kind` | string \| null | 否 | — | — |
| `fetch_status` | string | 否 | `"SUMMARY_ONLY"` | — |

<a id="schema-EvidenceOut"></a>
### EvidenceOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `asset_id` | string | 是 | — | 格式：uuid |
| `asset_version` | integer | 是 | — | — |
| `quote` | string | 是 | — | — |
| `title` | string \| null | 否 | — | — |
| `source_type` | string | 否 | `"CONTENT"` | — |
| `url` | string \| null | 否 | — | — |

<a id="schema-FactCheckOut"></a>
### FactCheckOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `asset_id` | string | 是 | — | 格式：uuid |
| `version` | integer | 是 | — | — |
| `fact_check` | object \| null | 是 | — | — |

<a id="schema-ForgotPasswordRequest"></a>
### ForgotPasswordRequest

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `email` | string | 是 | — | 格式：email |

<a id="schema-GateFindingOut"></a>
### GateFindingOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `code` | string | 是 | — | — |
| `severity` | string | 是 | — | — |
| `detail` | string | 是 | — | — |

<a id="schema-GateOut"></a>
### GateOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `name` | string | 是 | — | — |
| `passed` | boolean | 是 | — | — |
| `blocking` | boolean | 是 | — | — |
| `repairable` | boolean | 是 | — | — |
| `summary` | string | 是 | — | — |
| `findings` | [GateFindingOut](#schema-GateFindingOut)[] | 否 | — | — |

<a id="schema-HTTPValidationError"></a>
### HTTPValidationError

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `detail` | [ValidationError](#schema-ValidationError)[] | 否 | — | — |

<a id="schema-HotSourceHealthOut"></a>
### HotSourceHealthOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `configured` | boolean | 是 | — | — |
| `base` | string | 是 | — | — |
| `presets` | [HotSourcePresetOut](#schema-HotSourcePresetOut)[] | 否 | — | — |

<a id="schema-HotSourcePresetOut"></a>
### HotSourcePresetOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `key` | string | 是 | — | — |
| `name` | string | 是 | — | — |
| `platform` | string | 是 | — | — |
| `url` | string | 是 | — | — |
| `feed_kind` | string | 否 | `"HOT_LIST"` | 枚举：`ARTICLE` / `HOT_LIST` |
| `reachable` | boolean \| null | 否 | — | — |
| `http_status` | integer \| null | 否 | — | — |
| `error` | string \| null | 否 | — | — |

<a id="schema-HotSourceProvisionOut"></a>
### HotSourceProvisionOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `created` | integer | 是 | — | — |
| `sources` | [RssSourceOut](#schema-RssSourceOut)[] | 否 | — | — |
| `failed` | integer | 否 | `0` | — |

<a id="schema-HotTopicOut"></a>
### HotTopicOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `event_id` | string | 是 | — | 格式：uuid |
| `title` | string | 是 | — | — |
| `summary` | string \| null | 是 | — | — |
| `url` | string \| null | 是 | — | — |
| `source_published_at` | string \| null | 是 | — | — |
| `discovered_at` | string | 是 | — | 格式：date-time |
| `source_type` | string \| null | 否 | — | — |
| `source_kind` | string \| null | 否 | — | — |
| `freshness_score` | number | 是 | — | — |
| `asset_match_score` | number | 是 | — | — |
| `profile_match_score` | number | 否 | `0.0` | — |
| `strategy_match_score` | number | 否 | `0.0` | — |
| `style_match_score` | number | 否 | `0.0` | — |
| `personal_fit_score` | number | 否 | `0.0` | — |
| `final_score` | number | 是 | — | — |
| `suitable` | boolean | 是 | — | — |
| `fit_reason` | string | 是 | — | — |
| `matched_asset_ids` | string[] | 否 | — | — |
| `matched_terms` | string[] | 否 | — | — |
| `match_reasons` | string[] | 否 | — | — |
| `context_missing` | boolean | 否 | `false` | — |

<a id="schema-HotlistBoardOut"></a>
### HotlistBoardOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `platform` | string | 是 | — | — |
| `name` | string | 是 | — | — |
| `category` | string | 是 | — | — |
| `updated_at` | string \| null | 否 | — | — |
| `items` | [HotlistItemOut](#schema-HotlistItemOut)[] | 是 | — | — |

<a id="schema-HotlistItemOut"></a>
### HotlistItemOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | — |
| `rank` | integer | 是 | — | — |
| `title` | string | 是 | — | — |
| `url` | string | 是 | — | — |
| `heat` | integer \| null | 否 | — | — |
| `heat_text` | string \| null | 否 | — | — |
| `is_new` | boolean | 否 | `false` | — |
| `prev_rank` | integer \| null | 否 | — | — |
| `published_at` | string \| null | 否 | — | — |

<a id="schema-HotlistPlatformOut"></a>
### HotlistPlatformOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `platform` | string | 是 | — | — |
| `name` | string | 是 | — | — |
| `category` | string | 是 | — | — |
| `enabled` | boolean | 是 | — | — |
| `item_count` | integer | 否 | `0` | — |
| `status` | string | 是 | — | — |
| `updated_at` | string \| null | 否 | — | — |
| `last_error` | string \| null | 否 | — | — |

<a id="schema-HotlistResearchOut"></a>
### HotlistResearchOut

把一条热榜推进调研后的回执。 ``created`` 表示这条事件是不是第一次进入该 workspace —— 重复点按钮 会复用同一条 ``external_events`` 与同一个任务（dedup_key）。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `event_id` | string | 是 | — | — |
| `task_id` | string | 是 | — | — |
| `created` | boolean | 是 | — | — |

<a id="schema-IdeaEvidenceOut"></a>
### IdeaEvidenceOut

一条创意的引用。``signal_id`` 让界面能跳到那条信号，``title`` 是现查的。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `signal_id` | string | 是 | — | 格式：uuid |
| `asset_id` | string | 是 | — | 格式：uuid |
| `asset_version` | integer | 是 | — | — |
| `quote` | string | 是 | — | — |
| `title` | string \| null | 否 | — | — |
| `source_type` | string | 否 | `"CONTENT"` | — |
| `url` | string \| null | 否 | — | — |

<a id="schema-IdeaOut"></a>
### IdeaOut

一条创意下注。13 个内容字段里 ``asset_gap`` 可以为空（材料够写时）。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `session_id` | string | 是 | — | 格式：uuid |
| `idea_type` | string | 是 | — | — |
| `rank` | integer | 是 | — | — |
| `title` | string | 是 | — | — |
| `one_liner` | string | 是 | — | — |
| `thesis` | string | 是 | — | — |
| `angle` | string | 是 | — | — |
| `why_now` | string | 是 | — | — |
| `why_you` | string | 是 | — | — |
| `audience` | string | 是 | — | — |
| `format` | string | 是 | — | — |
| `evidence_refs` | [IdeaEvidenceOut](#schema-IdeaEvidenceOut)[] | 是 | — | — |
| `source_asset_ids` | string[] | 是 | — | — |
| `asset_gap` | object \| null | 是 | — | — |
| `differentiation` | string | 是 | — | — |
| `risk` | string | 是 | — | — |
| `first_step` | string | 是 | — | — |
| `fit_score` | integer | 是 | — | — |
| `novelty_score` | integer | 是 | — | — |
| `risk_score` | integer | 是 | — | — |
| `effort_score` | integer | 是 | — | — |
| `basis` | object | 是 | — | — |
| `status` | string | 是 | — | — |
| `created_at` | string | 是 | — | 格式：date-time |

<a id="schema-IdeaReject"></a>
### IdeaReject

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `reason_code` | string | 是 | — | 枚举：`NOT_MY_ANGLE` / `TOO_GENERIC` / `NO_EVIDENCE` / `ALREADY_WRITTEN` / `NOT_TIMELY` / `TOO_HARD` / `OTHER` |
| `reason_text` | string \| null | 否 | — | — |

<a id="schema-IdeaUpdate"></a>
### IdeaUpdate

编辑创意。只允许改内容字段，不允许改 status/rank/分数。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `title` | string \| null | 否 | — | — |
| `one_liner` | string \| null | 否 | — | — |
| `thesis` | string \| null | 否 | — | — |
| `angle` | string \| null | 否 | — | — |
| `why_now` | string \| null | 否 | — | — |
| `why_you` | string \| null | 否 | — | — |
| `audience` | string \| null | 否 | — | — |
| `format` | string \| null | 否 | — | — |
| `differentiation` | string \| null | 否 | — | — |
| `risk` | string \| null | 否 | — | — |
| `first_step` | string \| null | 否 | — | — |
| `asset_gap` | string \| null | 否 | — | — |

<a id="schema-IllustrationCandidateOut"></a>
### IllustrationCandidateOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `media_asset_id` | string | 是 | — | 格式：uuid |
| `source_type` | string | 是 | — | — |
| `score` | number | 是 | — | — |
| `reason` | string | 是 | — | — |
| `rank` | integer | 是 | — | — |
| `status` | string | 是 | — | — |
| `vision_score` | number \| null | 否 | — | — |
| `vision_reason` | string \| null | 否 | — | — |
| `media` | [MediaAssetOut](#schema-MediaAssetOut) | 是 | — | — |

<a id="schema-IllustrationListOut"></a>
### IllustrationListOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `content_id` | string | 是 | — | 格式：uuid |
| `version_number` | integer | 是 | — | — |
| `version_id` | string | 是 | — | 格式：uuid |
| `plan_id` | string \| null | 否 | — | — |
| `slots` | [IllustrationSlotOut](#schema-IllustrationSlotOut)[] | 否 | — | — |

<a id="schema-IllustrationRunIn"></a>
### IllustrationRunIn

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `version_number` | integer \| null | 否 | — | — |
| `max_inline` | integer | 否 | `3` | 取值：2.0–4.0 |
| `style_key` | string | 否 | `"editorial_film"` | 长度：0–60 |
| `source_preference` | string | 否 | `"AUTO"` | 枚举：`AUTO` / `LIBRARY_ONLY` / `WEB_ONLY` / `NO_AI` / `AI_ONLY` |
| `auto_attach` | boolean | 否 | `true` | — |
| `force` | boolean | 否 | `false` | — |

<a id="schema-IllustrationSelectOut"></a>
### IllustrationSelectOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `slot_id` | string | 是 | — | 格式：uuid |
| `candidate_id` | string | 是 | — | 格式：uuid |
| `status` | string | 是 | — | — |

<a id="schema-IllustrationSlotOut"></a>
### IllustrationSlotOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `content_id` | string | 是 | — | 格式：uuid |
| `content_version_id` | string | 是 | — | 格式：uuid |
| `slot_key` | string | 是 | — | — |
| `role` | string | 是 | — | — |
| `anchor_segment_index` | integer \| null | 否 | — | — |
| `anchor_segment_hash` | string \| null | 否 | — | — |
| `anchor_text` | string \| null | 否 | — | — |
| `purpose` | string | 是 | — | — |
| `search_brief` | string | 否 | `""` | — |
| `visual_brief` | string | 是 | — | — |
| `search_queries` | string[] | 否 | — | — |
| `source_preference` | string | 是 | — | — |
| `style_key` | string | 是 | — | — |
| `aspect_ratio` | string | 是 | — | — |
| `status` | string | 是 | — | — |
| `selected_candidate_id` | string \| null | 否 | — | — |
| `candidates` | [IllustrationCandidateOut](#schema-IllustrationCandidateOut)[] | 否 | — | — |

<a id="schema-IllustrationSlotPatch"></a>
### IllustrationSlotPatch

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `purpose` | string \| null | 否 | — | — |
| `search_brief` | string \| null | 否 | — | — |
| `visual_brief` | string \| null | 否 | — | — |
| `search_queries` | string[] \| null | 否 | — | — |
| `source_preference` | string \| null | 否 | — | — |
| `aspect_ratio` | string \| null | 否 | — | — |
| `anchor_segment_index` | integer \| null | 否 | — | — |
| `anchor_segment_hash` | string \| null | 否 | — | — |
| `status` | string \| null | 否 | — | — |
| `sort_order` | integer \| null | 否 | — | — |

<a id="schema-InviteAcceptedOut"></a>
### InviteAcceptedOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `workspace_id` | string | 是 | — | 格式：uuid |
| `role` | string | 是 | — | — |
| `outcome` | string | 是 | — | — |

<a id="schema-InviteCreate"></a>
### InviteCreate

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `email` | string | 是 | — | 格式：email |
| `role` | string | 否 | `"EDITOR"` | 枚举：`ADMIN` / `EDITOR` / `VIEWER` |

<a id="schema-InviteCreatedOut"></a>
### InviteCreatedOut

创建邀请时**只返回这一次**明文链接。 库里存的是 token 的 SHA-256，列表接口拿不到 token —— 这是刻意的： 邀请链接等价于「一次性加入凭据」，能重新读出来就意味着任何能看列表的人 都能替别人加入。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `invite` | [InviteOut](#schema-InviteOut) | 是 | — | — |
| `link` | string | 是 | — | — |

<a id="schema-InviteOut"></a>
### InviteOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `email` | string | 是 | — | — |
| `role` | string | 是 | — | — |
| `created_at` | string | 是 | — | 格式：date-time |
| `expires_at` | string | 是 | — | 格式：date-time |

<a id="schema-ItemBrief"></a>
### ItemBrief

列表条目：正文只给开头，够认出是哪一段就行。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `asset_id` | string \| null | 是 | — | — |
| `source_asset_id` | string \| null | 是 | — | — |
| `kind` | string | 是 | — | 枚举：`EXPERIENCE` / `KNOWLEDGE` / `OPINION` / `CASE` / `PRODUCT` / `BRAND` |
| `library` | string | 是 | — | 枚举：`INBOX` / `OPINION` / `MATERIAL` / `FACT` |
| `pillar_id` | string \| null | 是 | — | — |
| `granularity` | string | 是 | — | 枚举：`ATOM` / `PASSAGE` / `DOCUMENT` |
| `origin` | string | 是 | — | 枚举：`UPLOAD` / `CONTENT` / `API` / `MANUAL` / `RETRO` |
| `title` | string \| null | 是 | — | — |
| `excerpt` | string | 是 | — | — |
| `char_count` | integer | 是 | — | — |
| `confirmed_by_user` | boolean | 是 | — | — |
| `visibility` | string | 是 | — | 枚举：`PRIVATE` / `WORKSPACE` / `PUBLIC` |
| `created_at` | string | 是 | — | 格式：date-time |

<a id="schema-ItemOut"></a>
### ItemOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `asset_id` | string \| null | 是 | — | — |
| `source_asset_id` | string \| null | 是 | — | — |
| `source_version_number` | integer \| null | 是 | — | — |
| `kind` | string | 是 | — | 枚举：`EXPERIENCE` / `KNOWLEDGE` / `OPINION` / `CASE` / `PRODUCT` / `BRAND` |
| `library` | string | 是 | — | 枚举：`INBOX` / `OPINION` / `MATERIAL` / `FACT` |
| `pillar_id` | string \| null | 是 | — | — |
| `granularity` | string | 是 | — | 枚举：`ATOM` / `PASSAGE` / `DOCUMENT` |
| `origin` | string | 是 | — | 枚举：`UPLOAD` / `CONTENT` / `API` / `MANUAL` / `RETRO` |
| `title` | string \| null | 是 | — | — |
| `body` | string | 是 | — | — |
| `evidence_quote` | string \| null | 是 | — | — |
| `confidence` | number | 是 | — | — |
| `confirmed_by_user` | boolean | 是 | — | — |
| `visibility` | string | 是 | — | 枚举：`PRIVATE` / `WORKSPACE` / `PUBLIC` |
| `source_grade` | string \| null | 是 | — | — |
| `source_rank` | integer \| null | 是 | — | — |
| `rights` | string | 是 | — | 枚举：`OWNED` / `LICENSED` / `PUBLIC_DOMAIN` / `UNKNOWN` |
| `created_at` | string | 是 | — | 格式：date-time |
| `updated_at` | string | 是 | — | 格式：date-time |

<a id="schema-ItemTopicRef"></a>
### ItemTopicRef

一条知识被哪些选题引用。反查用，不需要正文。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `topic_id` | string | 是 | — | 格式：uuid |
| `topic_title` | string | 是 | — | — |
| `relation` | string | 是 | — | 枚举：`SUPPORTS` / `CONTRASTS` / `CONTEXT` / `SOURCE` |
| `state` | string | 是 | — | 枚举：`PENDING` / `CONFIRMED` / `REJECTED` |
| `note` | string \| null | 否 | — | — |
| `created_at` | string | 是 | — | 格式：date-time |

<a id="schema-ItemUpdate"></a>
### ItemUpdate

人工校对。 ``body`` 也允许改：解析出来的错字（尤其是 PDF 的断行）只有人能修。 改完不重新切块 —— 切块是 W4 的事，这里只保证「知识是对的」。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `kind` | string \| null | 否 | — | — |
| `title` | string \| null | 否 | — | — |
| `body` | string \| null | 否 | — | — |
| `visibility` | string \| null | 否 | — | — |
| `library` | string \| null | 否 | — | — |
| `pillar_id` | string \| null | 否 | — | — |
| `granularity` | string \| null | 否 | — | — |
| `source_grade` | string \| null | 否 | — | — |
| `rights` | string \| null | 否 | — | — |
| `confirmed` | boolean \| null | 否 | — | — |

<a id="schema-JudgeResult"></a>
### JudgeResult

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `judged` | integer | 是 | — | — |
| `topic` | integer | 是 | — | — |
| `material` | integer | 是 | — | — |
| `none` | integer | 是 | — | — |

<a id="schema-KnowledgeTemplateCreate"></a>
### KnowledgeTemplateCreate

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `name` | string | 是 | — | 长度：1–120 |
| `template_kind` | string | 否 | `"OPENING"` | 枚举：`OPENING` / `ARGUMENT` / `LIST` / `STORY` / `CONTRAST` / `RETRO` |
| `skeleton` | string | 是 | — | 长度：1–8000 |
| `variables` | any[] | 否 | — | — |
| `example_content_id` | string \| null | 否 | — | — |

<a id="schema-KnowledgeTemplateOut"></a>
### KnowledgeTemplateOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `name` | string | 是 | — | — |
| `template_kind` | string | 是 | — | 枚举：`OPENING` / `ARGUMENT` / `LIST` / `STORY` / `CONTRAST` / `RETRO` |
| `skeleton` | string | 是 | — | — |
| `variables` | any[] | 否 | — | — |
| `example_content_id` | string \| null | 否 | — | — |
| `use_count` | integer | 是 | — | — |
| `status` | string | 是 | — | 枚举：`ACTIVE` / `ARCHIVED` |
| `created_at` | string | 是 | — | 格式：date-time |
| `updated_at` | string | 是 | — | 格式：date-time |

<a id="schema-KnowledgeTemplateUpdate"></a>
### KnowledgeTemplateUpdate

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `name` | string \| null | 否 | — | — |
| `template_kind` | string \| null | 否 | — | — |
| `skeleton` | string \| null | 否 | — | — |
| `variables` | any[] \| null | 否 | — | — |
| `example_content_id` | string \| null | 否 | — | — |
| `status` | string \| null | 否 | — | — |

<a id="schema-LeadOut"></a>
### LeadOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `event_id` | string | 是 | — | 格式：uuid |
| `title` | string | 是 | — | — |
| `url` | string \| null | 是 | — | — |
| `summary` | string \| null | 是 | — | — |
| `source_names` | string[] | 是 | — | — |
| `source_count` | integer | 是 | — | — |
| `published_at` | string \| null | 是 | — | — |
| `heat` | number | 是 | — | — |
| `social` | number | 是 | — | — |
| `profile_match_score` | number | 否 | `0.0` | — |
| `strategy_match_score` | number | 否 | `0.0` | — |
| `asset_match_score` | number | 否 | `0.0` | — |
| `style_match_score` | number | 否 | `0.0` | — |
| `match_reasons` | string[] | 否 | `[]` | — |
| `context_missing` | boolean | 否 | `false` | — |
| `verdict` | [LeadVerdictOut](#schema-LeadVerdictOut) \| null | 否 | — | — |
| `researching_topic_id` | string \| null | 否 | — | — |

<a id="schema-LeadVerdictOut"></a>
### LeadVerdictOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `event_id` | string | 是 | — | 格式：uuid |
| `tier` | string | 是 | — | 枚举：`topic` / `material` / `none` |
| `kind` | string \| null | 否 | — | — |
| `status` | string | 否 | `"NEW"` | 枚举：`NEW` / `SAVED` / `RESEARCHING` / `TOPIC` / `IGNORED` |
| `clue_index` | integer | 否 | `0` | — |
| `pillar_id` | string \| null | 是 | — | — |
| `pillar_name` | string \| null | 是 | — | — |
| `headline` | string \| null | 是 | — | — |
| `angle` | string \| null | 是 | — | — |
| `evidence` | string \| null | 是 | — | — |
| `evidence_field` | string \| null | 是 | — | — |
| `confidence` | number | 是 | — | — |
| `reason` | string \| null | 是 | — | — |

<a id="schema-LeadVerdictStatusUpdate"></a>
### LeadVerdictStatusUpdate

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `status` | string | 是 | — | 枚举：`NEW` / `SAVED` / `RESEARCHING` / `TOPIC` / `IGNORED` |

<a id="schema-LoginRequest"></a>
### LoginRequest

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `email` | string | 是 | — | 格式：email |
| `password` | string | 是 | — | 长度：1–200 |
| `remember` | boolean | 否 | `false` | — |

<a id="schema-MeOut"></a>
### MeOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `user` | [UserOut](#schema-UserOut) | 是 | — | — |
| `workspaces` | [WorkspaceMembership](#schema-WorkspaceMembership)[] | 是 | — | — |

<a id="schema-MediaAssetOut"></a>
### MediaAssetOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `provider` | string | 是 | — | — |
| `source_type` | string | 是 | — | — |
| `source_domain` | string \| null | 否 | — | — |
| `source_page_url` | string \| null | 否 | — | — |
| `author` | string \| null | 否 | — | — |
| `license_type` | string | 是 | — | — |
| `license_url` | string \| null | 否 | — | — |
| `attribution_text` | string \| null | 否 | — | — |
| `caption` | string \| null | 否 | — | — |
| `alt_text` | string \| null | 否 | — | — |
| `tags` | string[] | 否 | — | — |
| `width` | integer | 是 | — | — |
| `height` | integer | 是 | — | — |
| `ai_generated` | boolean | 是 | — | — |
| `created_at` | string | 是 | — | 格式：date-time |
| `url` | string \| null | 否 | — | — |
| `thumb_url` | string \| null | 否 | — | — |

<a id="schema-MediaUploadCommitOut"></a>
### MediaUploadCommitOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `asset` | [MediaAssetOut](#schema-MediaAssetOut) | 是 | — | — |
| `duplicate` | boolean | 否 | `false` | — |

<a id="schema-MediaUploadPresignIn"></a>
### MediaUploadPresignIn

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `filename` | string | 是 | — | 长度：1–255 |
| `content_type` | string | 否 | `"image/jpeg"` | 长度：0–100 |
| `size_bytes` | integer | 是 | — | 取值：−∞–20971520.0 |

<a id="schema-MediaUploadPresignOut"></a>
### MediaUploadPresignOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `media_id` | string | 是 | — | 格式：uuid |
| `storage_key` | string | 是 | — | — |
| `upload_url` | string | 是 | — | — |
| `expires_in` | integer | 是 | — | — |

<a id="schema-MemberOut"></a>
### MemberOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `user_id` | string | 是 | — | 格式：uuid |
| `email` | string | 是 | — | — |
| `display_name` | string | 是 | — | — |
| `avatar_url` | string \| null | 否 | — | — |
| `role` | string | 是 | — | — |
| `joined_at` | string | 是 | — | 格式：date-time |

<a id="schema-MemberRoleUpdate"></a>
### MemberRoleUpdate

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `role` | string | 是 | — | 枚举：`ADMIN` / `EDITOR` / `VIEWER` |

<a id="schema-MemoryCreate"></a>
### MemoryCreate

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `scope` | string | 否 | `"USER"` | 枚举：`USER` / `WORKSPACE` |
| `kind` | string | 否 | `"FACT"` | 枚举：`FACT` / `PREFERENCE` / `DECISION` / `GOAL` / `ENTITY` / `RELATION` |
| `title` | string | 是 | — | 长度：1–200 |
| `content` | string | 是 | — | 长度：1–8000 |
| `entities` | any[] | 否 | — | — |
| `importance` | integer | 否 | `3` | 取值：1.0–5.0 |
| `confidence` | number | 否 | `0.8` | 取值：0.0–1.0 |
| `source_event_ids` | string[] | 否 | — | — |

<a id="schema-MemoryFeedbackIn"></a>
### MemoryFeedbackIn

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `useful` | boolean | 是 | — | — |

<a id="schema-MemoryHit"></a>
### MemoryHit

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `memory` | [MemoryOut](#schema-MemoryOut) | 是 | — | — |
| `score` | number | 是 | — | — |
| `match_path` | string | 是 | — | — |

<a id="schema-MemoryOut"></a>
### MemoryOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `scope` | string | 是 | — | — |
| `kind` | string | 是 | — | — |
| `title` | string | 是 | — | — |
| `content` | string | 是 | — | — |
| `entities` | any[] | 否 | — | — |
| `valid_from` | string | 是 | — | 格式：date-time |
| `valid_to` | string \| null | 否 | — | — |
| `superseded_by` | string \| null | 否 | — | — |
| `confidence` | number | 是 | — | — |
| `importance` | integer | 是 | — | — |
| `source_event_ids` | string[] | 否 | — | — |
| `status` | string | 是 | — | — |
| `use_count` | integer | 是 | — | — |
| `last_used_at` | string \| null | 否 | — | — |
| `created_at` | string | 是 | — | 格式：date-time |

<a id="schema-MemorySearchIn"></a>
### MemorySearchIn

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `query` | string | 是 | — | 长度：1–500 |
| `kinds` | string[] | 否 | — | — |
| `scope` | string \| null | 否 | — | — |
| `limit` | integer | 否 | `8` | 取值：1.0–30.0 |

<a id="schema-MemoryUpdate"></a>
### MemoryUpdate

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `title` | string \| null | 否 | — | — |
| `content` | string \| null | 否 | — | — |
| `importance` | integer \| null | 否 | — | — |
| `confidence` | number \| null | 否 | — | — |

<a id="schema-MessageCreate"></a>
### MessageCreate

发一句话。同步返回助手回复 —— 对话延迟敏感，不走队列。 ``segment_index`` 有值 = 用户是在正文里点中了某一段才说这句话的。 这时服务端不再去解析「第几段」的自然语言：前端已经把切分坐标和那一版的 hash 给准了，用它更不容易错位。不带就是普通一句话，由意图识别决定是 聊天还是整篇改写。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `content` | string | 是 | — | 长度：1–4000 |
| `segment_index` | integer \| null | 否 | — | — |
| `segment_hash` | string \| null | 否 | — | — |
| `base_version` | integer \| null | 否 | — | — |

<a id="schema-MessageOut"></a>
### MessageOut

一条消息。 ``metadata`` 是唯一的扩展位：``kind=BRIEF`` 时是 ``{"brief": {...}}``， ``kind=SEGMENT`` 时是 ``{"segment_index": 3, "task_id": "...", "content_id": "..."}``。 不给每种 kind 一个子模型：前端按 kind 分支渲染，后端不该为展示细节定契约。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `role` | string | 是 | — | — |
| `kind` | string | 是 | — | — |
| `content` | string | 是 | — | — |
| `metadata` | object | 是 | — | — |
| `task_id` | string \| null | 是 | — | — |
| `created_at` | string | 是 | — | 格式：date-time |

<a id="schema-MetricsRecord"></a>
### MetricsRecord

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `age_bucket` | string | 是 | — | 枚举：`1H` / `6H` / `24H` / `7D` / `30D` |
| `views` | integer | 否 | `0` | 取值：0.0–+∞ |
| `likes` | integer | 否 | `0` | 取值：0.0–+∞ |
| `comments` | integer | 否 | `0` | 取值：0.0–+∞ |
| `shares` | integer | 否 | `0` | 取值：0.0–+∞ |
| `saves` | integer | 否 | `0` | 取值：0.0–+∞ |
| `followers_gained` | integer | 否 | `0` | — |
| `watch_time_ms` | integer | 否 | `0` | 取值：0.0–+∞ |
| `completion_rate` | number \| null | 否 | — | — |
| `raw_metrics` | object | 否 | — | — |

<a id="schema-ModelConnectionCheckOut"></a>
### ModelConnectionCheckOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `capability` | string | 是 | — | — |
| `model` | string | 是 | — | — |
| `ok` | boolean | 是 | — | — |
| `latency_ms` | integer | 是 | — | — |
| `error_code` | string \| null | 否 | — | — |
| `message` | string \| null | 否 | — | — |

<a id="schema-ModelConnectionCreate"></a>
### ModelConnectionCreate

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `name` | string | 是 | — | 长度：1–80 |
| `provider` | string | 是 | — | 长度：1–40 |
| `base_url` | string \| null | 否 | — | — |
| `api_key` | string | 是 | — | 长度：1–4096 |
| `capabilities` | string[] | 否 | — | — |
| `chat_model` | string \| null | 否 | — | — |
| `embedding_model` | string \| null | 否 | — | — |
| `fast_model` | string \| null | 否 | — | — |
| `smart_model` | string \| null | 否 | — | — |
| `embedding_dim` | integer \| null | 否 | `1024` | — |
| `input_price_per_1k` | number \| string | 否 | `"0"` | — |
| `output_price_per_1k` | number \| string | 否 | `"0"` | — |
| `max_output_tokens` | integer | 否 | `8192` | 取值：1.0–1000000.0 |
| `is_default` | boolean | 否 | `false` | — |

<a id="schema-ModelConnectionOut"></a>
### ModelConnectionOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `owner_type` | string | 是 | — | — |
| `workspace_id` | string \| null | 是 | — | — |
| `name` | string | 是 | — | — |
| `provider` | string | 是 | — | — |
| `base_url` | string | 是 | — | — |
| `key_last4` | string | 是 | — | — |
| `has_api_key` | boolean | 否 | `true` | — |
| `capabilities` | string[] | 是 | — | — |
| `chat_model` | string \| null | 是 | — | — |
| `embedding_model` | string \| null | 是 | — | — |
| `fast_model` | string \| null | 是 | — | — |
| `smart_model` | string \| null | 是 | — | — |
| `embedding_dim` | integer \| null | 是 | — | — |
| `input_price_per_1k` | string | 是 | — | — |
| `output_price_per_1k` | string | 是 | — | — |
| `max_output_tokens` | integer | 是 | — | — |
| `is_default` | boolean | 是 | — | — |
| `status` | string | 是 | — | — |
| `last_tested_at` | string \| null | 是 | — | — |
| `last_test_ok` | boolean \| null | 是 | — | — |
| `last_test_error` | string \| null | 是 | — | — |
| `created_at` | string | 是 | — | 格式：date-time |
| `updated_at` | string | 是 | — | 格式：date-time |

<a id="schema-ModelConnectionTestOut"></a>
### ModelConnectionTestOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `ok` | boolean | 是 | — | — |
| `checks` | [ModelConnectionCheckOut](#schema-ModelConnectionCheckOut)[] | 是 | — | — |
| `error_code` | string \| null | 否 | — | — |
| `message` | string \| null | 否 | — | — |

<a id="schema-ModelConnectionTestRequest"></a>
### ModelConnectionTestRequest

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `capability` | string \| null | 否 | — | — |
| `model` | string \| null | 否 | — | — |

<a id="schema-ModelConnectionUpdate"></a>
### ModelConnectionUpdate

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `name` | string \| null | 否 | — | — |
| `provider` | string \| null | 否 | — | — |
| `base_url` | string \| null | 否 | — | — |
| `api_key` | string \| null | 否 | — | — |
| `capabilities` | string[] \| null | 否 | — | — |
| `chat_model` | string \| null | 否 | — | — |
| `embedding_model` | string \| null | 否 | — | — |
| `fast_model` | string \| null | 否 | — | — |
| `smart_model` | string \| null | 否 | — | — |
| `embedding_dim` | integer \| null | 否 | — | — |
| `input_price_per_1k` | number \| string \| null | 否 | — | — |
| `output_price_per_1k` | number \| string \| null | 否 | — | — |
| `max_output_tokens` | integer \| null | 否 | — | — |
| `is_default` | boolean \| null | 否 | — | — |
| `status` | string \| null | 否 | — | — |

<a id="schema-OAuthDesktopExchangeRequest"></a>
### OAuthDesktopExchangeRequest

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `ticket` | string | 是 | — | 长度：20–200 |

<a id="schema-OAuthDesktopStartOut"></a>
### OAuthDesktopStartOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `authorize_url` | string | 是 | — | — |

<a id="schema-OAuthDesktopStartRequest"></a>
### OAuthDesktopStartRequest

桌面端一次性回环地址，只允许 127.0.0.1。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `redirect_uri` | string | 是 | — | 长度：1–300 |

<a id="schema-OpenApprovalOut"></a>
### OpenApprovalOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `content_id` | string | 是 | — | 格式：uuid |
| `stage` | string | 是 | — | — |
| `created_at` | string | 是 | — | 格式：date-time |

<a id="schema-OpenTaskOut"></a>
### OpenTaskOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `task_type` | string | 是 | — | — |
| `status` | string | 是 | — | — |
| `created_at` | string | 是 | — | 格式：date-time |
| `error` | object \| null | 否 | — | — |

<a id="schema-OpinionAnalysisOut"></a>
### OpinionAnalysisOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `asset_ids` | string[] | 是 | — | — |
| `clusters` | [OpinionClusterOut](#schema-OpinionClusterOut)[] | 是 | — | — |
| `changes` | [OpinionChangeOut](#schema-OpinionChangeOut)[] | 是 | — | — |
| `points` | [OpinionPointRef](#schema-OpinionPointRef)[] | 是 | — | — |
| `warnings` | string[] | 否 | — | — |
| `skill_run_id` | string \| null | 否 | — | — |
| `created_at` | string | 是 | — | 格式：date-time |

<a id="schema-OpinionChangeOut"></a>
### OpinionChangeOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `cluster_key` | string | 是 | — | — |
| `change_type` | string | 是 | — | 枚举：`SHIFT` / `REVERSAL` / `REFINEMENT` |
| `reason` | string | 是 | — | — |
| `before` | [OpinionPointRef](#schema-OpinionPointRef) | 是 | — | — |
| `after` | [OpinionPointRef](#schema-OpinionPointRef) | 是 | — | — |

<a id="schema-OpinionClusterOut"></a>
### OpinionClusterOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `cluster_key` | string | 是 | — | — |
| `label` | string | 是 | — | — |
| `summary` | string | 是 | — | — |
| `point_count` | integer | 是 | — | — |
| `first_seen_at` | string | 是 | — | 格式：date-time |
| `last_seen_at` | string | 是 | — | 格式：date-time |
| `current_statement` | string | 是 | — | — |
| `trend` | string | 是 | — | 枚举：`STABLE` / `SHIFT` / `REVERSAL` / `REFINEMENT` |

<a id="schema-OpinionPointOut"></a>
### OpinionPointOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `content_id` | string | 是 | — | 格式：uuid |
| `title` | string | 是 | — | — |
| `observed_at` | string | 是 | — | 格式：date-time |
| `statement` | string | 是 | — | — |
| `quote` | string | 是 | — | — |

<a id="schema-OpinionPointRef"></a>
### OpinionPointRef

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `content_id` | string | 是 | — | 格式：uuid |
| `title` | string | 是 | — | — |
| `observed_at` | string | 是 | — | 格式：date-time |
| `statement` | string | 是 | — | — |
| `quote` | string | 是 | — | — |

<a id="schema-Page_EventOut_"></a>
### Page_EventOut_

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `items` | [EventOut](#schema-EventOut)[] | 是 | — | — |
| `next_cursor` | string \| null | 否 | — | — |

<a id="schema-Page_RssRunOut_"></a>
### Page_RssRunOut_

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `items` | [RssRunOut](#schema-RssRunOut)[] | 是 | — | — |
| `next_cursor` | string \| null | 否 | — | — |

<a id="schema-PerformanceSnapshotOut"></a>
### PerformanceSnapshotOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `publication_id` | string | 是 | — | 格式：uuid |
| `age_bucket` | string | 是 | — | 枚举：`1H` / `6H` / `24H` / `7D` / `30D` |
| `captured_at` | string | 是 | — | 格式：date-time |
| `views` | integer | 是 | — | — |
| `likes` | integer | 是 | — | — |
| `comments` | integer | 是 | — | — |
| `shares` | integer | 是 | — | — |
| `saves` | integer | 是 | — | — |
| `followers_gained` | integer | 是 | — | — |
| `watch_time_ms` | integer | 是 | — | — |
| `completion_rate` | number \| null | 否 | — | — |
| `engagement_rate` | number \| null | 否 | — | — |

<a id="schema-PermissionGrantIn"></a>
### PermissionGrantIn

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `subject_type` | string | 是 | — | 枚举：`USER` / `ROLE` |
| `user_id` | string \| null | 否 | — | — |
| `role` | string \| null | 否 | — | — |
| `capability` | string | 是 | — | 枚举：`READ` / `WRITE` / `MANAGE` |

<a id="schema-PermissionGrantOut"></a>
### PermissionGrantOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `subject_type` | string | 是 | — | 枚举：`USER` / `ROLE` |
| `user_id` | string \| null | 是 | — | — |
| `role` | string \| null | 是 | — | — |
| `capability` | string | 是 | — | 枚举：`READ` / `WRITE` / `MANAGE` |
| `display_name` | string \| null | 否 | — | — |

<a id="schema-PermissionsOut"></a>
### PermissionsOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `resource_type` | string | 是 | — | 枚举：`CONTENT` / `COLLECTION` |
| `resource_id` | string | 是 | — | 格式：uuid |
| `visibility` | string | 是 | — | 枚举：`PRIVATE` / `WORKSPACE` / `SHARED` |
| `effective_capabilities` | string[] | 是 | — | — |
| `grants` | [PermissionGrantOut](#schema-PermissionGrantOut)[] | 是 | — | — |

<a id="schema-PermissionsUpdate"></a>
### PermissionsUpdate

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `visibility` | string | 是 | — | 枚举：`PRIVATE` / `WORKSPACE` / `SHARED` |
| `grants` | [PermissionGrantIn](#schema-PermissionGrantIn)[] | 否 | — | — |

<a id="schema-PillarCreate"></a>
### PillarCreate

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `name` | string | 是 | — | 长度：1–60 |
| `description` | string \| null | 否 | — | — |
| `weight` | number \| string | 否 | `"0.25"` | — |

<a id="schema-PillarOut"></a>
### PillarOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `name` | string | 是 | — | — |
| `description` | string \| null | 是 | — | — |
| `weight` | string | 是 | — | — |
| `status` | string | 是 | — | 枚举：`ACTIVE` / `ARCHIVED` |
| `created_at` | string | 是 | — | 格式：date-time |

<a id="schema-PillarUpdate"></a>
### PillarUpdate

部分更新。归档走 ``status``，或者 ``DELETE`` 端点（它也只打这个标记）。 被选题引用过的支柱不能物理删除，否则 ``fit_reason`` 指到一个不存在的名字。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `name` | string \| null | 否 | — | — |
| `description` | string \| null | 否 | — | — |
| `weight` | number \| string \| null | 否 | — | — |
| `status` | string \| null | 否 | — | — |

<a id="schema-ProfileCreate"></a>
### ProfileCreate

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `display_name` | string | 是 | — | 长度：1–100 |
| `headline` | string \| null | 否 | — | — |
| `bio` | string \| null | 否 | — | — |
| `domain` | string \| null | 否 | — | — |
| `positioning` | string \| null | 否 | — | — |
| `differentiation` | string \| null | 否 | — | — |
| `target_audience` | string \| null | 否 | — | — |
| `audience_pain` | string \| null | 否 | — | — |
| `business_goal` | string \| null | 否 | — | — |
| `voice` | object | 否 | — | — |
| `change_summary` | string \| null | 否 | — | — |

<a id="schema-ProfileDeriveRequest"></a>
### ProfileDeriveRequest

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `asset_ids` | string[] \| null | 否 | — | — |
| `instruction` | string \| null | 否 | — | — |
| `change_summary` | string | 否 | `"从资产反推的草稿"` | 长度：1–200 |

<a id="schema-ProfileDetailOut"></a>
### ProfileDetailOut

``GET /ip-profiles/current`` 的响应：Profile + 在用支柱。 合并成一个响应不是为了少写代码，是为了让界面只有一个「加载点」—— 分成两个请求时，档案回来了、支柱还在路上，页面会先画出错的样子 （「还没有支柱」）再跳成对的，用户看到的是自己的数据闪了一下。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `display_name` | string | 是 | — | 长度：1–100 |
| `headline` | string \| null | 否 | — | — |
| `bio` | string \| null | 否 | — | — |
| `domain` | string \| null | 否 | — | — |
| `positioning` | string \| null | 否 | — | — |
| `differentiation` | string \| null | 否 | — | — |
| `target_audience` | string \| null | 否 | — | — |
| `audience_pain` | string \| null | 否 | — | — |
| `business_goal` | string \| null | 否 | — | — |
| `voice` | object | 否 | — | — |
| `id` | string | 是 | — | 格式：uuid |
| `workspace_id` | string | 是 | — | 格式：uuid |
| `current_version_number` | integer | 是 | — | — |
| `lock_version` | integer | 是 | — | — |
| `created_at` | string | 是 | — | 格式：date-time |
| `updated_at` | string | 是 | — | 格式：date-time |
| `current_version` | [ProfileVersionOut](#schema-ProfileVersionOut) | 是 | — | — |
| `evidence` | map<string, [ProfileEvidenceOut](#schema-ProfileEvidenceOut)[]> | 否 | — | — |
| `evidence_gaps` | string[] | 否 | — | — |
| `pillars` | [PillarOut](#schema-PillarOut)[] | 否 | — | — |

<a id="schema-ProfileEvidenceOut"></a>
### ProfileEvidenceOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `asset_id` | string | 是 | — | 格式：uuid |
| `asset_title` | string \| null | 否 | — | — |
| `quote` | string | 是 | — | — |
| `note` | string \| null | 否 | — | — |
| `observed_at` | string \| null | 否 | — | — |

<a id="schema-ProfileFields"></a>
### ProfileFields

可版本化的十个字段。 不含 ``id`` / ``workspace_id`` / 时间戳 / 指针：那些是「这一行是谁」， 不是「这个人是谁」，进快照会让版本之间产生无意义的差异。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `display_name` | string | 是 | — | 长度：1–100 |
| `headline` | string \| null | 否 | — | — |
| `bio` | string \| null | 否 | — | — |
| `domain` | string \| null | 否 | — | — |
| `positioning` | string \| null | 否 | — | — |
| `differentiation` | string \| null | 否 | — | — |
| `target_audience` | string \| null | 否 | — | — |
| `audience_pain` | string \| null | 否 | — | — |
| `business_goal` | string \| null | 否 | — | — |
| `voice` | object | 否 | — | — |

<a id="schema-ProfileOut"></a>
### ProfileOut

当前 Profile。字段取自**主表**（当前值的物化）， ``current_version`` 是那一版的快照。两者在同一事务里写入，正常不会分叉； 分叉了说明有代码绕过了 ``ip_profile_service`` 这个唯一写入口。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `display_name` | string | 是 | — | 长度：1–100 |
| `headline` | string \| null | 否 | — | — |
| `bio` | string \| null | 否 | — | — |
| `domain` | string \| null | 否 | — | — |
| `positioning` | string \| null | 否 | — | — |
| `differentiation` | string \| null | 否 | — | — |
| `target_audience` | string \| null | 否 | — | — |
| `audience_pain` | string \| null | 否 | — | — |
| `business_goal` | string \| null | 否 | — | — |
| `voice` | object | 否 | — | — |
| `id` | string | 是 | — | 格式：uuid |
| `workspace_id` | string | 是 | — | 格式：uuid |
| `current_version_number` | integer | 是 | — | — |
| `lock_version` | integer | 是 | — | — |
| `created_at` | string | 是 | — | 格式：date-time |
| `updated_at` | string | 是 | — | 格式：date-time |
| `current_version` | [ProfileVersionOut](#schema-ProfileVersionOut) | 是 | — | — |
| `evidence` | map<string, [ProfileEvidenceOut](#schema-ProfileEvidenceOut)[]> | 否 | — | — |
| `evidence_gaps` | string[] | 否 | — | — |

<a id="schema-ProfilePatch"></a>
### ProfilePatch

增量改。只传要改的字段，服务端与当前快照合并后写新版本。 ``change_summary`` 在这里是**必填**：增量改动最容易说不清为什么， 而它恰好是最常见的一种改法。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `display_name` | string \| null | 否 | — | — |
| `headline` | string \| null | 否 | — | — |
| `bio` | string \| null | 否 | — | — |
| `domain` | string \| null | 否 | — | — |
| `positioning` | string \| null | 否 | — | — |
| `differentiation` | string \| null | 否 | — | — |
| `target_audience` | string \| null | 否 | — | — |
| `audience_pain` | string \| null | 否 | — | — |
| `business_goal` | string \| null | 否 | — | — |
| `voice` | object \| null | 否 | — | — |
| `change_summary` | string | 是 | — | 长度：1–200 |

<a id="schema-ProfileVersionCreate"></a>
### ProfileVersionCreate

整体替换。给的是**完整**快照，不是增量。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `snapshot` | [ProfileFields](#schema-ProfileFields) | 是 | — | — |
| `evidence` | map<string, [ProfileEvidenceOut](#schema-ProfileEvidenceOut)[]> | 否 | — | — |
| `evidence_gaps` | string[] | 否 | — | — |
| `change_summary` | string | 是 | — | 长度：1–200 |

<a id="schema-ProfileVersionListOut"></a>
### ProfileVersionListOut

历史版本条目。``is_current`` 由服务端判定，不让前端拿指针自己比。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `version_number` | integer | 是 | — | — |
| `snapshot` | object | 是 | — | — |
| `evidence` | map<string, [ProfileEvidenceOut](#schema-ProfileEvidenceOut)[]> | 否 | — | — |
| `evidence_gaps` | string[] | 否 | — | — |
| `change_summary` | string \| null | 是 | — | — |
| `created_by` | string | 是 | — | 格式：uuid |
| `created_at` | string | 是 | — | 格式：date-time |
| `is_current` | boolean | 是 | — | — |

<a id="schema-ProfileVersionOut"></a>
### ProfileVersionOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `version_number` | integer | 是 | — | — |
| `snapshot` | object | 是 | — | — |
| `evidence` | map<string, [ProfileEvidenceOut](#schema-ProfileEvidenceOut)[]> | 否 | — | — |
| `evidence_gaps` | string[] | 否 | — | — |
| `change_summary` | string \| null | 是 | — | — |
| `created_by` | string | 是 | — | 格式：uuid |
| `created_at` | string | 是 | — | 格式：date-time |

<a id="schema-ProviderPresetOut"></a>
### ProviderPresetOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `key` | string | 是 | — | — |
| `label` | string | 是 | — | — |
| `base_url` | string \| null | 是 | — | — |
| `requires_base_url` | boolean | 否 | `false` | — |

<a id="schema-PublicationOut"></a>
### PublicationOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `content_id` | string | 是 | — | 格式：uuid |
| `production_id` | string | 是 | — | 格式：uuid |
| `platform` | string | 是 | — | — |
| `status` | string | 是 | — | — |
| `publish_url` | string \| null | 否 | — | — |
| `external_post_id` | string \| null | 否 | — | — |
| `published_at` | string \| null | 否 | — | — |
| `created_at` | string | 是 | — | 格式：date-time |

<a id="schema-PublicationRegister"></a>
### PublicationRegister

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `platform` | string | 是 | — | 长度：1–40 |
| `publish_url` | string \| null | 否 | — | — |
| `external_post_id` | string \| null | 否 | — | — |
| `published_at` | string \| null | 否 | — | — |

<a id="schema-QualityDailyOut"></a>
### QualityDailyOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `day` | string(date) | 是 | — | 格式：date |
| `wago` | integer | 是 | — | — |
| `active_creators` | integer | 是 | — | — |
| `adoption_rate` | number \| null | 是 | — | — |
| `export_users` | integer | 是 | — | — |
| `inserted_variants` | integer | 是 | — | — |

<a id="schema-QualityMetricOut"></a>
### QualityMetricOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `key` | string | 是 | — | — |
| `label` | string | 是 | — | — |
| `value` | number \| integer \| null | 是 | — | — |
| `numerator` | integer \| null | 否 | — | — |
| `denominator` | integer \| null | 否 | — | — |
| `target` | number \| null | 否 | — | — |

<a id="schema-QualityStatsOut"></a>
### QualityStatsOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `period_start` | string | 是 | — | 格式：date-time |
| `period_end` | string | 是 | — | 格式：date-time |
| `metrics` | [QualityMetricOut](#schema-QualityMetricOut)[] | 是 | — | — |
| `daily` | [QualityDailyOut](#schema-QualityDailyOut)[] | 否 | — | — |

<a id="schema-QueueStatus"></a>
### QueueStatus

队列的可观察面。 队列是拉模型，任务停在 ``READY`` 有两种截然不同的原因：队列前面有人排队， 或者根本没人来领。光看任务列表分不出这两者，所以把「有几个 worker 活着」 和「最早一条等了多久」放在一起给出来 —— ``stalled`` 就是它们的结论。 没有心跳时还挂在 ``RUNNING`` 的任务同理：执行者已经不在了，只是还没人收尸。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `workers_online` | integer \| null | 是 | — | — |
| `queued` | integer | 是 | — | — |
| `running` | integer | 是 | — | — |
| `oldest_wait_s` | integer \| null | 是 | — | — |
| `stalled` | boolean | 是 | — | — |

<a id="schema-RecommendationOut"></a>
### RecommendationOut

发现页混合推荐。三条线共用同一输出，source 决定下一步动作。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `source` | string | 是 | — | 枚举：`ASSET` / `MATCH` / `HOT` |
| `id` | string | 是 | — | — |
| `source_id` | string | 是 | — | — |
| `title` | string | 是 | — | — |
| `summary` | string \| null | 否 | — | — |
| `score` | number | 是 | — | — |
| `tier` | string | 是 | — | — |
| `action` | string | 是 | — | 枚举：`PROMOTE` / `RESEARCH` / `OBSERVE` / `SAVE` |
| `reasons` | string[] | 否 | — | — |
| `promoted_topic_id` | string \| null | 否 | — | — |
| `event_id` | string \| null | 否 | — | — |
| `verdict_id` | string \| null | 否 | — | — |
| `verdict_status` | string \| null | 否 | — | — |

<a id="schema-RegisterRequest"></a>
### RegisterRequest

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `email` | string | 是 | — | 格式：email |
| `password` | string | 是 | — | 长度：1–200 |
| `display_name` | string | 是 | — | 长度：1–100 |
| `workspace_name` | string \| null | 否 | — | — |

<a id="schema-ResetPasswordRequest"></a>
### ResetPasswordRequest

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `token` | string | 是 | — | 长度：10–200 |
| `new_password` | string | 是 | — | 长度：1–200 |

<a id="schema-RssCollectDueOut"></a>
### RssCollectDueOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `enqueued` | integer | 是 | — | — |
| `due` | integer | 是 | — | — |

<a id="schema-RssItemOut"></a>
### RssItemOut

一条已采集的 RSS 内容。 刻意不返回 ``raw_payload``：里面是 feed 的原始 XML 解析结果，体积大且 含有用户看不到意义的字段。列表页需要的是「能不能读、要不要导入」。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `source_id` | string \| null | 是 | — | — |
| `source_name` | string \| null | 是 | — | — |
| `title` | string | 是 | — | — |
| `summary` | string \| null | 是 | — | — |
| `url` | string \| null | 是 | — | — |
| `published_at` | string \| null | 是 | — | — |
| `discovered_at` | string | 是 | — | 格式：date-time |
| `imported_content_id` | string \| null | 是 | — | — |

<a id="schema-RssItemPage"></a>
### RssItemPage

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `items` | [RssItemOut](#schema-RssItemOut)[] | 是 | — | — |
| `total` | integer | 是 | — | — |

<a id="schema-RssRunOut"></a>
### RssRunOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `source_id` | string | 是 | — | 格式：uuid |
| `source_name` | string | 是 | — | — |
| `task_id` | string \| null | 是 | — | — |
| `trigger_type` | string | 是 | — | 枚举：`SCHEDULE` / `MANUAL` / `API` |
| `status` | string | 是 | — | 枚举：`RUNNING` / `SUCCEEDED` / `FAILED` / `SKIPPED` |
| `started_at` | string | 是 | — | 格式：date-time |
| `finished_at` | string \| null | 是 | — | — |
| `duration_ms` | integer \| null | 是 | — | — |
| `http_status` | integer \| null | 是 | — | — |
| `item_count` | integer | 是 | — | — |
| `inserted_count` | integer | 是 | — | — |
| `updated_count` | integer | 是 | — | — |
| `skipped_count` | integer | 是 | — | — |
| `error_code` | string \| null | 是 | — | — |
| `error_message` | string \| null | 是 | — | — |
| `detail` | object \| null | 是 | — | — |

<a id="schema-RssSourceCreate"></a>
### RssSourceCreate

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `name` | string | 是 | — | 长度：1–120 |
| `url` | string | 是 | — | 长度：1–2000 |
| `site_url` | string \| null | 否 | — | — |
| `category` | string \| null | 否 | — | — |
| `source_platform` | string | 否 | `"RSS"` | 长度：1–30 |
| `feed_kind` | string | 否 | `"ARTICLE"` | 枚举：`ARTICLE` / `HOT_LIST` |
| `status` | string | 否 | `"ACTIVE"` | 枚举：`ACTIVE` / `PAUSED` |
| `fetch_interval_minutes` | integer | 否 | `60` | 取值：10.0–1440.0 |
| `include_keywords` | string[] | 否 | — | — |
| `exclude_keywords` | string[] | 否 | — | — |

<a id="schema-RssSourceOut"></a>
### RssSourceOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `name` | string | 是 | — | — |
| `url` | string | 是 | — | — |
| `site_url` | string \| null | 是 | — | — |
| `feed_title` | string \| null | 是 | — | — |
| `category` | string \| null | 是 | — | — |
| `source_platform` | string | 是 | — | — |
| `feed_kind` | string | 是 | — | 枚举：`ARTICLE` / `HOT_LIST` |
| `status` | string | 是 | — | 枚举：`ACTIVE` / `PAUSED` |
| `fetch_interval_minutes` | integer | 是 | — | — |
| `include_keywords` | string[] | 是 | — | — |
| `exclude_keywords` | string[] | 是 | — | — |
| `next_run_at` | string | 是 | — | 格式：date-time |
| `last_run_at` | string \| null | 是 | — | — |
| `last_success_at` | string \| null | 是 | — | — |
| `last_item_at` | string \| null | 是 | — | — |
| `last_http_status` | integer \| null | 是 | — | — |
| `last_error` | string \| null | 是 | — | — |
| `consecutive_failures` | integer | 是 | — | — |
| `auto_paused` | boolean | 是 | — | — |
| `created_at` | string | 是 | — | 格式：date-time |
| `updated_at` | string | 是 | — | 格式：date-time |

<a id="schema-RssSourceUpdate"></a>
### RssSourceUpdate

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `name` | string \| null | 否 | — | — |
| `url` | string \| null | 否 | — | — |
| `site_url` | string \| null | 否 | — | — |
| `category` | string \| null | 否 | — | — |
| `source_platform` | string \| null | 否 | — | — |
| `feed_kind` | string \| null | 否 | — | — |
| `status` | string \| null | 否 | — | — |
| `fetch_interval_minutes` | integer \| null | 否 | — | — |
| `include_keywords` | string[] \| null | 否 | — | — |
| `exclude_keywords` | string[] \| null | 否 | — | — |

<a id="schema-RssStatsOut"></a>
### RssStatsOut

监控面板的一屏摘要。计数都限定当前 workspace。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `sources_total` | integer | 是 | — | — |
| `sources_active` | integer | 是 | — | — |
| `sources_paused` | integer | 是 | — | — |
| `sources_due` | integer | 是 | — | — |
| `sources_failing` | integer | 是 | — | — |
| `tasks_queued` | integer | 是 | — | — |
| `tasks_running` | integer | 是 | — | — |
| `runs_24h` | integer | 是 | — | — |
| `runs_succeeded_24h` | integer | 是 | — | — |
| `runs_failed_24h` | integer | 是 | — | — |
| `items_24h` | integer | 是 | — | — |
| `inserted_24h` | integer | 是 | — | — |
| `last_run_at` | string \| null | 是 | — | — |
| `last_success_at` | string \| null | 是 | — | — |
| `last_error` | string \| null | 是 | — | — |

<a id="schema-RunTaskOut"></a>
### RunTaskOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `task_type` | string | 是 | — | — |
| `status` | string | 是 | — | — |

<a id="schema-ScopeIn"></a>
### ScopeIn

资产范围。``ids`` 的含义随 ``mode`` 变：标签 id / 内容 id，``ALL`` 时忽略。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `mode` | string | 是 | — | 枚举：`ALL` / `COLLECTION` / `TAG` / `ASSET` / `TOPIC` |
| `ids` | string[] | 否 | — | — |

<a id="schema-ScopePreviewOut"></a>
### ScopePreviewOut

创建前的预览：会读到哪些资产、一共几篇。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `asset_ids` | string[] | 是 | — | — |
| `count` | integer | 是 | — | — |

<a id="schema-SearchHit"></a>
### SearchHit

一条检索结果。 ``hit_path`` 和 ``score`` 一起返回，是刻意的：只给一个分数，用户没法判断 「为什么这条排在前面」；告诉他是语义命中、关键词命中还是两者都命中， 「搜不到我想要的」才变成一个能排查的问题（是分词没切对，还是向量没懂）。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `chunk_id` | string | 是 | — | 格式：uuid |
| `score` | number | 是 | — | — |
| `hit_path` | string | 是 | — | 枚举：`VEC` / `FTS` / `BOTH` |
| `content` | string | 是 | — | — |
| `seq` | integer | 是 | — | — |
| `token_count` | integer | 是 | — | — |
| `item_id` | string | 是 | — | 格式：uuid |
| `item_kind` | string | 是 | — | 枚举：`EXPERIENCE` / `KNOWLEDGE` / `OPINION` / `CASE` / `PRODUCT` / `BRAND` |
| `item_title` | string \| null | 是 | — | — |
| `asset_id` | string \| null | 是 | — | — |
| `source_asset_id` | string \| null | 是 | — | — |
| `filename` | string | 是 | — | — |

<a id="schema-SegmentRewriteRequest"></a>
### SegmentRewriteRequest

重写某一段。 ``segment_hash`` 必须由客户端从它正在看的那一版里取回传： 否则「用户看着 v3 的第 3 段点了重写，而别人刚存了 v4」会改错段。 不匹配时服务端返回 409 ``SEGMENT_DRIFT``，前端刷新版本列表。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `base_version` | integer | 是 | — | 取值：1.0–+∞ |
| `segment_index` | integer | 是 | — | 取值：0.0–+∞ |
| `segment_hash` | string | 是 | — | 长度：1–64 |
| `instruction` | string | 是 | — | 长度：1–1000 |

<a id="schema-SessionCreate"></a>
### SessionCreate

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `goal` | string | 是 | — | 长度：1–500 |
| `audience` | string \| null | 否 | — | — |
| `format` | string | 是 | — | 长度：1–100 |
| `constraints` | object | 否 | — | — |
| `source_scope` | [ScopeIn](#schema-ScopeIn) \| null | 否 | — | — |
| `topic_id` | string \| null | 否 | — | — |
| `research_mode` | string \| null | 否 | — | — |

<a id="schema-SessionDetailOut"></a>
### SessionDetailOut

详情多给一份按类型的信号计数，前端据此决定显示哪几栏。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `goal` | string | 是 | — | — |
| `audience` | string | 是 | — | — |
| `format` | string | 是 | — | — |
| `status` | string | 是 | — | — |
| `source_scope` | object | 是 | — | — |
| `topic_id` | string \| null | 否 | — | — |
| `research_mode` | string | 否 | `"ASSET"` | — |
| `resolved_count` | integer | 是 | — | — |
| `signal_count` | integer | 是 | — | — |
| `created_at` | string | 是 | — | 格式：date-time |
| `updated_at` | string | 是 | — | 格式：date-time |
| `signal_counts` | map<string, integer> | 否 | — | — |

<a id="schema-SignalOut"></a>
### SignalOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `signal_type` | string | 是 | — | — |
| `text` | string | 是 | — | — |
| `confidence` | number | 是 | — | — |
| `evidences` | [EvidenceOut](#schema-EvidenceOut)[] | 是 | — | — |
| `created_at` | string | 是 | — | 格式：date-time |

<a id="schema-SkillOut"></a>
### SkillOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `key` | string | 是 | — | — |
| `name` | string | 是 | — | — |
| `description` | string | 是 | — | — |
| `status` | string | 是 | — | — |
| `current_version` | integer | 是 | — | — |
| `workspace_id` | string \| null | 是 | — | — |
| `version` | [SkillVersionOut](#schema-SkillVersionOut) | 是 | — | — |

<a id="schema-SkillRunCreate"></a>
### SkillRunCreate

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `input` | object | 否 | — | — |
| `version` | integer \| null | 否 | — | — |
| `goal` | string \| null | 否 | — | — |

<a id="schema-SkillRunOut"></a>
### SkillRunOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `workspace_id` | string | 是 | — | 格式：uuid |
| `run_id` | string | 是 | — | 格式：uuid |
| `task_id` | string \| null | 是 | — | — |
| `skill_id` | string | 是 | — | 格式：uuid |
| `skill_key` | string | 是 | — | — |
| `skill_name` | string | 是 | — | — |
| `skill_version` | integer | 是 | — | — |
| `status` | string | 是 | — | — |
| `input` | object | 是 | — | — |
| `output` | object \| null | 是 | — | — |
| `error` | object \| null | 是 | — | — |
| `step_count` | integer | 是 | — | — |
| `cost` | string | 是 | — | — |
| `started_at` | string | 是 | — | 格式：date-time |
| `completed_at` | string \| null | 是 | — | — |
| `created_at` | string | 是 | — | 格式：date-time |
| `tool_calls` | [ToolCallOut](#schema-ToolCallOut)[] | 否 | — | — |

<a id="schema-SkillVersionOut"></a>
### SkillVersionOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `version` | integer | 是 | — | — |
| `definition` | object | 是 | — | — |
| `input_schema` | object | 是 | — | — |
| `output_schema` | object | 是 | — | — |
| `prompt_fragments` | object | 是 | — | — |
| `tool_allowlist` | string[] | 是 | — | — |
| `model_policy` | object | 是 | — | — |
| `budget` | object | 是 | — | — |
| `created_at` | string | 是 | — | 格式：date-time |

<a id="schema-StrategyCreate"></a>
### StrategyCreate

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `name` | string | 是 | — | 长度：1–100 |
| `strategy_config` | object | 否 | — | — |
| `change_summary` | string \| null | 否 | — | — |

<a id="schema-StrategyOut"></a>
### StrategyOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `workspace_id` | string | 是 | — | 格式：uuid |
| `name` | string | 是 | — | — |
| `status` | string | 是 | — | 枚举：`DRAFT` / `ACTIVE` / `PAUSED` / `ARCHIVED` |
| `current_version_number` | integer | 是 | — | — |
| `lock_version` | integer | 是 | — | — |
| `created_at` | string | 是 | — | 格式：date-time |
| `updated_at` | string | 是 | — | 格式：date-time |
| `current_version` | [StrategyVersionOut](#schema-StrategyVersionOut) | 是 | — | — |

<a id="schema-StrategyUpdate"></a>
### StrategyUpdate

只改名字。 配置不走这里：它是版本化内容，改配置必须新增版本（否则 v2 的审计追溯 会指向一个和当时不一样的配置）。名字是标签，没有版本语义。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `name` | string | 是 | — | 长度：1–100 |

<a id="schema-StrategyVersionCreate"></a>
### StrategyVersionCreate

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `strategy_config` | object | 是 | — | — |
| `change_summary` | string \| null | 否 | — | — |

<a id="schema-StrategyVersionListOut"></a>
### StrategyVersionListOut

历史版本条目。 比 ``StrategyVersionOut`` 多一个 ``is_current``：前端要能一眼看出「哪一版 正在生效」。让前端自己拿 ``current_version_number`` 去比也能做，但那样 列表里每一行都要回查父行，等于把一致性判断推给 UI —— 服务端已经知道答案。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `version_number` | integer | 是 | — | — |
| `strategy_config` | object | 是 | — | — |
| `change_summary` | string \| null | 是 | — | — |
| `created_by` | string | 是 | — | 格式：uuid |
| `created_at` | string | 是 | — | 格式：date-time |
| `is_current` | boolean | 是 | — | — |

<a id="schema-StrategyVersionOut"></a>
### StrategyVersionOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `version_number` | integer | 是 | — | — |
| `strategy_config` | object | 是 | — | — |
| `change_summary` | string \| null | 是 | — | — |
| `created_by` | string | 是 | — | 格式：uuid |
| `created_at` | string | 是 | — | 格式：date-time |

<a id="schema-StyleProfileOut"></a>
### StyleProfileOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `asset_ids` | string[] | 是 | — | — |
| `sample_count` | integer | 是 | — | — |
| `confidence` | number | 是 | — | — |
| `metrics` | object | 是 | — | — |
| `top_terms` | object[] | 是 | — | — |
| `traits` | string[] | 是 | — | — |

<a id="schema-TagCreate"></a>
### TagCreate

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `dimension` | string | 是 | — | 枚举：`TOPIC` / `AUDIENCE` / `FUNNEL` / `GENRE` / `CHANNEL` / `SENSITIVITY` |
| `name` | string | 是 | — | 长度：1–80 |
| `description` | string \| null | 否 | — | — |
| `parent_id` | string \| null | 否 | — | — |

<a id="schema-TagOut"></a>
### TagOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `dimension` | string | 是 | — | — |
| `name` | string | 是 | — | — |
| `description` | string \| null | 是 | — | — |
| `parent_id` | string \| null | 是 | — | — |
| `status` | string | 是 | — | — |
| `created_at` | string | 是 | — | 格式：date-time |
| `updated_at` | string | 是 | — | 格式：date-time |

<a id="schema-TagUpdate"></a>
### TagUpdate

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `name` | string \| null | 否 | — | — |
| `description` | string \| null | 否 | — | — |

<a id="schema-TaskCreate"></a>
### TaskCreate

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `task_type` | string | 是 | — | 长度：1–50 |
| `priority` | integer | 否 | `0` | 取值：-100.0–100.0 |
| `input` | object | 否 | — | — |
| `depends_on` | string[] | 否 | — | — |
| `assigned_agent` | string \| null | 否 | — | — |
| `dedup_key` | string \| null | 否 | — | — |

<a id="schema-TaskOut"></a>
### TaskOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `task_type` | string | 是 | — | — |
| `status` | string | 是 | — | — |
| `priority` | integer | 是 | — | — |
| `created_by` | string \| null | 否 | — | — |
| `agent_run_id` | string \| null | 否 | — | — |
| `action_kind` | string \| null | 否 | — | — |
| `input` | object | 是 | — | — |
| `output` | object \| null | 是 | — | — |
| `error` | object \| null | 是 | — | — |
| `depends_on` | string[] | 是 | — | — |
| `dedup_key` | string \| null | 是 | — | — |
| `retry_count` | integer | 是 | — | — |
| `max_retries` | integer | 是 | — | — |
| `available_at` | string | 是 | — | 格式：date-time |
| `started_at` | string \| null | 是 | — | — |
| `completed_at` | string \| null | 是 | — | — |
| `created_at` | string | 是 | — | 格式：date-time |

<a id="schema-TaskRef"></a>
### TaskRef

排产结果。202 的直接响应体 —— 前端拿它去订阅 SSE。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `task_id` | string | 是 | — | 格式：uuid |
| `dedup_key` | string \| null | 否 | — | — |

<a id="schema-TaskRetryOut"></a>
### TaskRetryOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `task_id` | string | 是 | — | 格式：uuid |
| `attempt` | integer | 是 | — | — |
| `previous_status` | string | 是 | — | — |
| `previous_error` | object \| null | 是 | — | — |
| `requested_by` | string \| null | 是 | — | — |
| `created_at` | string | 是 | — | 格式：date-time |

<a id="schema-TaskTrace"></a>
### TaskTrace

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `task_id` | string | 是 | — | 格式：uuid |
| `task_type` | string | 是 | — | — |
| `status` | string | 是 | — | — |
| `attempt` | integer | 是 | — | — |
| `dedup_key` | string \| null | 否 | — | — |
| `created_at` | string | 是 | — | 格式：date-time |
| `started_at` | string \| null | 否 | — | — |
| `completed_at` | string \| null | 否 | — | — |
| `error` | object \| null | 否 | — | — |
| `input` | object | 是 | — | — |
| `output` | object \| null | 否 | — | — |
| `run_id` | string \| null | 否 | — | — |
| `agent` | string \| null | 否 | — | — |
| `goal` | string \| null | 否 | — | — |
| `run_status` | string \| null | 否 | — | — |
| `rounds` | [TraceRound](#schema-TraceRound)[] | 是 | — | — |
| `steps` | [TraceStep](#schema-TraceStep)[] | 是 | — | — |
| `stances` | [TraceStance](#schema-TraceStance)[] | 是 | — | — |
| `summary` | [TraceSummary](#schema-TraceSummary) | 是 | — | — |

<a id="schema-TitleSelectIn"></a>
### TitleSelectIn

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `title` | string | 是 | — | 长度：1–120 |

<a id="schema-TodayOut"></a>
### TodayOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `day` | string(date) | 是 | — | 格式：date |
| `timezone` | string | 是 | — | — |
| `event_count` | integer | 是 | — | — |
| `by_source` | map<string, integer> | 是 | — | — |
| `highlights` | [ActivityOut](#schema-ActivityOut)[] | 是 | — | — |
| `open_tasks` | [OpenTaskOut](#schema-OpenTaskOut)[] | 是 | — | — |
| `pending_approvals` | [OpenApprovalOut](#schema-OpenApprovalOut)[] | 是 | — | — |

<a id="schema-ToolCallOut"></a>
### ToolCallOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `tool_id` | string \| null | 否 | — | — |
| `tool_key` | string | 是 | — | — |
| `tool_version` | integer | 是 | — | — |
| `status` | string | 是 | — | — |
| `input` | object | 是 | — | — |
| `output` | object \| null | 是 | — | — |
| `error` | object \| null | 是 | — | — |
| `latency_ms` | integer | 是 | — | — |
| `cost` | string | 是 | — | — |
| `created_at` | string | 是 | — | 格式：date-time |

<a id="schema-ToolOut"></a>
### ToolOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `key` | string | 是 | — | — |
| `name` | string | 是 | — | — |
| `description` | string | 是 | — | — |
| `kind` | string | 是 | — | — |
| `side_effect` | string | 是 | — | — |
| `status` | string | 是 | — | — |
| `current_version` | integer | 是 | — | — |
| `workspace_id` | string \| null | 是 | — | — |
| `version` | [ToolVersionOut](#schema-ToolVersionOut) | 是 | — | — |

<a id="schema-ToolVersionOut"></a>
### ToolVersionOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `version` | integer | 是 | — | — |
| `input_schema` | object | 是 | — | — |
| `output_schema` | object | 是 | — | — |
| `handler_key` | string | 是 | — | — |
| `timeout_ms` | integer | 是 | — | — |
| `cost_policy` | object | 是 | — | — |
| `created_at` | string | 是 | — | 格式：date-time |

<a id="schema-TopicKnowledgeCreate"></a>
### TopicKnowledgeCreate

人工把一条知识挂到选题上。 人显式建立的关系直接是 CONFIRMED —— 这不是「AI 提议等人批」，而是 「人已经决定用它」。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `item_id` | string | 是 | — | 格式：uuid |
| `relation` | string | 否 | `"SUPPORTS"` | 枚举：`SUPPORTS` / `CONTRASTS` / `CONTEXT` / `SOURCE` |
| `weight` | number | 否 | `1.0` | 取值：0.0–1.0 |
| `note` | string \| null | 否 | — | — |

<a id="schema-TopicKnowledgeOut"></a>
### TopicKnowledgeOut

选题 ↔ 知识的一行，带够人看懂「这是什么素材」的字段。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `topic_id` | string | 是 | — | 格式：uuid |
| `item_id` | string | 是 | — | 格式：uuid |
| `relation` | string | 是 | — | 枚举：`SUPPORTS` / `CONTRASTS` / `CONTEXT` / `SOURCE` |
| `weight` | number | 是 | — | — |
| `state` | string | 是 | — | 枚举：`PENDING` / `CONFIRMED` / `REJECTED` |
| `note` | string \| null | 否 | — | — |
| `created_at` | string | 是 | — | 格式：date-time |
| `item_title` | string \| null | 否 | — | — |
| `item_kind` | string \| null | 否 | — | — |
| `item_library` | string \| null | 否 | — | — |
| `quote` | string | 是 | — | — |
| `source_grade` | string \| null | 否 | — | — |
| `source` | string | 否 | `""` | — |

<a id="schema-TopicKnowledgeUpdate"></a>
### TopicKnowledgeUpdate

人工确认或否掉一条 AI 提议。``relation`` 是主键的一部分。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `relation` | string | 否 | `"SUPPORTS"` | 枚举：`SUPPORTS` / `CONTRASTS` / `CONTEXT` / `SOURCE` |
| `state` | string | 是 | — | 枚举：`PENDING` / `CONFIRMED` / `REJECTED` |
| `note` | string \| null | 否 | — | — |

<a id="schema-TopicOut"></a>
### TopicOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `seed_task_id` | string \| null | 否 | — | — |
| `seed_event_id` | string \| null | 否 | — | — |
| `primary_event_id` | string \| null | 是 | — | — |
| `title` | string | 是 | — | — |
| `description` | string \| null | 是 | — | — |
| `status` | string | 是 | — | — |
| `trend_score` | number \| null | 是 | — | — |
| `relevance_score` | number \| null | 是 | — | — |
| `potential_score` | number \| null | 是 | — | — |
| `risk_score` | number \| null | 是 | — | — |
| `discovered_at` | string | 是 | — | 格式：date-time |
| `selected_at` | string \| null | 是 | — | — |
| `brief` | object \| null | 否 | — | — |

<a id="schema-TopicReadiness"></a>
### TopicReadiness

「这条能不能选、还差什么」的唯一答案。 专门和 ``/chain`` 分开：链路状态要读任务、算相位，回答「走到哪」； 这个端点只回答决策。前端点「选定」之前问它，不要把七环当成闸门来解读。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `topic_id` | string | 是 | — | 格式：uuid |
| `status` | string | 是 | — | — |
| `can_select` | boolean | 是 | — | — |
| `reason` | string \| null | 否 | — | — |
| `reason_detail` | string \| null | 否 | — | — |
| `missing` | string[] | 否 | — | — |
| `missing_details` | string[] | 否 | — | — |
| `verdict` | string \| null | 否 | — | — |
| `stage` | string \| null | 否 | — | — |
| `thesis` | string \| null | 否 | — | — |
| `stance_count` | integer | 否 | `0` | — |
| `evidence_count` | integer | 否 | `0` | — |

<a id="schema-TopicRecommendation"></a>
### TopicRecommendation

匹配线索的派生分。 overall_score 是本次计算的产物，不落库：它依赖当时的权重， 存下来会在权重调整后变成假历史。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `seed_task_id` | string \| null | 否 | — | — |
| `seed_event_id` | string \| null | 否 | — | — |
| `primary_event_id` | string \| null | 是 | — | — |
| `title` | string | 是 | — | — |
| `description` | string \| null | 是 | — | — |
| `status` | string | 是 | — | — |
| `trend_score` | number \| null | 是 | — | — |
| `relevance_score` | number \| null | 是 | — | — |
| `potential_score` | number \| null | 是 | — | — |
| `risk_score` | number \| null | 是 | — | — |
| `discovered_at` | string | 是 | — | 格式：date-time |
| `selected_at` | string \| null | 是 | — | — |
| `brief` | object \| null | 否 | — | — |
| `overall_score` | number | 是 | — | — |
| `profile_match_score` | number | 否 | `0.0` | — |
| `strategy_match_score` | number | 否 | `0.0` | — |
| `asset_match_score` | number | 否 | `0.0` | — |
| `style_match_score` | number | 否 | `0.0` | — |
| `match_reasons` | string[] | 否 | — | — |
| `context_missing` | boolean | 否 | `false` | — |

<a id="schema-TopicReject"></a>
### TopicReject

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `reason` | string \| null | 否 | — | — |

<a id="schema-TopicSelect"></a>
### TopicSelect

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `selected_option` | string \| null | 否 | — | — |
| `rationale` | string \| null | 否 | — | — |
| `enqueue_chain` | boolean | 否 | `true` | — |

<a id="schema-TraceDoc"></a>
### TraceDoc

一条检索结果，以及它在这一轮里的命运。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `rank` | integer | 是 | — | — |
| `title` | string | 是 | — | — |
| `url` | string \| null | 否 | — | — |
| `domain` | string \| null | 否 | — | — |
| `source_kind` | string | 是 | — | — |
| `kind_rule` | string | 是 | — | — |
| `published_at` | string \| null | 否 | — | — |
| `kept` | boolean | 是 | — | — |
| `drop_reason` | string \| null | 否 | — | — |
| `source_kind_now` | string \| null | 否 | — | — |
| `kind_rule_now` | string \| null | 否 | — | — |

<a id="schema-TraceQuery"></a>
### TraceQuery

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `seq` | integer | 是 | — | — |
| `layer` | string | 是 | — | — |
| `query` | string | 是 | — | — |
| `target` | string \| null | 否 | — | — |
| `provider` | string | 是 | — | — |
| `options` | object | 是 | — | — |
| `status` | string | 是 | — | — |
| `latency_ms` | integer | 是 | — | — |
| `result_count` | integer | 是 | — | — |
| `new_count` | integer | 是 | — | — |
| `error` | string \| null | 否 | — | — |
| `docs` | [TraceDoc](#schema-TraceDoc)[] | 是 | — | — |

<a id="schema-TraceRound"></a>
### TraceRound

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `round` | integer | 是 | — | — |
| `queries` | [TraceQuery](#schema-TraceQuery)[] | 是 | — | — |
| `query_count` | integer | 是 | — | — |
| `result_count` | integer | 是 | — | — |
| `new_count` | integer | 是 | — | — |
| `source_mix` | map<string, integer> | 是 | — | — |

<a id="schema-TraceStance"></a>
### TraceStance

一条立场与它的出处。这是「候选凭什么这么切」的最终依据。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `label` | string | 是 | — | — |
| `camp` | string | 是 | — | — |
| `claim` | string | 是 | — | — |
| `audience` | string | 是 | — | — |
| `quote` | string | 是 | — | — |
| `source_kind` | string | 是 | — | — |
| `domain` | string \| null | 否 | — | — |
| `url` | string \| null | 否 | — | — |
| `title` | string \| null | 否 | — | — |

<a id="schema-TraceStep"></a>
### TraceStep

一次模型调用。``prompt`` / ``system`` 是原文（超长会截断并标记）。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `step_no` | integer | 是 | — | — |
| `call_seq` | integer | 是 | — | — |
| `purpose` | string | 是 | — | — |
| `status` | string | 是 | — | — |
| `model` | string | 是 | — | — |
| `latency_ms` | integer \| null | 否 | — | — |
| `input_tokens` | integer | 是 | — | — |
| `output_tokens` | integer | 是 | — | — |
| `cost` | number | 是 | — | — |
| `system` | string \| null | 否 | — | — |
| `prompt` | string \| null | 否 | — | — |
| `response` | string \| null | 否 | — | — |
| `error` | string \| null | 否 | — | — |
| `truncated` | boolean | 否 | `false` | — |

<a id="schema-TraceSummary"></a>
### TraceSummary

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `query_count` | integer | 是 | — | — |
| `doc_count` | integer | 是 | — | — |
| `kept_count` | integer | 是 | — | — |
| `stance_count` | integer | 是 | — | — |
| `source_mix` | map<string, integer> | 是 | — | — |
| `ugc_ratio` | number | 是 | — | — |

<a id="schema-TrashedAssetOut"></a>
### TrashedAssetOut

回收站列表项。``days_left`` 为 0 时只等下一轮清理。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `topic_id` | string \| null | 是 | — | — |
| `decision_id` | string \| null | 是 | — | — |
| `title` | string | 是 | — | — |
| `asset_type` | string | 是 | — | — |
| `asset_kind` | string | 是 | — | — |
| `summary` | string \| null | 是 | — | — |
| `content_type` | string | 是 | — | — |
| `status` | string | 是 | — | — |
| `visibility` | string | 是 | — | — |
| `language` | string | 是 | — | — |
| `source_type` | string | 是 | — | — |
| `source_ref` | string \| null | 是 | — | — |
| `parent_asset_id` | string \| null | 是 | — | — |
| `variant_group_id` | string \| null | 否 | — | — |
| `detached_at` | string \| null | 否 | — | — |
| `collection_id` | string \| null | 是 | — | — |
| `ready_at` | string \| null | 是 | — | — |
| `ready_by` | string \| null | 是 | — | — |
| `current_version_number` | integer | 是 | — | — |
| `lock_version` | integer | 是 | — | — |
| `created_at` | string | 是 | — | 格式：date-time |
| `updated_at` | string | 是 | — | 格式：date-time |
| `current_version` | [ContentVersionOut](#schema-ContentVersionOut) \| null | 否 | — | — |
| `deleted_at` | string | 是 | — | 格式：date-time |
| `deleted_by` | string \| null | 是 | — | — |
| `expires_at` | string | 是 | — | 格式：date-time |
| `days_left` | integer | 是 | — | — |

<a id="schema-UpdateProfileRequest"></a>
### UpdateProfileRequest

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `display_name` | string \| null | 否 | — | — |
| `avatar_url` | string \| null | 否 | — | — |

<a id="schema-UrlImport"></a>
### UrlImport

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `url` | string | 是 | — | 长度：8–2048 |

<a id="schema-UserOut"></a>
### UserOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `email` | string | 是 | — | — |
| `display_name` | string | 是 | — | — |
| `avatar_url` | string \| null | 否 | — | — |
| `email_verified_at` | string \| null | 否 | — | — |
| `status` | string | 是 | — | — |
| `created_at` | string | 是 | — | 格式：date-time |

<a id="schema-ValidationError"></a>
### ValidationError

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `loc` | string \| integer[] | 是 | — | — |
| `msg` | string | 是 | — | — |
| `type` | string | 是 | — | — |
| `input` | any | 否 | — | — |
| `ctx` | object | 否 | — | — |

<a id="schema-VariantGenerate"></a>
### VariantGenerate

Queue a Skill-driven variant generation, rather than copying the body.

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `asset_type` | string | 否 | `"POST"` | 枚举：`ARTICLE` / `POST` / `SCRIPT` / `AUDIO` / `NOTE` / `SUMMARY` / `BRIEF` / `TEMPLATE` / `FAQ` / `VARIANT` |
| `skill_key` | string | 否 | `"variant.post"` | 长度：1–100 |
| `instruction` | string \| null | 否 | — | — |
| `audience` | string \| null | 否 | — | — |
| `params` | object | 否 | — | — |
| `collection_id` | string \| null | 否 | — | — |

<a id="schema-VariantGroupOut"></a>
### VariantGroupOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `root` | [xing__schemas__asset__AssetOut](#schema-xing__schemas__asset__AssetOut) | 是 | — | — |
| `members` | [xing__schemas__asset__AssetOut](#schema-xing__schemas__asset__AssetOut)[] | 否 | — | — |

<a id="schema-VerifyEmailRequest"></a>
### VerifyEmailRequest

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `token` | string | 是 | — | 长度：10–200 |

<a id="schema-VoiceEvaluateIn"></a>
### VoiceEvaluateIn

评测输入。``text`` 与 ``content_id`` 二选一。 优先用显式 ``text``：做「这段像不像我」的即时判断时，用户还没保存成版本。 ``content_id`` 用于回看已经落库的稿子；``version_number`` 缺省取当前版本。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `text` | string \| null | 否 | — | — |
| `content_id` | string \| null | 否 | — | — |
| `version_number` | integer \| null | 否 | — | — |
| `content_type` | string | 否 | `"GENERAL"` | 长度：0–32 |

<a id="schema-VoiceEvaluateOut"></a>
### VoiceEvaluateOut

自包络评测结果。只报分位数与差异项，不报总分。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `verdict` | string | 是 | — | — |
| `reason` | string \| null | 否 | — | — |
| `distance` | number \| null | 否 | — | — |
| `percentile` | number \| null | 否 | — | — |
| `envelope` | object | 否 | — | — |
| `issues` | object[] | 否 | — | — |
| `content_type` | string | 否 | `"GENERAL"` | — |
| `version_number` | integer | 否 | `0` | — |
| `reference_docs` | integer | 否 | `0` | — |

<a id="schema-VoiceExemplarOut"></a>
### VoiceExemplarOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `role` | string | 是 | — | — |
| `text` | string | 是 | — | — |
| `char_count` | integer | 是 | — | — |

<a id="schema-VoiceFeedbackEventOut"></a>
### VoiceFeedbackEventOut

一条待确认/已处理的学习信号。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | — |
| `origin` | string | 是 | — | — |
| `edit_type` | string | 是 | — | — |
| `scope` | string | 是 | — | — |
| `signal` | string | 是 | — | — |
| `before_text` | string \| null | 否 | — | — |
| `after_text` | string \| null | 否 | — | — |
| `confidence` | number | 是 | — | — |
| `status` | string | 是 | — | — |
| `created_at` | string | 是 | — | 格式：date-time |

<a id="schema-VoiceFeedbackIn"></a>
### VoiceFeedbackIn

显式反馈：用户直接说「这句不像我」。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `before` | string | 是 | — | 长度：1–4000 |
| `after` | string | 是 | — | 长度：1–4000 |
| `content_id` | string \| null | 否 | — | — |
| `origin` | string | 否 | `"EXPLICIT"` | 正则：`^(EXPLICIT\|REJECTED_DRAFT\|SELECTION)$` |

<a id="schema-VoiceFeedbackOut"></a>
### VoiceFeedbackOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `recorded` | boolean | 是 | — | — |
| `edit_type` | string \| null | 否 | — | — |
| `signal` | string \| null | 否 | — | — |
| `confidence` | number | 否 | `0.0` | — |

<a id="schema-VoiceFeedbackResolveIn"></a>
### VoiceFeedbackResolveIn

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `action` | string | 是 | — | 枚举：`CONSUME` / `REJECT` |

<a id="schema-VoiceOut"></a>
### VoiceOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `exists` | boolean | 是 | — | — |
| `kind` | string | 否 | `"BODY"` | — |
| `content_type` | string | 否 | `"GENERAL"` | — |
| `version_number` | integer | 否 | `0` | — |
| `confidence` | number | 否 | `0.0` | — |
| `sample_count` | integer | 否 | `0` | — |
| `fingerprint` | object | 否 | — | — |
| `rules` | object | 否 | — | — |
| `exemplars` | [VoiceExemplarOut](#schema-VoiceExemplarOut)[] | 否 | — | — |
| `locked_fields` | string[] | 否 | — | — |
| `pending_feedback` | integer | 否 | `0` | — |

<a id="schema-VoicePreviewOut"></a>
### VoicePreviewOut

渲染后的提示词段。给用户看「AI 到底会怎么学你」。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `text` | string \| null | 否 | — | — |
| `version_number` | integer | 否 | `0` | — |
| `confidence` | number | 否 | `0.0` | — |

<a id="schema-VoiceRebuildIn"></a>
### VoiceRebuildIn

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `kind` | string | 否 | `"BODY"` | 正则：`^(BODY\|TITLE)$` |
| `content_type` | string | 否 | `"GENERAL"` | 长度：0–32 |

<a id="schema-WechatTemplateOut"></a>
### WechatTemplateOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | — |
| `name` | string | 是 | — | — |
| `tagline` | string | 是 | — | — |
| `description` | string | 是 | — | — |
| `tags` | string[] | 是 | — | — |
| `accent` | string | 是 | — | — |
| `paper` | string | 是 | — | — |

<a id="schema-WorkCancelIn"></a>
### WorkCancelIn

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `reason` | string \| null | 否 | — | — |

<a id="schema-WorkspaceCreate"></a>
### WorkspaceCreate

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `name` | string | 是 | — | 长度：1–100 |

<a id="schema-WorkspaceMembership"></a>
### WorkspaceMembership

带角色与权限的工作区。 权限直接下发而不是让前端按 role 再算一遍：两边各存一张表， 迟早会有一边改了另一边没改，而那种漂移在界面上表现为「按钮能点但 403」。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `name` | string | 是 | — | — |
| `status` | string | 是 | — | — |
| `created_by` | string | 是 | — | 格式：uuid |
| `created_at` | string | 是 | — | 格式：date-time |
| `updated_at` | string | 是 | — | 格式：date-time |
| `role` | string | 是 | — | — |
| `permissions` | string[] | 是 | — | — |

<a id="schema-WorkspaceModelSettingsOut"></a>
### WorkspaceModelSettingsOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `workspace_id` | string | 是 | — | 格式：uuid |
| `embedding_connection_id` | string \| null | 是 | — | — |
| `embedding_model` | string \| null | 是 | — | — |
| `embedding_dim` | integer \| null | 是 | — | — |
| `updated_at` | string \| null | 是 | — | — |

<a id="schema-WorkspaceModelSettingsUpdate"></a>
### WorkspaceModelSettingsUpdate

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `embedding_connection_id` | string \| null | 否 | — | — |
| `embedding_model` | string \| null | 否 | — | — |

<a id="schema-WorkspaceOut"></a>
### WorkspaceOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `name` | string | 是 | — | — |
| `status` | string | 是 | — | — |
| `created_by` | string | 是 | — | 格式：uuid |
| `created_at` | string | 是 | — | 格式：date-time |
| `updated_at` | string | 是 | — | 格式：date-time |

<a id="schema-WorkspaceUpdate"></a>
### WorkspaceUpdate

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `name` | string \| null | 否 | — | — |
| `status` | string \| null | 否 | — | — |

<a id="schema-xing__schemas__asset__AssetOut"></a>
### xing__schemas__asset__AssetOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `topic_id` | string \| null | 是 | — | — |
| `decision_id` | string \| null | 是 | — | — |
| `title` | string | 是 | — | — |
| `asset_type` | string | 是 | — | — |
| `asset_kind` | string | 是 | — | — |
| `summary` | string \| null | 是 | — | — |
| `content_type` | string | 是 | — | — |
| `status` | string | 是 | — | — |
| `visibility` | string | 是 | — | — |
| `language` | string | 是 | — | — |
| `source_type` | string | 是 | — | — |
| `source_ref` | string \| null | 是 | — | — |
| `parent_asset_id` | string \| null | 是 | — | — |
| `variant_group_id` | string \| null | 否 | — | — |
| `detached_at` | string \| null | 否 | — | — |
| `collection_id` | string \| null | 是 | — | — |
| `ready_at` | string \| null | 是 | — | — |
| `ready_by` | string \| null | 是 | — | — |
| `current_version_number` | integer | 是 | — | — |
| `lock_version` | integer | 是 | — | — |
| `created_at` | string | 是 | — | 格式：date-time |
| `updated_at` | string | 是 | — | 格式：date-time |
| `current_version` | [ContentVersionOut](#schema-ContentVersionOut) \| null | 否 | — | — |

<a id="schema-xing__schemas__auth__SessionOut"></a>
### xing__schemas__auth__SessionOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `auth_method` | string | 是 | — | — |
| `user_agent` | string \| null | 否 | — | — |
| `ip` | string \| null | 否 | — | — |
| `created_at` | string | 是 | — | 格式：date-time |
| `last_seen_at` | string | 是 | — | 格式：date-time |
| `expires_at` | string | 是 | — | 格式：date-time |
| `current` | boolean | 否 | `false` | — |

<a id="schema-xing__schemas__creative__SessionOut"></a>
### xing__schemas__creative__SessionOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `goal` | string | 是 | — | — |
| `audience` | string | 是 | — | — |
| `format` | string | 是 | — | — |
| `status` | string | 是 | — | — |
| `source_scope` | object | 是 | — | — |
| `topic_id` | string \| null | 否 | — | — |
| `research_mode` | string | 否 | `"ASSET"` | — |
| `resolved_count` | integer | 是 | — | — |
| `signal_count` | integer | 是 | — | — |
| `created_at` | string | 是 | — | 格式：date-time |
| `updated_at` | string | 是 | — | 格式：date-time |

<a id="schema-xing__schemas__knowledge__AssetOut"></a>
### xing__schemas__knowledge__AssetOut

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | string | 是 | — | 格式：uuid |
| `filename` | string | 是 | — | — |
| `mime` | string | 是 | — | — |
| `size_bytes` | integer | 是 | — | — |
| `sha256` | string \| null | 是 | — | — |
| `status` | string | 是 | — | 枚举：`PENDING` / `PARSING` / `READY` / `FAILED` |
| `error` | string \| null | 是 | — | — |
| `char_count` | integer | 是 | — | — |
| `created_at` | string | 是 | — | 格式：date-time |
| `updated_at` | string | 是 | — | 格式：date-time |

---

<a id="sec-errors"></a>
## 附录 B：错误码目录

当前源码中可直接静态提取的业务错误共 222 条（同状态码同 code 只列一次）。数据库与校验错误另见 1.5。

### HTTP 400

| code | 说明 |
|---|---|
| `ALREADY_VERIFIED` | 邮箱已经验证过了 |
| `CONFIRM_REQUIRED` | 删除需要二次确认：传 confirm=true / 彻底删除不可恢复：传 confirm=true / 清空回收站需要二次确认：传 confirm=true |
| `INVALID_REDIRECT_URI` | 桌面端回调地址必须是 http://127.0.0.1:<端口>/callback |
| `INVALID_TOKEN` | 链接无效或已被使用 |
| `OAUTH_STATE` | 登录票据已过期，请重新登录 / 登录票据无效，请重新登录 |
| `SCOPE_IDS_REQUIRED` | 按单篇选择时至少要给一篇 / 按标签选择时至少要给一个标签 / 按集合选择时至少要给一个集合 |
| `TOKEN_EXPIRED` | 链接已过期，请重新申请 |
| `TOKEN_USED` | 链接已经被使用过了 |

### HTTP 401

| code | 说明 |
|---|---|
| `INVALID_CREDENTIALS` | 邮箱或密码不正确 |
| `SESSION_EXPIRED` | 登录已过期，请重新登录 |
| `UNAUTHENTICATED` | 登录状态已失效，请重新登录 / 请先登录 / 账号不存在 |

### HTTP 403

| code | 说明 |
|---|---|
| `ACCOUNT_SUSPENDED` | 账号已被停用 / 账号已被停用，请联系管理员 |
| `FORBIDDEN` | 只有 OWNER 能管理 OWNER / 只有 OWNER 能转让所有权 |
| `INVALID_CURRENT_PASSWORD` | 当前密码不正确 |
| `INVITE_EMAIL_MISMATCH` | 这张邀请不是发给当前账号的 |
| `OAUTH_EMAIL_REQUIRED` | 该登录方式没有提供已验证的邮箱，请先在对应平台验证邮箱 |
| `PASSWORD_NOT_SET` | 这个账号没有设置密码，请使用 GitHub 登录或通过邮件重置密码 |
| `RESOURCE_FORBIDDEN` | 没有权限从集合移除资产 / 没有权限把资产加入这个集合 |

### HTTP 404

| code | 说明 |
|---|---|
| `AGENT_RUN_NOT_FOUND` | 执行记录不存在 |
| `ASSET_NOT_FOUND` | 没有这份文件 / 资产不存在 |
| `ASSET_VERSION_NOT_FOUND` | 资产还没有正文版本 |
| `BRIEF_NOT_FOUND` | 简报不存在 / 这个创意还没有简报 |
| `CANDIDATE_NOT_FOUND` | 候选图不存在 |
| `COLLECTION_NOT_FOUND` | 集合不存在 / 集合不存在或已归档 |
| `CONTENT_NOT_FOUND` | 内容不存在 / 文章不存在 / 有内容不存在或不属于当前工作区 / 这篇文章还没有正文版本 |
| `CONVERSATION_NOT_FOUND` | Agent 对话不存在 / 会话不存在 / 对话不存在 |
| `DECISION_NOT_FOUND` | 决策不存在 |
| `EVENT_NOT_FOUND` | 事件不存在 |
| `HOTLIST_ITEM_NOT_FOUND` | 热榜条目不存在，可能已被新一轮榜单替换 |
| `HOTLIST_PLATFORM_NOT_FOUND` | 热榜平台不存在 |
| `IDEA_NOT_FOUND` | 创意不存在 |
| `INVITE_NOT_FOUND` | 邀请不存在或已被处理 / 邀请不存在或已被撤销 |
| `ITEM_NOT_FOUND` | 没有这条知识 |
| `LINK_NOT_FOUND` | 这条知识没有挂在这个选题上 |
| `MEDIA_NOT_FOUND` | 素材不存在 |
| `MEMBER_NOT_FOUND` | 该用户不是这个工作区的成员 |
| `MESSAGE_NOT_FOUND` | 消息不存在 |
| `MODEL_CONNECTION_NOT_FOUND` | 模型连接不存在 |
| `NOT_FOUND` | 接口不存在 |
| `NO_ACTIVE_STRATEGY` | 当前没有生效中的战略 |
| `OAUTH_DISABLED` | 不支持的登录方式 / 未配置该登录方式 |
| `OPINION_ANALYSIS_NOT_FOUND` | 还没有观点分析结果 |
| `PARENT_ASSET_NOT_FOUND` | 父资产不存在 |
| `PARENT_TAG_NOT_FOUND` | 父标签不存在 |
| `PILLAR_NOT_FOUND` | 内容支柱不存在 |
| `PROFILE_NOT_FOUND` | IP Profile 不存在 / 还没有建立 IP Profile |
| `PUBLICATION_NOT_FOUND` | 发布记录不存在 |
| `RESOURCE_NOT_FOUND` | 资源不存在或无权访问 |
| `RSS_ITEM_NOT_FOUND` | 这条内容不存在或不属于 RSS 采集 |
| `RSS_SOURCE_NOT_FOUND` | RSS 源不存在 |
| `RUN_NOT_FOUND` | 流程不存在 |
| `SESSION_NOT_FOUND` | 会话不存在 / 创作会话不存在 |
| `SKILL_NOT_FOUND` | Skill 不存在或不可用 |
| `SKILL_RUN_NOT_FOUND` | Skill 执行记录不存在 |
| `SLOT_NOT_FOUND` | 配图槽位不存在 |
| `STRATEGY_NOT_FOUND` | 战略不存在 |
| `TAG_NOT_FOUND` | 标签不存在 |
| `TASK_NOT_FOUND` | 任务不存在 |
| `TEMPLATE_NOT_FOUND` | 没有这个模板 |
| `TOPIC_NOT_FOUND` | 没有这个选题 / 选题不存在 |
| `USER_NOT_FOUND` | 用户不存在 |
| `VERDICT_NOT_FOUND` | 线索判定不存在 |
| `VERSION_NOT_FOUND` | 正文版本不存在 |
| `VOICE_FEEDBACK_NOT_FOUND` | 反馈事件不存在 |
| `WORKSPACE_NOT_FOUND` | 工作区不存在或无权访问 |

### HTTP 409

| code | 说明 |
|---|---|
| `ALREADY_MEMBER` | 这个邮箱已经是工作区成员了 |
| `ASSET_ARCHIVED` | 已归档的资产不能修改 / 资产已归档，恢复后才能对话 |
| `ASSET_EMPTY` | 母资产还没有正文版本，不能生成变体 / 资产还没有正文版本，不能标记 READY |
| `ASSET_IN_USE` | 这篇资产还有下游产物引用，先删除产物再彻底删除 |
| `ASSET_NOT_ARCHIVED` | 资产未归档 |
| `ASSET_NOT_TRASHED` | 只能彻底删除回收站里的资产，请先移入回收站 / 资产不在回收站 |
| `BRIEF_UNREADABLE` | 这条消息里没有可用的简报 |
| `CANDIDATE_FAILED` | 这张候选图不可用 |
| `COLLECTION_EXISTS` | 集合名称已存在 |
| `CONTENT_ARCHIVED` | 已归档的内容不能审核 / 已归档的内容不能新增版本 |
| `CONTENT_HAS_NO_BODY` | 这篇内容还没有正文，先写点什么再提取 |
| `DECISION_NOT_PROPOSED` | 只有 PROPOSED 状态的决策可以审核 |
| `EMAIL_TAKEN` | 这个邮箱已经注册过了 |
| `IDEA_ARCHIVED` | 已归档的创意不能拒绝 / 已归档的创意不能编辑 / 已归档的创意不能采纳 |
| `IDEA_HAS_BRIEF` | 这条创意已经写了简报，删掉会连带删掉简报；先处理简报再删 |
| `IDEA_NOT_SELECTED` | 先采纳这个创意，再生成简报 |
| `IDEA_REJECTED` | 已拒绝的创意不能提升为选题 |
| `INVITE_ACCEPTED` | 这张邀请已经被使用过了 |
| `INVITE_PENDING` | 这个邮箱已经有一张待接受的邀请了 |
| `LAST_OWNER` | 工作区至少要有一个 OWNER |
| `MODEL_CONNECTION_NAME_TAKEN` | 同名模型连接已存在 |
| `NOT_ASSISTANT_MESSAGE` | 只能保存助手回答为资产 |
| `NOT_A_BRIEF` | 这不是一份可编辑的 Brief 资产 |
| `NOT_A_VARIANT` | 这篇资产不在任何变体组里 |
| `NO_ACTIVE_STRATEGY` | 没有生效中的战略（或其当前版本不存在），无法记录决策 / 没有生效中的战略，无法评估选题相关性；请先创建并激活一条战略 |
| `NO_ASSETS` | 至少需要导入一篇资产 |
| `NO_BRIEF` | 还没有确认过的简报，先让模型写一份 |
| `NO_CONTENT` | 这个会话还没有成稿，先按简报写一版正文 |
| `OAUTH_ALREADY_LINKED` | 该第三方账号已绑定其他用户 |
| `PILLAR_EXISTS` | 已经有同名支柱了 |
| `PROFILE_EXISTS` | 这个工作区已经有 IP Profile 了 |
| `PROFILE_VERSION_MISSING` | 当前版本快照缺失，无法增量修改，请整体提交一次 |
| `RSSHUB_NOT_CONFIGURED` | 尚未配置 RSSHub 实例。请设置 XING_RSSHUB_BASE 后重试。 |
| `RSS_SOURCE_COOLDOWN` | 刚抓取过，请稍后再试 |
| `RSS_SOURCE_EXISTS` | 这个 RSS 地址已经添加过了 |
| `RUN_CANCELLED` | 作品已中断，请重新开始一条作品 |
| `SESSION_ALREADY_GENERATED` | 这次会话已经出过创意；要重新生成请带 force=true（会替换未采纳的那批） |
| `SESSION_ALREADY_MINED` | 这次会话已经挖过信号；要重挖请带 force=true（会替换现有信号） |
| `SESSION_GENERATING` | 这次会话正在出题，等一下 |
| `SESSION_IDEAS_DECIDED` | 这次会话里已经有被采纳或拒绝的创意，不能再整批重生成 |
| `SESSION_MINING` | 这次会话正在挖掘，等一下 |
| `SESSION_NO_SIGNALS` | 这次会话还没有信号，先挖掘一次再出题 |
| `SESSION_NO_SOURCES` | 至少需要一批资产或一条选题调研 / 这次会话既没有资产，也没有关联选题 |
| `STEP_NOT_FOUND` | 上游环节还没有成功，不能重跑这一步 |
| `STRATEGY_ARCHIVED` | 已归档的战略不能新增版本 / 已归档的战略不能激活 |
| `TAG_EXISTS` | 同一维度下已存在同名标签 |
| `TASK_NOT_CANCELLABLE` | 任务已结束，无法取消 |
| `TASK_NOT_RETRYABLE` | 只有失败或已取消的任务可以重试；成功任务请新建任务 |
| `TEMPLATE_NAME_TAKEN` | 同名模板已存在 |
| `TOPIC_IN_USE` | 这篇选题已经选定并在写作中，不能直接删除；先处理它对应的资产 |
| `TOPIC_NOT_SELECTED` | 选题还没选定，不能重跑后续环节 |
| `TOPIC_NOT_USABLE` | 这条选题已被拒绝或过期 |
| `UPLOAD_MISSING` | 上传未完成或已过期 / 对象存储里没有这个文件，上传可能没完成或已过期 |
| `WORK_NOT_CANCELLABLE` | 作品当前状态不能中断 |
| `WORK_NOT_CANCELLED` | 只有已中断的作品可以重新开始 |

### HTTP 410

| code | 说明 |
|---|---|
| `INVITE_EXPIRED` | 邀请已过期，请让管理员重新发送 |

### HTTP 413

| code | 说明 |
|---|---|
| `FILE_TOO_LARGE` | 文件超过 20MB |

### HTTP 422

| code | 说明 |
|---|---|
| `ACL_DUPLICATE_GRANT` | 同一主体和权限不能重复授权 |
| `ACL_GRANTS_REQUIRED` | 共享资源至少需要一条授权 / 共享集合至少需要一条授权 |
| `ACL_SUBJECT_INVALID` | ROLE 授权必须且只能提供 role / USER 授权必须且只能提供 user_id |
| `ACL_SUBJECT_NOT_MEMBER` | 只能授权给工作区成员 |
| `BAD_CONTENT_ID` | content_id 不是合法 UUID |
| `BAD_FEEDBACK_ACTION` | action 只能是 CONSUME 或 REJECT |
| `BAD_VERSION_SOURCE` | API 新增版本的 source 只接受 human: 前缀 / API 新增版本的 source 只接受 human: 前缀（机器版本由 worker 写入） |
| `BASE_URL_NOT_ALLOWED` | Base URL 不能包含用户名或密码 / Base URL 不能指向内网或保留地址 / Base URL 必须以 https:// 或 http:// 开头 / Base URL 缺少主机名 / 非本机地址必须使用 https:// |
| `BASE_URL_REQUIRED` | 自定义厂商必须填写 Base URL |
| `BRIEF_PATCH_EMPTY` | 没有提交任何要改的字段 |
| `CANNOT_REMOVE_SELF` | 不能移除自己 |
| `CAPABILITY_REQUIRED` | 至少选择一种能力 |
| `CHAT_MODEL_REQUIRED` | Chat 连接必须填写模型名 / 只有 Chat 连接才能设置 fast/smart 模型 |
| `CONFIRM_IRREVERSIBLE` | 确认不可撤回；如果这条是错的，请删掉它，而不是取消确认 |
| `CONTENT_EMPTY` | 内容还没有版本，不能登记发布 |
| `CURRENT_PASSWORD_REQUIRED` | 请输入当前密码 |
| `DUPLICATE_CAPABILITY` | 能力不能重复 |
| `EMBEDDING_DIM_UNSUPPORTED` | 当前向量列与 HNSW 索引固定为 1024 维，Embedding 维度必须是 1024 |
| `EMBEDDING_MODEL_MISMATCH` | 模型名与连接配置不一致 |
| `EMBEDDING_MODEL_REQUIRED` | Embedding 连接必须填写模型名 |
| `EMBEDDING_NOT_SUPPORTED` | 该连接没有 Embedding 能力 |
| `EMPTY_FILE` | 文件是空的 |
| `EMPTY_NOTE` | 笔记内容不能为空 |
| `EMPTY_TEXT` | 文本为空，无法建立索引 |
| `EMPTY_UPDATE` | 没有要修改的字段 |
| `EVALUATE_INPUT_REQUIRED` | text 与 content_id 至少要给一个 |
| `FIELD_REQUIRED` | name 不能为空 |
| `FILE_TOO_LARGE` | 图片超过大小上限 |
| `INVALID_ANCHOR` | 内文配图不能落在相邻段落 / 锚点越界 |
| `INVALID_CURSOR` | 分页游标无效 |
| `INVALID_DISPLAY_NAME` | 显示名不能为空 |
| `INVALID_EMAIL` | 邮箱格式不正确 |
| `INVALID_NAME` | 连接名称不能为空 |
| `INVALID_PERIOD` | 开始日期不能晚于结束日期 |
| `INVALID_PLAN` | 内文配图需要 2~4 个槽位 / 配图方案必须且只能有一个封面 |
| `MODEL_CONNECTION_DISABLED` | 该连接当前不可用 |
| `NOTHING_TO_CHANGE` | 没有提供任何要修改的字段 |
| `NO_GOAL` | 先说一句要写什么，再生成简报 |
| `RUN_SOURCE_REQUIRED` | 必须且只能指定 topic_id 或 content_id |
| `SAME_PASSWORD` | 新密码不能和当前密码相同 |
| `SEGMENT_INDEX_MISMATCH` | 路径里的下标与请求体不一致 |
| `SESSION_AUDIENCE_REQUIRED` | 这条会话还没有受众：选题简报里没有，战略里也没有，请在创建时填写 |
| `TAG_INVALID` | 包含不存在或已归档的标签 |
| `TOO_MANY_TAGS` | 单资产最多 8 个标签 |
| `USE_PERMISSIONS_ENDPOINT` | 改为 SHARED 时请通过集合权限接口同时提交授权 |
| `VARIANT_PARAMS_INVALID` | source_asset_id 由服务端设置 |
| `VOICE_NO_SAMPLES` | 还没有可用来学习风格的正文（导入或定稿后会自动学习） |
| `WEAK_PASSWORD` | 密码不能全是数字 / 密码不能包含邮箱地址 / 这个密码太常见了，换一个 |
| `WORK_TOPIC_MISSING` | 这条作品没有选题，无法重新开始 |

### HTTP 500

| code | 说明 |
|---|---|
| `ASSET_EVENT_MISSING` | 资产证据落库失败 |
| `ATOM_SOURCE_MISSING` | 知识条目既没有知识资产也没有来源内容 |

### HTTP 502

| code | 说明 |
|---|---|
| `MAIL_DELIVERY_FAILED` | 邮件发送失败，请稍后重试 |
| `OAUTH_PROFILE_FAILED` | GitHub 返回的资料缺少用户 ID / 读取 GitHub 资料失败 |

### HTTP 503

| code | 说明 |
|---|---|
| `OAUTH_UNAVAILABLE` | 登录服务暂时不可用 |

---

<a id="sec-regenerate"></a>
## 附录 C：重新生成

```bash
# 仓库根目录
.venv/Scripts/python scripts/generate_api_doc.py
```

脚本会读取当前工作树中的 FastAPI 应用并覆盖 `docs/API.md`。它不连接数据库、不启动服务，只做应用装配与 OpenAPI 生成。新增路由模块后，记得在 `src/xing/api/v1/router.py` 中挂载，否则不会出现在文档里。
