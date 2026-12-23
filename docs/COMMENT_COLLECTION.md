# 评论采集与受众问题抽取（Comment Collection）

> 目标：让创作者把「**自己的号** / **对标账号**」的评论区变成需求侧输入 ——
> `tracked_authors` 已能采账号的作品与指标（comments 只是计数），这一层补上
> **评论正文**，再由 `work_comments → audience_questions` 抽成「受众问题」。
>
> 配套：`TOPIC_DECISION_SYSTEM.md`（选题账本）、`architecture/AUTHOR_TRACKING_PLAN.md`
> （作者追踪）、迁移 `0112_work_comments`。

---

## 0. 一句话

```
tracked_authors（用户加的账号，collect_comments=true）
   └→ author_works（作品）
        └→ comment_sync_jobs（browser-agent claim/heartbeat/complete）
               └→ work_comments（评论正文，去重）
                      └→ [v1.2 抽取] audience_questions（source=COMMENT）
```

**不建第二套采集协议**：评论采集沿用作者同步那套 device token → claim → lease + fencing →
heartbeat → complete 的浏览器面协议（`browser-agent`），只是对象从「作者」换成「作品」。

---

## 1. 现状与缺口

| 能力 | 现状 |
|---|---|
| 用户加采集源（账号） | ✅ `tracked_authors`（`workspace_id, platform, platform_author_id` 唯一） |
| 采该账号作品 + 指标 | ✅ `author_works` / `author_work_snapshots`（`comments` 只是**计数**） |
| 评论正文 | ❌ 没有表、没有 adapter、没有协议 |
| 浏览器面 | ✅ `browser-worker`：已登录 Chrome + 截站点自己的 XHR（`DouyinAuthorSync` 做法） |
| 受众问题 | ✅ v1 账本 `audience_questions.source` 已允许 `COMMENT`，`source_ref` 是 JSONB |

---

## 2. 数据模型（迁移 `0112_work_comments`）

### 2.1 `tracked_authors.collect_comments`

布尔，默认 `false`。**默认不开**：评论是第三方 UGC，只有用户明确要采的账号才采。

### 2.2 `work_comments`（评论正文）

| 列 | 说明 |
|---|---|
| `id` | uuid pk |
| `workspace_id` | 租户 |
| `work_id` → `author_works.id` | 哪条作品下的评论（CASCADE） |
| `author_id` → `tracked_authors.id` | 冗余，按作者过滤不用 join |
| `platform` | 平台（目前 `douyin`） |
| `platform_comment_id` | 平台评论 id（`cid`） |
| `parent_comment_id` | 回复的顶层评论 id（NULL = 顶层评论） |
| `text` | 评论正文（**原文**，1–2000 字） |
| `like_count` / `reply_count` | 赞 / 回复数（可空，不填 0 冒充） |
| `published_at` | 评论时间（可空） |
| `author_key` | 评论者匿名指纹（sha256 前 32 位），**不存昵称、头像、主页** |
| `collected_at` / `created_at` / `updated_at` | 时间 |

唯一：`(workspace_id, platform, platform_comment_id)` → 重采同一评论只更新、不新增。
索引：`(work_id, like_count DESC)`、`(workspace_id, work_id, created_at DESC)`。

### 2.3 `comment_sync_jobs`（采集任务，照 `author_sync_jobs` 的 lease + fencing）

`id / workspace_id / work_id / author_id / platform_account_id / device_id / platform /
state(SCHEDULED|COLLECTING|SUCCEEDED|FAILED|CANCELLED) / reason(MANUAL|SCHEDULE) /
page_limit(1–20) / cursor / lease_id / fencing_token / lease_expires_at / heartbeat_at /
attempt_count / result_summary / error_code / error_message / completed_at / created_at / updated_at`

- 唯一部分索引 `comment_sync_jobs_one_open_per_work`：同一作品同时只允许一个未完成任务。
- `idx_comment_sync_jobs_claim (device_id, created_at) WHERE state = 'SCHEDULED'`。
- 租约过期由 claim 时回收（与 `author_service._reclaim_expired_author_sync` 同构）。

---

## 3. 协议

**workspace 侧（`ContentWrite`）**

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/workspaces/{ws}/authors/{author_id}/comments/sync` | 打开该账号的 `collect_comments`，给最近 N 条作品各排一个采集任务（`limit` 默认 5，最多 20） |
| GET | `/workspaces/{ws}/authors/{author_id}/comments` | 该账号下已采到的评论（`work_id` 可选过滤、按赞倒序） |
| POST | `/workspaces/{ws}/authors/{author_id}/comments/extract-questions` | 从已采评论里抽受众问题并写入 `audience_questions`（`work_id?` / `limit?`） |

**browser-agent 侧（device token，同 `author-sync`）**

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/browser-agent/comment-sync/claim` | 领取一个 SCHEDULED 的评论任务（写 lease / fencing） |
| POST | `/browser-agent/comment-sync/{job_id}/heartbeat` | 续租 |
| POST | `/browser-agent/comment-sync/{job_id}/complete` | 提交评论（归一化）+ has_more/cursor |

`ClaimedCommentSyncJobOut` 带：`work_id / platform_work_id / work_url / page_limit /
cursor / lease_id / fencing_token / lease_expires_at / account` —— adapter 只需要
「打开哪条作品、翻几页」。

RLS 通道（迁移 0112）：`*_workspace_policy`（成员）、`*_worker_scoped_access`、
`*_write_guard`/`*_delete_guard`（RESTRICTIVE），以及 browser-agent 的
`*_agent_policy`（`xing_app` + `app.browser_agent='on'`；`comment_sync_jobs` 另校验
`app.browser_device_id`）—— 否则 device token 的会话 claim 不到任务、也写不进评论。

`tracked_authors.collect_comments` 在 `AuthorOut` 里可读（`collect_comments: bool`）；
打开它的入口就是 `POST .../authors/{author_id}/comments/sync`。
`tracked_authors.is_own_account` 同样在 `AuthorOut` 里可读，通过
`PATCH .../authors/{author_id}` 的 `{"is_own_account": true}` 设置（也可以在
`POST .../authors` 创建时直接给）。

---

## 4. 采集约束（必须遵守，写进实现）

| 约束 | 值 / 做法 |
|---|---|
| 平台支持 | 能力表 `SourceCapability.supports_comments`：`douyin=True`、`wechat_mp=False`（留言要 mp 后台权限，后置） |
| 每页量 | `page_limit` 1–20，每页由 adapter 的响应页大小决定 |
| 排序 | adapter 只取**默认排序（热度）**的前若干页；不翻到底（评论区可上万条） |
| 隐私 | 只存 `text / like_count / reply_count / published_at / author_key(哈希)`；**不落昵称/头像/主页**，`author_key` 只做「同一评论者」去重 |
| 失败 | `AUTH_REQUIRED` / `RISK_BLOCKED` → job FAILED + account 状态回写（沿用 author sync 的失败码约定）；重试 ≤ 3 次后 FAILED |
| 自动排队 | `collect_comments=true` 时，作者同步完成后给**本次新出现**的作品自动排评论采集（单次最多 3 条，`AUTO_COMMENT_MAX_PER_SYNC`）；手动入口是 `/comments/sync` |
| 幂等 | 唯一键 upsert；重复提交只更新点赞/回复数 |

---

## 5. 问题抽取（v1.2，`work_comments → audience_questions`）

**不把评论直接灌进账本**——评论九成是「哈哈」「学到了」。两步：

1. **规则预筛**（`xing.topics.question_mining`，纯函数）：问号 / 疑问词 / 求教词，
   长度 6–200，按「去空白去标点的小写文本」去重（保留赞数最高的一条），最多 60 条送模型；
2. **LLM 抽取**（`direct.call_structured`，prompt `xing/comment-questions` v1）：输入编号候选，
   输出 `QuestionExtraction{questions: [{question, audience?, comment_indexes[]}]}`；
   `comment_indexes` 是 1 起始的候选序号 —— 越界的丢弃，同一次抽题内按问题去重；
3. **写入账本**：`audience_questions`（`source=COMMENT`，`question_key` 归一化去重，
   `frequency += 1`，`source_ref={comment_ids, author_id, owner, work_id?}`）。
   `owner` 取自 `tracked_authors.is_own_account`：`self` = 自己的号（读者直接问我），
   `competitor` = 对标号（更像「内容缺口」）；账本可按它过滤
   （`GET /workspaces/{ws}/topic-ledger/questions?owner=self|competitor`）。
4. **接口**：`POST /workspaces/{ws}/authors/{author_id}/comments/extract-questions?work_id=&limit=`
   返回 `{scanned, candidates, extracted, created, merged, questions[]}`；模型故障只返回抽到 0 条，
   已入库的评论不受影响（可重跑）。

`owner` 区分：自己的号 → 读者直接问我（最值钱）；对标号 → 他们的读者在问什么（内容缺口）。

---

## 6. 分期

| 阶段 | 内容 | 状态 |
|---|---|---|
| **v1.1** | `work_comments` + `comment_sync_jobs` + `collect_comments`；claim/heartbeat/complete 协议；抖音 adapter；workspace API；测试 | **已落地** |
| **v1.2** | 问题抽取（`question_mining` 规则预筛 → `direct.call_structured` → `audience_questions`）；`collect_comments` 开时新作品**自动排**评论采集 | **已落地** |
| **v1.3** | `tracked_authors.is_own_account` → `source_ref.owner`；`GET .../topic-ledger/questions?owner=` 过滤；**内容缺口视图** `GET .../topic-ledger/gaps` | **已落地** |
| v1.3 余下 | 公众号留言 adapter（`wechat_mp.supports_comments` 仍为 false） | 待做 |

---

## 7. 内容缺口视图（`GET /workspaces/{ws}/topic-ledger/gaps`）

回答一句话：**「他们的读者都在问、我还没答的是什么？」**

| 步骤 | 规则 |
|---|---|
| 候选 | `audience_questions` 里 `source_ref.owner == "competitor"` 且 `status == "OPEN"` |
| 覆盖集 | 非 competitor 的问题（`owner=self` / 手动录入）∪ 任何 `status == "ANSWERED"` 的问题 |
| 覆盖判定 | 与覆盖集里最像的一条的**字符二元组 Jaccard** ≥ `0.62`（`xing.topics.gap`）→ 已被覆盖，不算缺口 |
| 排序 | 被问次数降序 → 最近被问 → 相似度低的在前 |
| 参数 | `limit`（默认 20，最大 100）、`min_frequency`（默认 1，只看被问 ≥ N 次） |

响应：`{competitor_total, open, covered, gaps, items[]}`；每条 item 带 `question / audience /
frequency / last_asked_at / similarity / comment_ids / author_id`（可回到评论原文）。

「覆盖」的口径刻意保守：**只认同类问题的近似问法**（bigram Jaccard），不是「我写过这个话题」。
所以缺口列表会偏长——它是「值得看一眼的候选」，不是「必须写」。
