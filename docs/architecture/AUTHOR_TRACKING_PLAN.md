# 作者追踪 / 爆款源适配（author tracking）开发计划

> 状态：**T0.1–T1.9 已落地**（T0.1–T1.9 全部完成；T1.10 的 ADR 见 `SOURCE_ADAPTER.md`）。本文件保留为任务拆分与分工的原始记录。
> 关联：`docs/architecture/CHASE_VIRAL.md`（一键追爆款）、`docs/architecture/BROWSER_PUBLISHING_P1.md`（browser-worker）。

## 1. 目标：要统一成的「一个业态」

一条「作者 → 作品 → 数据快照 → 追爆款」的流水线，跨平台共用同一个入口、同一套数据模型：

1. **作者主页 / 平台 id → 作品**：封面、文案、链接、发布时间、数据快照（指标）
2. **作品 → 视频 → 字幕 → 爆款分析**：下载 → `faster-whisper` → `viral.video_deconstruct` →
   `analyze_viral` → `viral_angles` → `generate_viral_draft`（全部复用既有 viral 链）
3. **关注作者 → 定时同步 → 新作品 / 指标变化** → `activity_events` → 可选自动追爆款

## 2. 架构：统一模型 + 插件化 adapter + 双执行面

```text
        ┌──────────── 桌面端：一个「作者追踪 / 追爆款」入口 ────────────┐
        │ 作者卡 · 作品网格 · 快照曲线 · [追爆款] · 登录态横幅            │
        └───────────────────────────────┬───────────────────────────────┘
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
          │ RSS·开放 API·媒体下载·    │   │ 抖音 / 公众号 / 小红书               │
          │ LLM·faster-whisper 转写   │   │ 已登录 Chrome + 拦截站点自己的 XHR   │
          └──────────────────────────┘   └────────────────────────────────────┘
                             │ 归一化成同一个 AuthorWorkItem
                             ▼
                  author_works / snapshots / viral_reports
```

- **领域层**：`tracked_authors` / `author_works` / `author_work_snapshots` / `author_sync_jobs`
  + `viral_reports.author_work_id`（与平台无关，见 §3）。
- **执行面（已有）**：
  - 服务端 worker（`src/xing/worker`）—— `@handler(task_type)` 任务队列 + `_maintenance` 定时循环；
  - 本机 browser-worker（`browser-worker/`）—— 已配对设备 + 专用 Chrome profile +
    `browser-agent` claim / heartbeat / complete 的 lease + fencing 协议。
- **能力表**（`src/xing/sources/registry.py`，T0.2）：每个平台一条 capability，声明
  transport（browser / http）、支持的能力、指标键、默认间隔、是否需要登录。
  新增平台 = 写一个 adapter + 加一行能力表，领域层 / UI / 调度不改。
- **MCP 只做最外层出口**（把 `add_tracked_author` / `list_author_works` / `chase_work`
  暴露给 agent），不做采集底座。

### 平台 × 通道（能力表）

| platform | transport | 作者作品 | 作品详情 | 媒体 | 指标 | 登录 | 备注 |
|---|---|---|---|---|---|---|---|
| `douyin` | browser | ✅（游客第 1 页；登录后翻页） | ✅ | ✅ | likes/comments/shares/saves | 抖音登录 | 实测：第二页起 `IDENTITY_LOGIN_REQUIRED` |
| `wechat_mp` | browser（mp 后台） | ✅（`searchbiz` → `appmsg list_ex`） | ✅ | —（视频暂不做） | ⚠️ 弱（阅读数拿不到） | 公众号管理员登录 | Phase 2 |
| `xiaohongshu` | browser | — | — | — | — | 小红书登录 | 暂缓 |
| `bilibili` / `youtube` | http | ✅ | ✅ | ✅ | ✅ | 可选 | Phase 3 |

## 3. 契约（T0 冻结；改动必须单独 PR）

### 3.1 表（`0106_author_tracking`）

**`tracked_authors`** — 一个 workspace 关注的一位作者

| 列 | 说明 |
|---|---|
| `workspace_id`, `platform`(`douyin`/`wechat_mp`), `platform_author_id` | 唯一键 `(workspace_id, platform, platform_author_id)` |
| `url`, `nickname`, `avatar_url`, `signature` | 资料快照（每次同步覆盖） |
| `follower_count`, `following_count`, `total_likes`, `work_count` | 资料指标快照 |
| `status` | `ACTIVE` / `AUTH_REQUIRED` / `ERROR` / `PAUSED` |
| `sync_interval_seconds` | 默认 21600，范围 900–604800 |
| `next_sync_at`, `last_sync_at`, `last_success_at` | 调度指针 |
| `consecutive_failures`, `last_error` | 连续失败 → 指数退避 |
| `auto_chase` | 新作品自动追爆款（默认 false） |

索引：`idx_tracked_authors_due (next_sync_at) WHERE status = 'ACTIVE'`、`idx_tracked_authors_workspace (workspace_id, created_at DESC)`。

**`author_works`** — 作者的作品

| 列 | 说明 |
|---|---|
| `author_id`, `platform_work_id`, `url` | 唯一键 `(author_id, platform_work_id)`（upsert 键） |
| `title`, `description`, `tags`(jsonb), `published_at`, `duration_ms`, `media_kind`(`video`/`images`/`article`), `is_pinned` | 内容 |
| `cover_key` | MinIO 对象键（外链签名会过期，务必拷贝） |
| `media_urls` | jsonb：`{video_url, video_urls[]}`（短时效签名 URL） |
| `is_available`, `first_seen_at`, `last_seen_at` | 存活 & 首次/最近出现 |

索引：`idx_author_works_author_published (author_id, published_at DESC)`、`idx_author_works_workspace_created (workspace_id, created_at DESC)`。

**`author_work_snapshots`** — 每次同步一条指标快照

`work_id`, `captured_at`, `stats` jsonb（**通用指标键**：`likes` / `comments` / `shares` / `saves` / `views`）, `source`(`SYNC`/`MANUAL`)
索引：`idx_author_work_snapshots_work_captured (work_id, captured_at DESC)`。

**`author_sync_jobs`** — browser-worker 领取的同步任务（同 `browser_collection_jobs` 的 lease + fencing）

`author_id`, `platform_account_id`, `device_id`, `state`(`SCHEDULED`/`COLLECTING`/`SUCCEEDED`/`FAILED`/`CANCELLED`),
`reason`(`MANUAL`/`SCHEDULE`/`BACKFILL`), `page_limit`(1–20), `cursor`, `lease_id`, `fencing_token`,
`lease_expires_at`, `heartbeat_at`, `attempt_count`, `result_summary`, `error_code`, `error_message`, `completed_at`

索引 / 约束：
- **partial unique** `author_sync_jobs_one_open_per_author (author_id) WHERE state IN ('SCHEDULED','COLLECTING')`
- `idx_author_sync_jobs_claim (device_id, created_at) WHERE state = 'SCHEDULED'`
- `idx_author_sync_jobs_workspace (workspace_id, state)`

**`viral_reports`** 新增 `author_work_id uuid NULL` → `author_works(id) ON DELETE SET NULL`；
索引 `idx_viral_reports_author_work (author_work_id) WHERE author_work_id IS NOT NULL`。

**RLS**：4 张表都有 `workspace_policy`（成员）+ `worker_scoped_access`（`xing_worker_scoped`）+
`agent_policy`（`xing_app` + `app.browser_agent='on'`；`author_sync_jobs` 另校验 `device_id`）；
`activity_events` 追加 `activity_events_agent_policy`（一条新作品事件由浏览器 agent 会话写入）。

### 3.2 browser-agent 协议（新增 3 个端点）

```text
POST /api/v1/browser-agent/author-sync/claim                        → ClaimedAuthorSyncJobOut | null
POST /api/v1/browser-agent/author-sync/{job_id}/heartbeat           {lease_id, fencing_token}
POST /api/v1/browser-agent/author-sync/{job_id}/complete            → AuthorSyncCompleteOut
```

`ClaimedAuthorSyncJobOut`：`id, workspace_id, author_id, platform, platform_author_id, author_url,
page_limit, cursor, lease_id, fencing_token, lease_expires_at, account: PlatformAccountOut`

`AuthorSyncCompleteIn`：`lease_id, fencing_token, outcome: SUCCEEDED|FAILED, profile?, items[], has_more, cursor?, error_code?, error_message?`

`AuthorWorkItem`（browser-worker 归一化后的统一结构）；`AuthorWorkStats` 的键固定为
`likes/comments/shares/saves/views`（抖音的 `digg_count` → `likes` 等由 adapter 映射）：

```jsonc
{
  "work_id": "7718419648505398651",
  "url": "https://www.douyin.com/video/7718419648505398651",
  "title": "双休我来了",
  "description": "双休我来了",
  "cover_url": "https://...",
  "duration_ms": 9078,
  "published_at": "2026-12-12T14:10:15+08:00",
  "media_kind": "video",
  "is_pinned": false,
  "tags": ["..."],
  "stats": {"likes": 3230, "comments": 35, "shares": 107, "saves": 183, "views": null},
  "media": {"video_url": "https://...", "video_urls": ["https://..."]}
}
```

错误码 / outcome：`AUTH_REQUIRED`（登录失效/跳登录页）/ `LAYOUT_CHANGED`（DOM 或接口名变了）/
`RISK_BLOCKED`（验证码/风控）/ `TIMEOUT`。

### 3.3 REST API（T1.3 实现）

```text
POST   /api/v1/workspaces/{ws}/authors                        {url | platform_author_id, sync_interval_seconds?, auto_chase?}
GET    /api/v1/workspaces/{ws}/authors                         → list[AuthorOut]
GET    /api/v1/workspaces/{ws}/authors/{author_id}             → AuthorDetailOut
PATCH  /api/v1/workspaces/{ws}/authors/{author_id}             {sync_interval_seconds?, auto_chase?, status?: ACTIVE|PAUSED}
DELETE /api/v1/workspaces/{ws}/authors/{author_id}
POST   /api/v1/workspaces/{ws}/authors/{author_id}/sync        → AuthorSyncQueuedOut {job_id}
GET    /api/v1/workspaces/{ws}/authors/{author_id}/works       → AuthorWorksPageOut {items, next_cursor}
GET    /api/v1/workspaces/{ws}/authors/{author_id}/works/{work_id}/snapshots → list[AuthorWorkSnapshotOut]
POST   /api/v1/workspaces/{ws}/authors/{author_id}/works/{work_id}/chase    → AuthorChaseOut {report_id, task_id}
```

### 3.4 settings（T0.2 落）

| setting | 默认 | 说明 |
|---|---|---|
| `author_sync_enabled` | `False` | 总开关（全部任务合完再开） |
| `author_sync_batch_size` | `10` | 每轮调度最多排几个到期作者 |
| `author_sync_default_interval_seconds` | `21600` | 默认 6 小时 |
| `author_sync_min_interval_seconds` | `900` | 下限 15 分钟 |
| `author_sync_max_pages` | `10` | 单次 backfill 最大页数（每页 20 条） |
| `author_sync_page_size` | `20` | |
| `author_sync_lease_seconds` | `300` | 任务租约 |

## 4. 任务清单（每个 = 1 个 PR）

| ID | 任务 | 写集（只碰这些文件） | 依赖 | 量 |
|---|---|---|---|---|
| **T0.1** | 数据契约：`0106_author_tracking` 迁移 + `models/author.py` + `schemas/author.py` + `schemas/browser_author_sync.py` | `alembic/versions/0106_*.py`、model/schema 新文件、`models/__init__.py`、`models/viral.py`（加列） | — | M |
| **T0.2** | 能力表 + settings + `.env.example` + TS 契约 | `src/xing/sources/registry.py`、`core/config.py`、`.env.example`、`browser-worker/src/adapters/author-sync/contract.ts` | T0.1 | S |
| **T1.1** | `author_service`：CRUD + `enqueue/claim/heartbeat/complete` + snapshot 去重 + 新作品事件 + 续页 + 退避 | `services/author_service.py` 新文件 + 测试 | T0 | L |
| **T1.2** | browser-agent 3 个协议路由（claim/heartbeat/complete）+ 设备能力校验 | `api/v1/browser_agent/router.py` | T1.1 | S |
| **T1.3** | 用户侧 REST API（`/workspaces/{ws}/authors` 全套）+ 注册路由 + `make apidoc` | `api/v1/creation/authors.py` 新文件、`api/v1/router.py`、`docs/API.md` | T1.1 | M |
| **T1.4** | browser-worker：`DouyinAuthorSync.ts`（打开作者主页 → 截 `/aweme/v1/web/aweme/post/` → 滚动翻页 → 归一化）+ `AgentClient`/`WorkerRunner` 接线 + fixture 测试 | `browser-worker/src/adapters/douyin/*`、`control-plane/{AgentClient,WorkerRunner}.ts`、`browser-worker/test/*` | T0 | L |
| **T1.5** | worker 调度：`_schedule_author_sync` 挂进 `_maintenance`（照 `_schedule_rss`） | `worker/main.py` | T1.1 | S |
| **T1.6** | 追爆款 ingest：`ingest_author_work` handler（视频 URL → MinIO → 建 viral_report → 排 `transcribe_viral_video`）+ `create_report_from_author_work` + chase 路由 | `viral/handler.py`、`viral/media.py`(新)、`services/viral_service.py`、`authors.py` 追加 1 个路由 | T1.1、T1.3 | M |
| **T1.7** | desktop：`api/authors.ts` + `/authors` 列表/添加页（≤600 行）+ 路由 + 侧栏「作者追踪」 | `desktop/src/api/authors.ts`、`views/AuthorsView.vue`、router/sidebar | T1.3 | M |
| **T1.8** | desktop：作者详情页（作品网格 + 快照 + 「追爆款」 + AUTH_REQUIRED 横幅） | `views/AuthorDetailView.vue` 等 | T1.3 | M |
| **T1.9** | 端到端集成测试 + 真实 fixture（实测抖音响应脱敏） | `tests/test_author_tracking_flow.py`、fixtures | T1.1–T1.6 | M |
| **T1.10** | ADR：`docs/architecture/SOURCE_ADAPTER.md` | docs | T0 | S |

**DoD（每个任务都适用）**：`make test` / `make lint` / `make typecheck` / `make contract-check` 全绿；
新增行为有单测；不碰别人写集里的文件。

**验收要点（摘要）**

- T1.1：claim → complete → works → snapshot 全链；fencing 过期的重复提交 409；`AUTH_REQUIRED` 转状态并退避；
  新作品写 `activity_events` 去重；`has_more` 续排 `BACKFILL` job。
- T1.2：设备 token 鉴权；未声明 `author_sync` 能力的设备领不到任务。
- T1.4：fixture 归一化测试 + 真机手工跑一次（PR 里贴日志）。
- T1.5：只有到期 ACTIVE 作者会被排；`author_sync_enabled=False` 时不动。
- T1.6：用 stub ASR 跑通：作品 → report → `transcribe_viral_video` 已入队。
- T1.7/T1.8：`desktop npm run build` 过 + `make frontend-api-check` 过。

## 5. 依赖图与并行批次

```text
T0.1 ──► T0.2 ─────────────────────────────────────────────┐
  │                                                          │
  ├─► T1.1 author_service ──┬─► T1.2 browser-agent routes   │
  │                          ├─► T1.3 authors REST API ──┬─► T1.7 desktop 列表页
  │                          │                            ├─► T1.8 desktop 详情页
  │                          ├─► T1.5 worker 调度器        └─► T1.6 追爆款 ingest+chase
  │                          └──────────────(T1.6)
  └─► T1.4 browser-worker 抖音 adapter（只依赖 T0，可最早并行）
T1.9 端到端集成测试 ◄── T1.1~T1.6 全部合完
T1.10 ADR 文档（随时可写）
```

| 批次 | 并行任务 |
|---|---|
| Wave 1（串行，1 人） | T0.1 → T0.2 |
| Wave 2（并行） | T1.1、T1.4、T1.10 |
| Wave 3（并行） | T1.2、T1.3、T1.5（都只等 T1.1） |
| Wave 4（并行） | T1.6、T1.7、T1.8（都只等 T1.3） |
| Wave 5 | T1.9 集成 + 修 bug |

分工建议（4 人）：A = T1.1 → T1.2 → T1.6；B = T1.4（+ T1.9）；C = T1.10 → T1.3 → T1.5；
D =（等 T1.3）→ T1.7、T1.8。

## 6. 合并纪律

- 分支：`codex/<任务ID>-<slug>`（如 `codex/t1.4-douyin-author-sync`）；每个 PR 只碰本表写集。
- **公共文件单一所有者**：`api/v1/router.py` → T1.3；`worker/main.py` → T1.5；
  `WorkerRunner.ts` / `AgentClient.ts` → T1.4；`core/config.py` → T0.2；他人只读。
- 契约（字段名 / 枚举 / 端点）冻结后，改动需先提独立 PR 并 @ 全部人。
- 迁移只有 `0106` 一个；之后要加列，新开 `0107_*` 单独协调。
- `author_sync_enabled` 默认 `False` —— 任何中间态合并到 main 都不影响线上。
- 开工前先把 `feat/viral-loop` 上那批并发改动收敛到 main（与 `viral_service.py` 有重叠）。

## 7. 后续阶段（占位）

| 阶段 | 任务 |
|---|---|
| **Phase 2 公众号** | T2.1 `WechatAuthorSync.ts`（mp 后台 `searchbiz` + `appmsg list_ex`，走 WECHAT profile）；T2.2 公众号文章 chase（复用 `_parse_wechat` 文本链）；T2.3 能力表加 `wechat_mp` + UI 平台选择 |
| **Phase 3 开放平台** | T3.1 HTTP 执行面 adapter（B 站 WBI）；T3.2 YouTube（yt-dlp）；T3.3 MCP 出口（把 add/list/chase 暴露给 agent） |