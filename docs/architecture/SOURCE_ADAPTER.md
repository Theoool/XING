# 爆款源适配（source adapter）ADR

> 状态：已落地（T0.1–T1.9）
> 关联：`docs/archive/AUTHOR_TRACKING_PLAN.md`（开发计划 / 任务拆分）、`docs/archive/CHASE_VIRAL.md`（一键追爆款）、`BROWSER_PUBLISHING_P1.md`（browser-worker）

## 1. 背景与结论

需求三条：① 作者主页 → 全部作品（封面、数据快照、链接、文字内容）；② 链接 → 视频、字幕、爆款分析；③ 追踪作者动态。

候选路线有三条：**MCP 统一配置** / **全浏览器** / **统一模型 + 插件化 adapter**。
结论选第三条：

- **统一领域模型**（Author / Work / Snapshot / Report）+ **每平台一个 adapter**（声明 transport）
  + **双执行面**（服务端 worker 的 HTTP 面 + 本机 browser-worker 的浏览器面）。
- **MCP 只做最外层出口**（把 add / list / chase 暴露成工具给 agent），不做采集底座。

理由：

- MCP 只解决「工具调用」，不解决 schema 归一化、调度、去重、快照、退避、租约；还会把 LLM 的
  不确定性引入采集链路。
- 「全浏览器」在开放接口（B 站 / YouTube / RSS）上是浪费；但**登录态为主、签名重的平台**
  （抖音、公众号、小红书）上浏览器是最稳的通道——截页面自己发出的 XHR，不碰 `a_bogus` 之类的签名。
- adapter 框架把平台差异关进 adapter 里，领域层 / 调度 / UI **零平台代码**。

## 2. 架构总览

```text
        ┌──────────── 桌面端：一个「作者追踪 / 追爆款」入口 ─────────────┐
        │ /authors 作者卡 · /authors/:id 作品网格 · 快照 · [追爆款]       │
        └───────────────────────────────┬──────────────────────────────┘
                                        │ REST
                     ┌──────────────────▼──────────────────┐
                     │  领域层（与平台无关）                 │
                     │ tracked_authors / author_works /     │
                     │ author_work_snapshots /              │
                     │ author_sync_jobs / viral_reports     │
                     └───────┬────────────────────┬─────────┘
                             │ 调度 next_sync_at   │ author sync job
          ┌──────────────────▼──────┐   ┌─────────▼──────────────────────────┐
          │ 服务端 worker（HTTP 面）  │   │ 本机 browser-worker（浏览器面）      │
          │ 调度 · 媒体下载 · 转写 ·  │   │ 抖音（登录态 Chrome）                │
          │ LLM 分析                  │   │ /aweme/v1/web/aweme/post/ 响应截获   │
          └──────────────────────────┘   └────────────────────────────────────┘
                             │ 归一化成同一个 AuthorWorkItem
                             ▼
                  author_works / snapshots / viral_reports
```

三块拼图：

| 层 | 位置 | 作用 |
|---|---|---|
| 领域模型 | 迁移 `0106_author_tracking`、`models/author.py` | 与平台无关的表：作者 / 作品 / 快照 / 同步任务 |
| 能力表 | `src/xing/sources/registry.py` | 每平台一行 `SourceCapability`：transport、能力开关、指标键、节奏、登录要求 |
| 双执行面 | `src/xing/worker`（HTTP 面）、`browser-worker`（浏览器面） | 领域层只发「同步任务」，谁去执行由 transport 决定 |

## 3. 领域模型（迁移 `0106_author_tracking`）

| 表 | 关键列 / 约束 |
|---|---|
| `tracked_authors` | `workspace_id, platform('douyin'/'wechat_mp'), platform_author_id`（唯一）；资料快照（nickname/avatar/signature/follower_count/work_count/…）；`status`(`ACTIVE`/`AUTH_REQUIRED`/`ERROR`/`PAUSED`)；`sync_interval_seconds`（900–604800）；`next_sync_at/last_sync_at/last_success_at`；`consecutive_failures/last_error`；`auto_chase`。索引 `idx_tracked_authors_due (next_sync_at) WHERE status='ACTIVE'` |
| `author_works` | `author_id, platform_work_id`（唯一，upsert 键）；`url/title/description/tags/published_at/duration_ms/media_kind/is_pinned`；`cover_key`（MinIO）；`media_urls` jsonb `{video_url, video_urls[]}`（短时效签名 URL）；`is_available/first_seen_at/last_seen_at` |
| `author_work_snapshots` | `work_id, captured_at, stats` jsonb（通用键 likes/comments/shares/saves/views）、`source`(`SYNC`/`MANUAL`) |
| `author_sync_jobs` | `author_id, platform_account_id, device_id, state, reason(MANUAL/SCHEDULE/BACKFILL), page_limit(1–20), cursor, lease_id, fencing_token, lease_expires_at, heartbeat_at, attempt_count, result_summary, error_code/error_message`；**partial unique：同一作者同时只有一个未完成任务** |
| `viral_reports` | 新增 `author_work_id` → `author_works(id) ON DELETE SET NULL`（从作品追爆款的回链） |

RLS 三条通道：`*_workspace_policy`（成员）、`*_worker_scoped_access`（`xing_worker_scoped` 租户事务）、
`*_agent_policy`（`xing_app` + `app.browser_agent='on'`；`author_sync_jobs` 另校验 `app.browser_device_id`）；
`activity_events` 追加 `activity_events_agent_policy`（新作品事件由浏览器 agent 会话写入）。

## 4. Adapter 契约

### 4.1 归一化结构 `AuthorWorkItem`

browser-worker 只回传**归一化后**的结构（`schemas/browser_author_sync.py` / `browser-worker/src/adapters/author-sync/contract.ts` 同形）：

```jsonc
{
  "work_id": "7718419648505398651",
  "url": "https://www.douyin.com/video/7718419648505398651",
  "title": "双休我来了",
  "description": "双休我来了",
  "cover_url": "https://...",
  "duration_ms": 9078,
  "published_at": "2026-12-12T06:10:15.000Z",
  "media_kind": "video",          // video | images | article
  "is_pinned": false,
  "tags": ["双休"],
  "stats": {"likes": 3230, "comments": 35, "shares": 107, "saves": 183},
  "media": {"video_url": "https://...", "video_urls": ["https://..."]}
}
```

- **通用指标键**：`likes / comments / shares / saves / views`。adapter 负责把平台字段映射过来
  （抖音：`digg_count → likes`、`comment_count → comments`、`share_count → shares`、
  `collect_count → saves`）。
- **缺的指标 = 不填 / null，绝不用 0 冒充**。抖音 web 接口 `play_count` 常为 0（不公开）→ 不当成 views。

### 4.2 能力表 `SourceCapability`（`src/xing/sources/registry.py`）

| 字段 | 含义 |
|---|---|
| `platform` / `label` | 平台 id（与 `AuthorPlatform` 字面量一致）/ 展示名 |
| `transport` | `browser`（本机 browser-worker）或 `http`（服务端 worker） |
| `supports_author_works` / `supports_media` | 能力开关（UI 按它承诺） |
| `metric_keys` | 该平台能给出的通用指标键（子集 of `METRIC_KEYS`） |
| `requires_login` | 是否依赖登录态 |
| `default_interval_seconds` / `min_interval_seconds` | 平台级同步节奏（还要过全局 `author_sync_*` 设置） |
| `max_pages_per_sync` | 单次 backfill 最大页数（每页 20 条） |

当前登记：`douyin`（browser，likes/comments/shares/saves，requires_login，21600 / 900 / 10）、
`wechat_mp`（browser，Phase 2）。

### 4.3 browser-agent 协议（claim / heartbeat / complete）

```text
POST /api/v1/browser-agent/author-sync/claim                → ClaimedAuthorSyncJobOut | null
POST /api/v1/browser-agent/author-sync/{job_id}/heartbeat   {lease_id, fencing_token} → lease_expires_at
POST /api/v1/browser-agent/author-sync/{job_id}/complete    AuthorSyncCompleteIn → {job_id, state, attempt_count}
```

- 设备令牌鉴权（`Authorization: Bearer <device token>`）→ RLS 绑到 workspace + device_id。
- `lease_id` + `fencing_token`：过期/不匹配的提交一律 409 `AUTHOR_SYNC_LEASE_LOST`；租约过期可被回收
  （`MAX_SYNC_ATTEMPTS = 3`）。
- `AuthorSyncCompleteIn`：`outcome: SUCCEEDED | FAILED`、`profile?`、`items[]`、`has_more`、`cursor?`、
  `error_code?`、`error_message?`。
- 错误码：`AUTH_REQUIRED`（登录失效/跳登录页）、`LAYOUT_CHANGED`（页面/接口改名）、
  `RISK_BLOCKED`（验证码/风控）、`TIMEOUT`。
- 同一作者同时只有一个未完成任务：DB partial unique index 兜底，`enqueue_author_sync` 遇已有未完成任务返回 None。

### 4.4 TS adapter 接口（browser-worker）

```ts
export interface AuthorSyncAdapter {
  readonly platform: string;
  readonly version: string;
  sync(session: DedicatedChromeSession, context: AuthorSyncAdapterContext): Promise<AuthorSyncResult>;
}
```

`AuthorSyncAdapterContext`: `jobId / platformAuthorId / authorUrl / pageLimit / cursor / onProgress?`。
`AuthorSyncResult`: `outcome / profile? / items / has_more / cursor? / error_code? / error_message?`。

## 5. 同步生命周期

1. **添加**：`POST /workspaces/{ws}/authors {url}` → `author_service.create_tracked_author`
   （解析 `douyin.com/user/<sec_uid>`）→ 落 `tracked_authors(ACTIVE, next_sync_at=now)` →
   若 workspace 有对应 `platform_accounts`（`DOUYIN`）→ 立即排一个 `MANUAL` job（`page_limit=1`）。
2. **调度**：worker `_maintenance` 的 `_schedule_author_sync`（`author_sync_enabled` 默认 **false**）→
   `enqueue_due_author_sync` 扫 `status='ACTIVE' AND next_sync_at <= now` → 建 `SCHEDULE` job；
   `next_sync_at = now + jitter(interval)`（±10%，按 author id 确定性抖动）。没有可用 platform account
   的作者被推后 `author_sync_min_interval_seconds`。
3. **领取/执行**：browser-worker `runWorkerLoop` → `claimAuthorSync` → `douyinAuthorSync.sync`：
   开作者主页 → `page.on('response')` 截 `/aweme/v1/web/aweme/post/` 与
   `/aweme/v1/web/user/profile/other/` → 滚到底翻页直到 `pageLimit` 或 `has_more=false` → 归一化 → complete。
4. **完成**（`complete_author_sync`）：
   - upsert `author_works`（`author_id + platform_work_id`）；写 `author_work_snapshots`（同值去重）；
   - 新作品 → `activity_events`（`source='douyin_author'`, `event_type='author.new_work'`, 去重 key）
   - 成功：`last_success_at`、`consecutive_failures=0`、`next_sync_at` 推到下一周期；`AUTH_REQUIRED` 状态复位 ACTIVE
   - 若 `has_more && page_limit > 1` → 续排 `BACKFILL` job（`page_limit-1`，`cursor=max_cursor`）→ 深翻页
   - 失败：`consecutive_failures+1`；`code == AUTH_REQUIRED` → `status=AUTH_REQUIRED`；
     `next_sync_at = now + backoff`（连续 ≥2 次失败起 ×2 指数退避，封顶 8 小时）。
5. **退避**：`_backoff(interval, failures)`：`failures < 2` 用原间隔；否则 `min(8h, interval * 2^(failures-1))`。

## 6. 作者作品 → 追爆款（2026-12 下线）

> 追爆款（`viral.*` / `viral_service` / chase 路由 / `auto_chase`）已按产品方向停掉并删代码，
> 本节仅记录下线前的链路；作者追踪本体（同步、作品、快照、正文/口播稿）不受影响。

```text
POST /workspaces/{ws}/authors/{author_id}/works/{work_id}/chase  → 202 {report_id, task_id}
        │ viral_service.create_report_from_author_work（同一作品重复追幂等）
        ▼
   viral_reports (media_kind=VIDEO, author_work_id=work.id, platform=author.platform,
                  source_url=work.url, title/body/author/metrics=最新快照 + age_hours)
        │ VIDEO → 排 ingest_author_work（report.video_task_id 先指向它）
        ▼
   ingest_author_work（worker）
     media_urls.video_url/video_urls → download_author_work_video（抖音 CDN host 白名单、UA+Referer、
     viral_video_max_mb 上限）→ MinIO viral-video/{ws}/{uuid}.mp4 → media_key/mime/size →
     排 transcribe_viral_video（report.video_task_id = 转写任务）
        ▼
   transcribe_viral_video → viral_video_structure → analyze_viral → viral_angles → generate_viral_draft
        ▼
   contents(DRAFT) + content_versions(v1)   （复用既有 viral 链，零改动）
```

- 无视频直链的作品 → `media_kind=TEXT`，直接排 `analyze_viral`（现有文本链）。
- 视频下载失败是可重试错误；无直链 → `NonRetryableError`（`AUTHOR_WORK_MEDIA_MISSING`）。

## 7. 新增一个平台要做的（清单）

1. `src/xing/sources/registry.py`：`SOURCE_CAPABILITIES[platform] = SourceCapability(...)`。
2. 写 adapter：`browser-worker/src/adapters/<platform>/<Platform>AuthorSync.ts`，实现 `AuthorSyncAdapter`，
   把平台字段映射成通用指标键。
3. `WorkerRunner.executeAuthorSyncJob`：`job.platform → adapter` 分派；`AGENT_CAPABILITIES.author_sync` 加平台名。
4. `author_service._ACCOUNT_PLATFORM`：加 `platform → platform_accounts.platform` 映射（大写枚举）。
5. 迁移：`tracked_authors.platform` / `author_works.platform` 的 CHECK 需包含新值（0106 已含 `douyin`,
   `wechat_mp`；新平台另开 `0107_*`）。
6. 前端 `PLATFORM_TEXT` 等映射。
7. 测试：归一化 fixture 测试（`browser-worker/test/*.test.mjs`）+ service 测试 + e2e。
8. `scripts/worker_role.sql`：若 worker 需要新表的权限。

## 8. MCP 的位置

只做**对外工具层**：把 `add_tracked_author / list_author_works / chase_author_work` 暴露成 MCP tools
（给 Claude / Codex 等 agent 用），**不做采集底座**——采集要确定性、可调度、可重试、可观测。

## 9. 已落地清单（文件地图）

| 任务 | 交付 |
|---|---|
| T0.1 | `alembic/versions/0106_author_tracking.py`、`models/author.py`、`schemas/author.py`、`schemas/browser_author_sync.py`、`tests/test_author_contract.py` |
| T0.2 | `sources/registry.py`、`core/config.py`（7 个 `author_sync_*` settings）、`.env.example`、`browser-worker/.../author-sync/contract.ts`、`tests/test_source_registry.py` |
| T1.1 | `services/author_service.py`（CRUD / enqueue / claim · heartbeat · complete / 快照 / 事件 / 续页 / 退避）、`tests/test_author_service.py` |
| T1.2 | `api/v1/browser_agent/router.py` 三个 author-sync 端点、`BrowserPlatformName` 加 `DOUYIN`、`tests/test_author_agent_routes.py` |
| T1.3 | `api/v1/creation/authors.py` + `api/v1/creation/router.py`、`docs/API.md`、`tests/test_authors_api.py` |
| T1.4 | `adapters/douyin/DouyinNormalize.ts`、`DouyinAuthorSync.ts`、`AgentClient` / `WorkerRunner` 接线、`browser-worker/test/douyin-author-sync.test.mjs` |
| T1.5 | `worker/main.py` `_schedule_author_sync`、`scripts/worker_role.sql` 授权 |
| T1.6 | `viral/media.py`、`viral_service.create_report_from_author_work` / `queue_video_transcribe`、`handler.ingest_author_work`、chase 路由、`tests/test_author_chase.py` |
| T1.7 | `desktop/src/api/authors.ts`、`views/AuthorsView.vue`、`router.ts`、`SideRail.vue` |
| T1.8 | `views/AuthorDetailView.vue`、`ViralView.vue` 的 `?report=` 自动打开 |
| T1.9 | `tests/test_author_tracking_e2e.py`（作者→同步→作品→chase→字幕→结构→分析→角度→成稿 全链） |

## 10. 已知限制与后续

- **抖音游客只给作者作品第 1 页**：翻页（`has_more`）需要已登录的专用 Chrome；`AUTH_REQUIRED` 时前端横幅提示重新登录。
- **`auto_chase`（T2.3）**：`complete_author_sync` 提交后若 `author.auto_chase` 为真，对本次新作品逐个建追爆款报告
  （每次最多 `AUTO_CHASE_MAX_PER_SYNC=3` 条），走 `WorkerSession`（browser-agent 的 RLS 上下文写不了 `viral_reports`）；
  失败只记 `author.auto_chase_failed` 日志，不影响同步提交。
- **公众号（Phase 2）**：`wechat_mp` 能力 + `WechatAuthorSync.ts`：取 mp 后台 token，fakeid 支持
  显式 id / 文章链接 `__biz` / 无 `__biz` 的短链（worker 打开文章页提取 `biz` 与昵称）/ 只给名称
  （worker 调 mp 后台 `searchbiz` 按名称搜索，并回传 profile 昵称 / 头像 / 签名）。`pending:` 占位由
  `complete` 的 `resolved_author_id` 回写为真实 fakeid；`appmsg?action=list_ex` 每页 5 条
  `app_msg_list` 归一化成 `media_kind=article` 的 `AuthorWorkItem`。
  **未做**：阅读数 / 点赞数（公众号无公开接口，`stats` 留空）。
- **公众号文章补全文（T2.2）**：无视频的文本型作品在 chase 时用 `fetch_viral_link`（`_parse_wechat`）
  补正文 / 作者，解析失败退回摘要，再走既有 `analyze_viral` 文本链。
- **开放平台走 HTTP 面（Phase 3）**：B 站 WBI、YouTube yt-dlp。
- 视频直链为抖音 CDN 短时效签名 URL；`ingest_author_work` 失败重试时若已过期需重新同步作品。
- 前端快照曲线（仅列表文字）尚未画图。