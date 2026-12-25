# RSS 采集与新闻源监控

后端提供三块能力：

1. **RSS 源管理**：增删改查、暂停/恢复、关键词过滤、抓取间隔。
2. **定时采集器**：worker 维护协程扫描到期源，入队 `collect_rss` 任务。
3. **新闻源监控**：采集运行历史、成功/失败计数、最近错误、队列积压。

采集结果不新建新闻表，而是 upsert 到 `external_events`。因此已有的事件列表、
热点排序、全文检索和幂等键继续复用。

## 数据模型

| 表 | 作用 |
|---|---|
| `rss_sources` | 工作区订阅：名称、URL、过滤词、启用状态、`next_run_at`、`feed_id`、分发水位 `feed_synced_at` |
| `rss_feeds` | URL 级 canonical feed：ETag / Last-Modified、最后抓取/成功/变更时间、失败退避、单飞租约 |
| `rss_feed_items` | 解析后的公共条目缓存：按 `(feed_id, external_id)` 去重，内容变化才推进 `updated_at` |
| `rss_fetch_runs` | 每个订阅的观测记录：耗时、HTTP 状态、解析/新建/更新/丢弃条数、错误 |
| `external_events.rss_source_id` | 反查材料来自哪个源；普通 ingest / 搜索结果为空 |

`rss_feeds` / `rss_feed_items` 是全局公共内容缓存，不含租户数据，不启用 RLS；
订阅与事件归属仍在 `rss_sources` / `external_events`，由既有 RLS 守卫。
`rss_fetch_runs` 由 worker 写、应用侧只读，请求线程不能篡改监控历史。

## 接口

所有路径都在 `/api/v1/workspaces/{workspace_id}/rss` 下。写操作需要
`event:write`，读操作对 workspace 成员开放。

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/sources` | 源列表，支持 `status` / `state` / `q` |
| POST | `/sources` | 添加源 |
| POST | `/sources/batch` | 批量处理选中源：`PAUSE` / `RESUME` / `DELETE` / `COLLECT`（1–500 个，自动去重） |
| GET | `/sources/{id}` | 源详情 |
| PATCH | `/sources/{id}` | 修改名称、URL、间隔、暂停/恢复、关键词 |
| DELETE | `/sources/{id}` | 删除源（运行记录级联删除，事件保留但源指针置空） |
| POST | `/sources/{id}/collect` | 立即入队采集，返回任务 |
| POST | `/collect-due` | 把当前 workspace 到期源入队；可给外部 cron 调用 |
| GET | `/runs` | 采集运行记录（键集分页） |
| GET | `/sources/{id}/runs` | 单源运行记录 |
| GET | `/stats` | 监控摘要：源状态、失效数（`sources_invalid`）、到期数、任务数、24h 运行/入库数、最近错误 |

### 源状态（`state`，派生字段）

| 值 | 含义 | 可执行操作 |
|---|---|---|
| `ACTIVE` | 启用且无连续失败 | 刷新、编辑、暂停、删除 |
| `FAILING` | 仍有连续失败计数但尚未自动暂停 | 刷新、编辑、暂停、删除 |
| `INVALID` | 连续失败达到 `RSS_AUTO_PAUSE_AFTER_FAILURES`，被系统自动暂停（失效） | 恢复（`RESUME`/PATCH `ACTIVE`，清零失败并重新调度）、编辑 URL、删除 |
| `PAUSED` | 用户手动暂停 | 恢复、编辑、删除 |

`GET /sources?state=INVALID` 只返回失效源；`POST /sources/batch` 对上述任意状态均可执行。
批量 `COLLECT` 把选中源合并进一个 `collect_rss` 任务（`input.source_ids`，`force=true`）；
不存在的 ID 计入 `skipped`，不会让整批失败。批量删除同样遵守跨工作区副本同步，
已采集事件与已导入资产保留。

采集任务也能通过通用任务接口查看：

```
GET /workspaces/{workspace_id}/tasks?task_type=collect_rss
```

## 调度与重试

- `rss_sources.next_run_at` 是订阅级定期依据。worker 每
  `RSS_SCHEDULER_INTERVAL_SECONDS`（默认 30 秒）扫一次到期源。
- 到期扫描使用 `FOR UPDATE SKIP LOCKED`；多个 worker 进程同时跑也不会重复入队。
- **批处理**：同一工作区一轮到期的多个源合并进一个 `collect_rss` 任务
  （`input.source_ids`），任务内按 `RSS_FETCH_CONCURRENCY`（默认 4）并发；
  单源失败不会回滚同批其他源。
- **Canonical feed 共享抓取**：同一个规范化 URL 的多个工作区订阅共享
  `rss_feeds` 行。第一个任务拿单飞租约发 HTTP，窗口内其他工作区的任务直接
  复用 `rss_feed_items` 缓存，不再重复请求、解析或 embedding。
- 新鲜窗口为 `max(RSS_FEED_FRESHNESS_SECONDS, 最短订阅间隔 × 75%)`；手动触发
  `force=true` 绕过窗口。租约默认 120 秒，另一个 worker 最多等
  `RSS_FEED_WAIT_SECONDS`（默认 8 秒），超时只延后本订阅 2 分钟，不记失败。
- 抓取使用 `If-None-Match` / `If-Modified-Since`；304 更新成功时间但不推进
  `last_changed_at`，不产生新事件。200 解析后按 `(feed_id, external_id)` 去重，
  每个订阅再按 `feed_synced_at` 与关键词过滤增量写入自己的 `external_events`。
- 失败退避是 URL 级的：窗口内其他工作区的任务复用同一次失败结果，不会第二次
  打对方站点；连续失败达到 `RSS_AUTO_PAUSE_AFTER_FAILURES`（默认 5）自动把
  对应订阅置为 `PAUSED` 且 `auto_paused=true`。用户 PATCH `status=ACTIVE` 恢复。
- 自动抓取间隔最小 60 分钟，由 Pydantic、数据库 CHECK 和接口三层约束；
  手动触发有 60 秒冷却，防止连点。
- worker 每 10 分钟把超过 30 分钟仍停在 `RUNNING` 的运行记录标成
  `FAILED / STALE_RUN`（进程中断不会让监控面板永远显示"正在采集"）。
- 4xx（408/429 除外）不重试，交给下个调度周期；429/5xx/超时走 worker 的
  临时失败分类。

## 保留期与清理

历史表不再无限增长，worker 每小时执行一次分批清理：

- `collect_rss` 终态任务：成功保留 6 小时，失败/取消保留 7 天（`rss_fetch_runs`
  承担长期审计）。
- `rss_fetch_runs`：保留 `RSS_RUN_RETENTION_DAYS`（默认 30 天）。
- `rss_feed_items`：30 天未再出现的条目删除；无订阅且 30 天未抓取的孤立
  `rss_feeds` 一并删除。

## 合规与安全

- RSS 条目只存标题、摘要（≤1000 字符）、链接、发布时间与源指针；不存全文。
- `content:encoded` / Atom `content` 会被当作摘要处理并截断，不会进入正文表。
- 用户填写的 URL 先做 SSRF 检查，拒绝内网/本机/云元数据地址；重定向后的
  最终地址会再检查一次。
- 单次响应上限 5MB，抓取超时默认 20 秒。
- 请求带固定 User-Agent，便于对方站点识别与联系。

## 本地验证

```bash
docker compose exec api alembic upgrade head
./dev.sh test tests/test_rss.py

# 启动 worker 后，定时扫描才会执行
docker compose --profile worker up -d worker
```

开发环境若订阅内网 RSS，临时设置 `RSS_ALLOW_PRIVATE_HOSTS=true`；生产保持
`false`。

## 跨工作区互通（同账号）

同一账号在多个工作区之间共享 RSS 订阅配置：

- 在一个工作区添加 RSS 源时，会为当前用户仍有写权限（OWNER / ADMIN / EDITOR）的
  其他活跃工作区创建同一订阅组（`share_group_id`）下的副本。
- 切到其他工作区并加载 RSS 源列表时，会幂等补齐该工作区缺失的同账号订阅，
  因此老数据和新建工作区也能接入已有订阅。
- 修改或删除订阅配置会同步到当前用户的其他可编辑工作区；只读（VIEWER）工作区
  不会写入副本，也不会被修改。
- **抓取共享，内容仍按工作区隔离**：同 URL 的订阅共享一个 `rss_feeds` 抓取
  状态与 `rss_feed_items` 公共缓存，避免两个工作区重复 HTTP；但每个工作区仍有
  自己的源 ID、运行记录、关键词过滤、`external_events`、导入状态和统计。
  缓存分发只写当前订阅所属工作区，不会把一个工作区的素材权限带到另一个工作区。
- 数据库 RLS 的跨工作区策略只允许用户访问 `created_by = 当前用户` 且自己仍是成员的
  工作区行，写入仍受角色守卫约束；其他用户创建的源不会因此被同步。

实现见 `0090_rss_workspace_sharing`、`0097_canonical_rss_feeds`、`rss_service.sync_user_sources_to_workspace` 与 `rss/feed_store.py`。
